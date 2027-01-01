# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot module-page tools and module-targeted template tools.

A module owns one project page (its workspace page). The Copilot can read it
(``get_module_page``), create it blank or from a page template
(``create_module_page``), link an existing project page (``link_module_page``)
and unlink it (``unlink_module_page``). ``apply_template`` and
``create_document_from_template`` accept a ``module_id`` with
``target_kind="page"`` so a template document lands in the module's page.

Each write validates before a card: wrong project, a module that already has a
page, a task template on a page, no page to unlink, and a guest or stranger.
"""

from uuid import uuid4

import pytest

from plane.db.models import (
    Module,
    Page,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectTemplate,
    ProjectTemplateSection,
    User,
    WorkspaceMember,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    _proposal_problem,
    describe_action,
    execute_action,
    run_read_tool,
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Module Copilot", identifier="MCP", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    return project


@pytest.fixture
def module(workspace, project):
    return Module.objects.create(name="Rollout", project=project, workspace=workspace)


@pytest.fixture
def guest(workspace, project):
    token = uuid4().hex[:8]
    user = User.objects.create(email=f"mp-guest-{token}@plane.so", username=f"mp-guest-{token}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=5, is_active=True)
    return user


@pytest.fixture
def stranger():
    token = uuid4().hex[:8]
    return User.objects.create(email=f"mp-stranger-{token}@plane.so", username=f"mp-stranger-{token}")


@pytest.fixture
def page_template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Page outline", kind="page"
    )
    ProjectTemplateSection.objects.create(template=template, order=0, key="intro", heading="Intro")
    ProjectTemplateSection.objects.create(template=template, order=1, key="scope", heading="Scope")
    return template


@pytest.fixture
def task_template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Task outline", kind="task", is_default=True
    )
    ProjectTemplateSection.objects.create(template=template, order=0, key="needs", heading="Needs")
    return template


def _page(project, owner, name="Existing page", description_html="<p>Keep me</p>", access=0):
    page = Page.objects.create(
        workspace=project.workspace, name=name, description_html=description_html, owned_by=owner, access=access
    )
    ProjectPage.objects.create(project=project, page=page, workspace=project.workspace, created_by=owner)
    return page


def _link(module, page):
    module.page = page
    module.save(update_fields=["page"])
    module.refresh_from_db()
    return module


def _args(project, module, **extra):
    return {"project_id": str(project.id), "module_id": str(module.id), **extra}


def _stub_model(monkeypatch, replies):
    """Patch the provider and completion client with deterministic replies."""
    import plane.utils.ai_provider as ai_provider_module
    import plane.utils.template_generation as tg
    from plane.utils.ai_provider import ResolvedAIProvider

    provider = ResolvedAIProvider(
        base_url="http://localhost:9/v1",
        model="stub-model",
        api_key="stub",
        label="stub-model",
        source="user",
    )
    monkeypatch.setattr(ai_provider_module, "resolve_provider", lambda user, task=None: provider)

    class Completions:
        def create(self, **kwargs):
            messages = kwargs.get("messages") or []
            system = messages[0]["content"] if messages else ""
            content = replies.get("default", "{}")
            for key, reply in replies.items():
                if key != "default" and key in system:
                    content = reply
                    break
            message = type("M", (), {"content": content})()
            choice = type("C", (), {"message": message})()
            return type("R", (), {"choices": [choice]})()

    fake_client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
    monkeypatch.setattr(tg, "_client", lambda provider: fake_client)


@pytest.mark.unit
class TestModulePageToolRegistry:
    def test_read_and_write_tiers(self):
        assert "get_module_page" in READ_TOOLS
        assert "get_module_page" not in MUTATING_TOOLS
        for name in ("create_module_page", "link_module_page", "unlink_module_page"):
            assert name in MUTATING_TOOLS
            assert name in ALL_TOOLS

    def test_describe_never_raises(self):
        for name, args in (
            ("get_module_page", {}),
            ("create_module_page", {"module_id": "Rollout"}),
            ("link_module_page", {"page_id": "Existing page"}),
            ("unlink_module_page", {}),
        ):
            assert isinstance(describe_action(None, "ws", name, args), str)


@pytest.mark.contract
@pytest.mark.django_db
class TestGetModulePage:
    def test_no_page_says_so(self, project, create_user, module):
        result = run_read_tool(create_user, project.workspace.slug, "get_module_page", _args(project, module))
        assert result["page_id"] is None
        assert "no page" in result["message"].lower()

    def test_returns_the_page_id_name_access_and_excerpt(self, project, create_user, module):
        page = _page(project, create_user, name="Rollout notes", description_html="<p>Rollout plan text</p>")
        _link(module, page)
        result = run_read_tool(create_user, project.workspace.slug, "get_module_page", _args(project, module))
        assert result["page_id"] == str(page.id)
        assert result["name"] == "Rollout notes"
        assert result["access"] == "public"
        assert "Rollout plan text" in result["excerpt"]

    def test_private_page_of_someone_else_is_refused(self, project, create_user, workspace, module):
        token = uuid4().hex[:8]
        owner = User.objects.create(email=f"mp-owner-{token}@plane.so", username=f"mp-owner-{token}")
        ProjectMember.objects.create(project=project, member=owner, workspace=workspace, role=15, is_active=True)
        page = _page(project, owner, name="Private notes", access=1)
        _link(module, page)
        result = run_read_tool(create_user, project.workspace.slug, "get_module_page", _args(project, module))
        assert "error" in result

    def test_stranger_cannot_read(self, project, stranger, module):
        result = run_read_tool(stranger, project.workspace.slug, "get_module_page", _args(project, module))
        assert "error" in result


@pytest.mark.contract
@pytest.mark.django_db
class TestCreateModulePage:
    def test_creates_and_links_a_blank_page(self, project, create_user, module):
        result = execute_action(create_user, project.workspace.slug, "create_module_page", _args(project, module))
        assert "error" not in result, result
        module.refresh_from_db()
        assert module.page_id is not None
        assert str(module.page_id) == result["page_id"]
        page = Page.objects.get(pk=result["page_id"])
        assert page.name == module.name
        assert page.access == Page.PUBLIC_ACCESS

    def test_custom_name_is_used(self, project, create_user, module):
        result = execute_action(
            create_user, project.workspace.slug, "create_module_page", _args(project, module, name="Rollout page")
        )
        assert "error" not in result, result
        assert Page.objects.get(pk=result["page_id"]).name == "Rollout page"

    def test_from_a_page_template_writes_its_sections(self, project, create_user, module, page_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_module_page",
            _args(project, module, template_id=str(page_template.id)),
        )
        assert "error" not in result, result
        page = Page.objects.get(pk=result["page_id"])
        assert "<h2>Intro</h2>" in page.description_html
        module.refresh_from_db()
        assert str(module.page_id) == result["page_id"]

    def test_task_template_is_refused_by_execute_and_validate(self, project, create_user, module, task_template):
        args = _args(project, module, template_id=str(task_template.id))
        problem = _proposal_problem(create_user, project.workspace.slug, "create_module_page", args)
        assert problem and "work item template" in problem
        result = execute_action(create_user, project.workspace.slug, "create_module_page", args)
        assert "error" in result
        module.refresh_from_db()
        assert module.page_id is None

    def test_already_linked_is_refused(self, project, create_user, module):
        existing = _page(project, create_user)
        _link(module, existing)
        args = _args(project, module)
        assert _proposal_problem(create_user, project.workspace.slug, "create_module_page", args)
        result = execute_action(create_user, project.workspace.slug, "create_module_page", args)
        assert "error" in result
        module.refresh_from_db()
        assert module.page_id == existing.id

    def test_validate_wrong_project(self, project, create_user, module):
        args = {"project_id": str(uuid4()), "module_id": str(module.id)}
        assert _proposal_problem(create_user, project.workspace.slug, "create_module_page", args)

    def test_guest_and_stranger_are_refused(self, project, create_user, module, guest, stranger):
        args = _args(project, module)
        for user in (guest, stranger):
            assert _proposal_problem(user, project.workspace.slug, "create_module_page", args)
            result = execute_action(user, project.workspace.slug, "create_module_page", args)
            assert "error" in result
        module.refresh_from_db()
        assert module.page_id is None


@pytest.mark.contract
@pytest.mark.django_db
class TestLinkModulePage:
    def test_links_by_page_id(self, project, create_user, module):
        page = _page(project, create_user)
        result = execute_action(
            create_user, project.workspace.slug, "link_module_page", _args(project, module, page_id=str(page.id))
        )
        assert "error" not in result, result
        module.refresh_from_db()
        assert module.page_id == page.id

    def test_links_by_page_name(self, project, create_user, module):
        page = _page(project, create_user, name="Design notes")
        result = execute_action(
            create_user, project.workspace.slug, "link_module_page", _args(project, module, name="design notes")
        )
        assert "error" not in result, result
        module.refresh_from_db()
        assert module.page_id == page.id

    def test_already_linked_is_refused_in_validate_and_execute(self, project, create_user, module):
        first = _page(project, create_user, name="First")
        second = _page(project, create_user, name="Second")
        _link(module, first)
        args = _args(project, module, page_id=str(second.id))
        assert _proposal_problem(create_user, project.workspace.slug, "link_module_page", args)
        result = execute_action(create_user, project.workspace.slug, "link_module_page", args)
        assert "error" in result
        module.refresh_from_db()
        assert module.page_id == first.id

    def test_page_from_another_project_is_refused(self, project, create_user, module, workspace):
        other_project = Project.objects.create(
            name="Other", identifier="OTH", workspace=workspace, created_by=create_user
        )
        ProjectMember.objects.create(
            project=other_project, member=create_user, workspace=workspace, role=20, is_active=True
        )
        other_page = _page(other_project, create_user, name="Other page")
        args = _args(project, module, page_id=str(other_page.id))
        assert _proposal_problem(create_user, project.workspace.slug, "link_module_page", args)
        result = execute_action(create_user, project.workspace.slug, "link_module_page", args)
        assert "error" in result
        module.refresh_from_db()
        assert module.page_id is None

    def test_validate_wrong_project(self, project, create_user, module):
        args = {"project_id": str(uuid4()), "module_id": str(module.id), "name": "Anything"}
        assert _proposal_problem(create_user, project.workspace.slug, "link_module_page", args)

    def test_guest_and_stranger_are_refused(self, project, create_user, module, guest, stranger):
        page = _page(project, create_user)
        args = _args(project, module, page_id=str(page.id))
        for user in (guest, stranger):
            assert _proposal_problem(user, project.workspace.slug, "link_module_page", args)
            result = execute_action(user, project.workspace.slug, "link_module_page", args)
            assert "error" in result
        module.refresh_from_db()
        assert module.page_id is None


@pytest.mark.contract
@pytest.mark.django_db
class TestUnlinkModulePage:
    def test_unlinks_and_keeps_the_page(self, project, create_user, module):
        page = _page(project, create_user)
        _link(module, page)
        result = execute_action(create_user, project.workspace.slug, "unlink_module_page", _args(project, module))
        assert "error" not in result, result
        module.refresh_from_db()
        assert module.page_id is None
        assert Page.objects.filter(pk=page.id, deleted_at__isnull=True).exists()

    def test_no_page_is_refused_in_validate_and_execute(self, project, create_user, module):
        args = _args(project, module)
        assert _proposal_problem(create_user, project.workspace.slug, "unlink_module_page", args)
        result = execute_action(create_user, project.workspace.slug, "unlink_module_page", args)
        assert "error" in result

    def test_validate_wrong_project(self, project, create_user, module):
        args = {"project_id": str(uuid4()), "module_id": str(module.id)}
        assert _proposal_problem(create_user, project.workspace.slug, "unlink_module_page", args)

    def test_guest_and_stranger_are_refused(self, project, create_user, module, guest, stranger):
        page = _page(project, create_user)
        _link(module, page)
        args = _args(project, module)
        for user in (guest, stranger):
            assert _proposal_problem(user, project.workspace.slug, "unlink_module_page", args)
            result = execute_action(user, project.workspace.slug, "unlink_module_page", args)
            assert "error" in result
        module.refresh_from_db()
        assert module.page_id == page.id


@pytest.mark.contract
@pytest.mark.django_db
class TestApplyTemplateToModulePage:
    def test_new_page_is_linked_to_the_module(self, project, create_user, module, page_template):
        args = {"project_id": str(project.id), "target_kind": "page", "module_id": str(module.id)}
        assert _proposal_problem(create_user, project.workspace.slug, "apply_template", args) is None
        result = execute_action(create_user, project.workspace.slug, "apply_template", args)
        assert "error" not in result, result
        module.refresh_from_db()
        assert str(module.page_id) == result["id"]
        assert "<h2>Intro</h2>" in Page.objects.get(pk=result["id"]).description_html

    def test_task_template_is_refused_with_module_id(self, project, create_user, module, task_template):
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "template_id": str(task_template.id),
        }
        assert _proposal_problem(create_user, project.workspace.slug, "apply_template", args)
        result = execute_action(create_user, project.workspace.slug, "apply_template", args)
        assert "error" in result
        module.refresh_from_db()
        assert module.page_id is None

    def test_module_id_with_work_item_kind_is_refused(self, project, create_user, module, task_template):
        args = {"project_id": str(project.id), "module_id": str(module.id)}
        problem = _proposal_problem(create_user, project.workspace.slug, "apply_template", args)
        assert problem and "page" in problem
        result = execute_action(create_user, project.workspace.slug, "apply_template", args)
        assert "error" in result

    def test_module_with_a_page_is_refused_without_target_id(self, project, create_user, module, page_template):
        existing = _page(project, create_user)
        _link(module, existing)
        args = {"project_id": str(project.id), "target_kind": "page", "module_id": str(module.id)}
        assert _proposal_problem(create_user, project.workspace.slug, "apply_template", args)
        result = execute_action(create_user, project.workspace.slug, "apply_template", args)
        assert "error" in result and "already has a page" in result["error"]
        module.refresh_from_db()
        assert module.page_id == existing.id

    def test_module_page_is_filled_in_place_when_target_id_is_that_page(
        self, project, create_user, module, page_template
    ):
        existing = _page(project, create_user, description_html="<p></p>")
        _link(module, existing)
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "target_id": str(existing.id),
        }
        assert _proposal_problem(create_user, project.workspace.slug, "apply_template", args) is None
        result = execute_action(create_user, project.workspace.slug, "apply_template", args)
        assert "error" not in result, result
        assert result["id"] == str(existing.id)
        existing.refresh_from_db()
        assert "<h2>Intro</h2>" in existing.description_html
        module.refresh_from_db()
        assert module.page_id == existing.id

    def test_another_page_is_refused_when_the_module_has_a_page(self, project, create_user, module, page_template):
        existing = _page(project, create_user, name="Taken")
        other = _page(project, create_user, name="Other")
        _link(module, existing)
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "target_id": str(other.id),
        }
        assert _proposal_problem(create_user, project.workspace.slug, "apply_template", args)
        result = execute_action(create_user, project.workspace.slug, "apply_template", args)
        assert "error" in result


@pytest.mark.contract
@pytest.mark.django_db
class TestCreateDocumentFromTemplateForModulePage:
    def test_new_page_is_linked_to_the_module(self, project, create_user, module, page_template, monkeypatch):
        _stub_model(monkeypatch, {"Intro": "Intro text.", "Scope": "Scope text."})
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "template_id": str(page_template.id),
            "text": "Rollout source.",
        }
        assert _proposal_problem(create_user, project.workspace.slug, "create_document_from_template", args) is None
        result = execute_action(create_user, project.workspace.slug, "create_document_from_template", args)
        assert "error" not in result, result
        assert result["generation_id"]
        # The tool never writes the document: no page is created or linked until
        # the person accepts in the window.
        module.refresh_from_db()
        assert module.page_id is None

    def test_module_with_a_page_is_refused_without_target_id(self, project, create_user, module, page_template):
        existing = _page(project, create_user)
        _link(module, existing)
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "template_id": str(page_template.id),
            "text": "Rollout source.",
        }
        assert _proposal_problem(create_user, project.workspace.slug, "create_document_from_template", args)
        result = execute_action(create_user, project.workspace.slug, "create_document_from_template", args)
        assert "error" in result and "already has a page" in result["error"]

    def test_module_page_is_filled_in_place_when_target_id_is_that_page(
        self, project, create_user, module, page_template, monkeypatch
    ):
        existing = _page(project, create_user, description_html="<p></p>")
        _link(module, existing)
        _stub_model(monkeypatch, {"Intro": "Intro text.", "Scope": "Scope text."})
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "target_id": str(existing.id),
            "template_id": str(page_template.id),
            "text": "Rollout source.",
        }
        assert _proposal_problem(create_user, project.workspace.slug, "create_document_from_template", args) is None
        result = execute_action(create_user, project.workspace.slug, "create_document_from_template", args)
        assert "error" not in result, result
        assert result["id"] == str(existing.id)
        module.refresh_from_db()
        assert module.page_id == existing.id

    def test_task_template_is_refused_with_module_id(self, project, create_user, module, task_template):
        args = {
            "project_id": str(project.id),
            "target_kind": "page",
            "module_id": str(module.id),
            "template_id": str(task_template.id),
            "text": "Rollout source.",
        }
        problem = _proposal_problem(create_user, project.workspace.slug, "create_document_from_template", args)
        assert problem and ("work item template" in problem or "page template" in problem.lower())

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot's vault writes and document-template tools.

Covers the acceptance scenarios — "create a design document for Tenancy from
Tenancy-source.md" (a template + vault source produces a document with all its
sections) and "delete the two test files in this folder" (the red card names
both) — plus per-tool matrix cases: allowed, permission-refused, not-found.
"""

import json
import uuid

import pytest

from plane.db.models import (
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    ProjectVaultFile,
    ProjectVaultFolder,
    User,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    describe_action,
    execute_action,
    is_destructive,
    run_read_tool,
)
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot_text import serialize_tool_result


FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Templates", identifier="TPL", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def stranger():
    token = uuid.uuid4().hex[:8]
    return User.objects.create(email=f"tpl-stranger-{token}@example.com", username=f"tpl-stranger-{token}")


@pytest.fixture
def template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Design doc", kind="task", rules="Use the source."
    )
    ProjectTemplateSection.objects.create(
        template=template, key="needs", heading="Needs", prompt="One row per module.", order=0,
        blocks=[{"type": "table", "columns": [{"key": "from", "label": "From"}, {"key": "what", "label": "Needs"}]}],
    )
    ProjectTemplateSection.objects.create(
        template=template, key="notes", heading="Notes", prompt="Free text.", order=1, blocks=[]
    )
    return template


def _stub_model(monkeypatch, replies):
    """Patch the provider and the completion client with deterministic replies."""
    import plane.utils.ai_provider as ai_provider_module
    import plane.utils.template_generation as tg

    monkeypatch.setattr(ai_provider_module, "resolve_provider", lambda user, task=None: FAKE_PROVIDER)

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


def _run_job(generation_id):
    """Run a started generation to completion, as the background worker would.

    The Copilot tools enqueue the job; in a test there is no worker, so the job
    is run synchronously here to observe the sections it writes.
    """
    from plane.utils import template_generation_job as job

    job.run_generation(str(generation_id), FAKE_PROVIDER, manage_connections=False)


@pytest.mark.unit
class TestRegistry:
    def test_template_tools_are_registered(self):
        for tool in ("list_templates", "get_template", "list_template_flags"):
            assert tool in READ_TOOLS
            assert tool in ALL_TOOLS
        for tool in (
            "create_document_from_template",
            "regenerate_template_section",
            "edit_template_card",
            "edit_template_row",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS
        assert "vault_delete" in DESTRUCTIVE_TOOLS
        assert is_destructive("vault_delete")
        assert "vault_create_folder" in MUTATING_TOOLS


@pytest.mark.contract
class TestVaultWritesThroughExecute:
    @pytest.mark.django_db
    def test_a_folder_is_created(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "vault_create_folder",
            {"project_id": str(project.id), "path": "/Specs"},
        )
        assert "error" not in result, result
        assert ProjectVaultFolder.objects.filter(project=project, name="Specs", deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_stranger_cannot_write(self, project, stranger):
        result = execute_action(
            stranger, project.workspace.slug, "vault_create_folder", {"project_id": str(project.id), "path": "/Specs"}
        )
        assert "error" in result


@pytest.mark.contract
class TestTemplateReads:
    @pytest.mark.django_db
    def test_list_templates(self, project, create_user, template):
        result = run_read_tool(
            create_user, project.workspace.slug, "list_templates", {"project_id": str(project.id)}
        )
        assert [t["name"] for t in result["templates"]] == ["Design doc"]
        assert result["templates"][0]["section_count"] == 2

    @pytest.mark.django_db
    def test_get_template_returns_sections(self, project, create_user, template):
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "get_template",
            {"project_id": str(project.id), "template_id": str(template.id)},
        )
        assert result["name"] == "Design doc"
        assert {s["key"] for s in result["sections"]} == {"needs", "notes"}

    @pytest.mark.django_db
    def test_stranger_cannot_read(self, project, stranger):
        result = run_read_tool(stranger, project.workspace.slug, "list_templates", {"project_id": str(project.id)})
        assert "error" in result

    @pytest.mark.django_db
    def test_get_template_pages_a_long_template(self, project, create_user, template):
        # A section with a very long prompt pushes the rendered template past the
        # result cap, so the read is paged with an outline and cursor — never a
        # blind cut.
        section = template.sections.get(key="needs")
        section.prompt = "x" * 20_000
        section.save(update_fields=["prompt"])

        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "get_template",
            {"project_id": str(project.id), "template_id": str(template.id)},
        )
        # The structured view is still present, and the text is paged.
        assert result["name"] == "Design doc"
        assert "outline" in result
        assert "total_size" in result
        # The full text is reachable: the outline names every section.
        assert {s["name"] for s in result["outline"]} >= {"Needs", "Notes"}

    @pytest.mark.django_db
    def test_get_template_pages_through_to_the_last_section(self, project, create_user, template):
        """A template larger than the budget is paged through to its last section."""
        # Give every section a long prompt so the whole template exceeds the cap.
        for key, prompt in (("needs", "a" * 20_000), ("notes", "b" * 20_000)):
            section = template.sections.get(key=key)
            section.prompt = prompt
            section.save(update_fields=["prompt"])

        # Page with the cursor until truncated is false, collecting every page.
        seen = []
        cursor = None
        for _ in range(200):
            args = {"project_id": str(project.id), "template_id": str(template.id)}
            if cursor:
                args["cursor"] = cursor
            result = run_read_tool(create_user, project.workspace.slug, "get_template", args)
            assert "error" not in result, result
            seen.append(result.get("template_text") or "")
            if not result.get("truncated"):
                break
            cursor = result.get("cursor")
        else:
            raise AssertionError("the template never finished paging")

        full = "".join(seen)
        # The last section's prompt is reachable on the final page.
        assert "b" * 20_000 in full

    @pytest.mark.django_db
    def test_list_templates_pages_through_to_the_last_template(self, project, create_user):
        """A list larger than the budget is paged through to its last template."""
        from plane.db.models import ProjectTemplate

        # Many templates, each with a full-length description, push the list past
        # the cap (description is a 255-char field, so use many of them).
        for i in range(60):
            ProjectTemplate.objects.create(
                project=project,
                workspace=project.workspace,
                name=f"Template {i}",
                kind="task",
                description="d" * 255,
            )

        seen = []
        cursor = None
        for _ in range(200):
            args = {"project_id": str(project.id)}
            if cursor:
                args["cursor"] = cursor
            result = run_read_tool(create_user, project.workspace.slug, "list_templates", args)
            assert "error" not in result, result
            seen.extend(t.get("name") or "" for t in result.get("templates") or [])
            if not result.get("truncated"):
                break
            cursor = result.get("next_cursor")
        else:
            raise AssertionError("the list never finished paging")

        # The last template's name is reachable on the final page.
        assert "Template 59" in seen


@pytest.mark.contract
class TestTemplatePagingAsTheModelSeesIt:
    """Page through what the model really receives: serialize_tool_result's output.

    The turn loop serializes each read result with ``serialize_tool_result`` and
    trims it to the result cap, so the paging must be sized against *that*
    output, not the raw tool result — otherwise a page that looks complete is
    trimmed, and the rows trimmed are never sent.
    """

    @pytest.mark.django_db
    def test_list_templates_never_loses_a_template_the_model_reads(self, project, create_user):
        from plane.utils.copilot_text import result_cap

        # 60 templates, each with a 200-char description and 10 sections: one
        # page of 20 is larger than the 12,000-char cap, so serialize_tool_result
        # would trim it and the cursor would skip the trimmed rows.
        for i in range(60):
            template = ProjectTemplate.objects.create(
                project=project,
                workspace=project.workspace,
                name=f"Template {i}",
                kind="task",
                description="d" * 200,
            )
            for s in range(10):
                ProjectTemplateSection.objects.create(
                    template=template,
                    key=f"s{s}",
                    heading=f"Section heading {s}",
                    order=s,
                )

        seen = []
        cursor = None
        with result_cap(12_000):
            for _ in range(200):
                args = {"project_id": str(project.id)}
                if cursor:
                    args["cursor"] = cursor
                result = run_read_tool(create_user, project.workspace.slug, "list_templates", args)
                assert "error" not in result, result
                # What the model really receives: the serialized, capped result.
                sent = json.loads(serialize_tool_result(result))
                seen.extend(t.get("name") or "" for t in sent.get("templates") or [])
                if not sent.get("truncated"):
                    break
                cursor = sent.get("next_cursor")
            else:
                raise AssertionError("the list never finished paging")

        # Every one of the 60 templates reached the model, none skipped.
        assert len(set(seen)) == 60
        assert "Template 59" in seen
        assert "Template 0" in seen

    @pytest.mark.django_db
    def test_get_template_reaches_every_prompt_through_the_cap(self, project, create_user, template):
        from plane.utils.copilot_text import result_cap

        # 12 sections with 140-char placeholders, 800-char rules and 2,000-char
        # prompts: the summary of every page must stay small enough that the
        # text always fits, the cursor always advances, and every prompt is
        # reachable. (placeholder is a 140-char column; rules is free text.)
        for i in range(12):
            section = ProjectTemplateSection.objects.create(
                template=template,
                key=f"big{i}",
                heading=f"Big section {i}",
                prompt="q" * 2_000,
                placeholder="p" * 140,
                rules=[{"rule": "r" * 800}],
                order=10 + i,
            )
            assert section.pk

        reached = []
        cursor = None
        with result_cap(12_000):
            for page_index in range(200):
                args = {"project_id": str(project.id), "template_id": str(template.id)}
                if cursor:
                    args["cursor"] = cursor
                result = run_read_tool(create_user, project.workspace.slug, "get_template", args)
                assert "error" not in result, result
                sent = json.loads(serialize_tool_result(result))
                text = sent.get("template_text") or ""
                reached.append(text)
                if not sent.get("truncated"):
                    break
                next_cursor = sent.get("cursor")
                # Every page must make progress, never repeat its cursor.
                assert next_cursor and next_cursor != cursor, "cursor did not advance"
                cursor = next_cursor
            else:
                raise AssertionError("get_template never finished paging")

        full = "".join(reached)
        # Every one of the 12 long prompts is reachable through the cap.
        assert full.count("q" * 2_000) == 12


@pytest.mark.contract
class TestCreateDocument:
    @pytest.mark.django_db
    def test_a_document_is_created_with_all_sections(self, project, create_user, template, monkeypatch):
        _stub_model(
            monkeypatch,
            {
                "Needs": '{"0": {"rows": [{"from": "Billing", "what": "invoices"}]}}',
                "Notes": "Just notes.",
            },
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {
                "project_id": str(project.id),
                "template_id": str(template.id),
                "text": "Tenancy source.",
                "name": "Tenancy design",
            },
        )
        assert "error" not in result, result
        assert result["generation_id"]
        assert [s["heading"] for s in result["sections"]] == ["Needs", "Notes"]

        # The run exists for the right template and source, and the document is
        # unchanged until the person accepts in the window.
        from plane.db.models import TemplateGeneration

        generation = TemplateGeneration.objects.get(pk=result["generation_id"])
        assert generation.template_id == template.id
        assert generation.source_text == "Tenancy source."
        assert generation.target_kind == TemplateGeneration.TARGET_ISSUE

        # The tool never writes the document itself: no issue is created yet.
        from plane.db.models import Issue

        assert not Issue.issue_objects.filter(project=project).exists()

        # After the job runs to completion, the sections are generated.
        _run_job(generation.id)
        generation.refresh_from_db()
        assert generation.status == "done"
        assert {row.key: row.status for row in generation.section_runs.all()} == {
            "needs": "done",
            "notes": "done",
        }
        assert "<table>" in generation.section_runs.get(key="needs").html
        assert "Just notes." in generation.section_runs.get(key="notes").html

    @pytest.mark.django_db
    def test_a_missing_template_is_not_found(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": "nope", "text": "x"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_source_is_required(self, project, create_user, template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(template.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_create(self, project, stranger, template):
        result = execute_action(
            stranger,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(template.id), "text": "x"},
        )
        assert "error" in result


@pytest.mark.contract
class TestRegenerateAndEditAndFlags:
    @pytest.mark.django_db
    def test_flags_are_listed_and_never_dismissed(self, project, create_user, template, monkeypatch):
        _stub_model(
            monkeypatch,
            {
                "Needs": '{"0": {"rows": [{"from": "Billing", "what": "invoices"}]}}',
                "Notes": "Just notes.",
            },
        )
        created = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(template.id), "text": "Tenancy source."},
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_template_flags",
            {"project_id": str(project.id), "generation_id": created["generation_id"]},
        )
        assert "flags" in result
        assert "unchecked_rules" in result

    @pytest.mark.django_db
    def test_a_card_is_edited(self, project, create_user, template, monkeypatch):
        ProjectTemplateSection.objects.create(
            template=template, key="reqs", heading="Requests", prompt="One card per request.", order=2,
            blocks=[{"type": "cards", "id_prefix": "R", "title_label": "Name",
                     "fields": [{"key": "who", "label": "Who", "kind": "text"}]}],
        )
        _stub_model(
            monkeypatch,
            {
                "Needs": '{"0": {"rows": []}}',
                "Notes": "notes",
                "Requests": '{"0": {"cards": [{"title": "Create", "who": "Admin"}]}}',
            },
        )
        created = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(template.id), "text": "src"},
        )
        # The run must finish before a card has data to edit.
        _run_job(created["generation_id"])
        edited = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_card",
            {
                "project_id": str(project.id),
                "generation_id": created["generation_id"],
                "section_key": "reqs",
                "card_id": "R1",
                "field": "who",
                "value": "Manager",
            },
        )
        assert "error" not in edited, edited
        assert "Manager" in edited["html"]

    @pytest.mark.django_db
    def test_a_stranger_cannot_regenerate(self, project, stranger, template, create_user, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "notes"})
        created = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(template.id), "text": "src"},
        )
        result = execute_action(
            stranger,
            project.workspace.slug,
            "regenerate_template_section",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "section_key": "needs"},
        )
        assert "error" in result


@pytest.mark.contract
class TestVaultDeleteCardNamesEveryFile:
    @pytest.mark.django_db
    def test_the_red_card_lists_both_files(self, project, create_user):
        specs = ProjectVaultFolder.objects.create(project=project, workspace=project.workspace, name="Specs")
        from plane.db.models import FileAsset

        for name in ("a.md", "b.md"):
            asset = FileAsset.objects.create(
                attributes={"name": name, "type": "text/markdown", "size": 1},
                asset=f"tests/{name}", size=1, user=create_user, created_by=create_user,
                entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT, project=project, workspace=project.workspace,
                is_uploaded=True,
            )
            ProjectVaultFile.objects.create(
                project=project, workspace=project.workspace, asset=asset, folder=specs, name=name
            )

        description = describe_action(
            create_user, project.workspace.slug, "vault_delete", {"project_id": str(project.id), "path": "/Specs"}
        )
        assert "2 files" in description
        assert "a.md" in description and "b.md" in description

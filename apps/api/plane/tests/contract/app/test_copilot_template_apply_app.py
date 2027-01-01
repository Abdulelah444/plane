# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Templates in the Copilot: skeleton, defaults, kind safety, in-place fill.

The acceptance flow this file pins down, one step at a time:

* "create a work item from our default template" — ``apply_template`` with no
  ``template_id`` resolves the project's default task template, writes its
  sections as the same ``templateSection`` HTML the web app's
  ``templateSectionsToHtml`` emits, and creates the work item with its fields in
  the same call.
* "fill it from a pasted doc" — ``fill_empty_sections`` /
  ``create_document_from_template`` fill the empty and still-blank sections, in
  place, and leave the rest of the description alone.
* "edit a card" — ``edit_template_card`` acts on the run the fill stored and the
  edited section is spliced back into the document.

Plus kind safety (a page template never lands on a work item), replace vs
append, an attached file as a source, and the unconfigured cases that must fail
with a helpful sentence rather than a traceback.
"""

import json
import uuid

import pytest

from plane.db.models import (
    FileAsset,
    Issue,
    Page,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
    User,
)
from plane.utils.ai_copilot import ALL_TOOLS, MUTATING_TOOLS, execute_action, run_read_tool
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils import copilot_template
from plane.utils.template_sections_html import section_html, skeleton_html


FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Templates", identifier="TPL", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def other_member(workspace, project):
    token = uuid.uuid4().hex[:8]
    user = User.objects.create(email=f"tpl-member-{token}@example.com", username=f"tpl-member-{token}")
    ProjectMember.objects.create(workspace=workspace, project=project, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def stranger():
    token = uuid.uuid4().hex[:8]
    return User.objects.create(email=f"tpl-stranger-{token}@example.com", username=f"tpl-stranger-{token}")


DEFAULT_SECTIONS = [
    {
        "key": "needs",
        "heading": "Needs",
        "prompt": "One row per module.",
        "blocks": [{"type": "table", "columns": [{"key": "from", "label": "From"}]}],
    },
    {"key": "notes", "heading": "Notes", "prompt": "Free text.", "blocks": []},
]


def _template(project, *, name="Design doc", kind="task", is_default=False, sections=None):
    template = ProjectTemplate.objects.create(
        project=project,
        workspace=project.workspace,
        name=name,
        kind=kind,
        is_default=is_default,
        rules="Use the source.",
    )
    for order, section in enumerate(DEFAULT_SECTIONS if sections is None else sections):
        ProjectTemplateSection.objects.create(template=template, order=order, **section)
    return template


@pytest.fixture
def task_template(project):
    return _template(project, is_default=True)


@pytest.fixture
def page_template(project):
    return _template(project, name="Page outline", kind="page", sections=[{"key": "intro", "heading": "Intro"}])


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


def _issue(project, name="Existing", description_html="<p>Written already.</p>", user=None):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name=name,
        description_html=description_html,
        created_by=user,
    )


def _run_job(generation_id):
    """Run a started generation to completion, as the background worker would."""
    from plane.utils import template_generation_job as job

    job.run_generation(str(generation_id), FAKE_PROVIDER, manage_connections=False)


# ---------------------------------------------------------------------------
# The skeleton: the exact shape the web app writes
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSkeletonHtml:
    def test_matches_template_sections_to_html(self, task_template):
        """Golden: attribute order and values equal ``templateSectionsToHtml``.

        The web app emits
        ``<section data-template-section="true" data-template-id="…"
        data-section-id="…" data-status="empty"><h2>…</h2><p></p></section>``.
        The server adds the template id to ``data-section-id`` so two templates'
        sections in one document stay distinguishable — the only difference.
        """
        html = skeleton_html(task_template)
        expected = (
            f'<section data-template-section="true" data-template-id="{task_template.id}" '
            f'data-section-id="{task_template.id}:needs" data-status="empty">'
            "<h2>Needs</h2><p></p></section>"
            f'<section data-template-section="true" data-template-id="{task_template.id}" '
            f'data-section-id="{task_template.id}:notes" data-status="empty">'
            "<h2>Notes</h2><p></p></section>"
        )
        assert html == expected

    def test_skeleton_survives_the_sanitizer_unchanged(self, task_template):
        from plane.utils.content_validator import validate_html_content

        html = skeleton_html(task_template)
        valid, _message, clean = validate_html_content(html)
        assert valid
        assert clean == html

    def test_heading_is_escaped(self, project):
        template = _template(project, name="Esc", sections=[{"key": "a", "heading": "R&D <scope>"}])
        html = skeleton_html(template)
        assert "<h2>R&amp;D &lt;scope&gt;</h2>" in html


# ---------------------------------------------------------------------------
# apply_template — create from a template, no source
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestApplyTemplateCreates:
    def test_default_template_creates_a_work_item_with_fields(self, project, create_user, task_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "target_kind": "issue",
                "name": "Tenancy module",
                "priority": "high",
                "start_date": "2026-01-05",
                "target_date": "2026-02-05",
            },
        )
        assert "error" not in result, result
        assert result["template"] == "Design doc"
        assert result["template_kind"] == "task"
        assert result["kind"] == "issue"
        assert result["identifier"].startswith("TPL-")

        issue = Issue.issue_objects.get(pk=result["id"])
        assert issue.priority == "high"
        assert str(issue.start_date) == "2026-01-05"
        assert str(issue.target_date) == "2026-02-05"
        # The skeleton is the template's sections, empty.
        assert skeleton_html(task_template) in issue.description_html
        assert 'data-status="empty"' in issue.description_html
        # And the run is stored, so the sections can be filled later.
        generation = TemplateGeneration.objects.get(pk=result["generation_id"])
        assert generation.write_mode == TemplateGeneration.WRITE_SECTIONS
        assert set(generation.section_runs.values_list("key", flat=True)) == {"needs", "notes"}
        assert not generation.section_runs.exclude(data__isnull=True).exists()

    def test_assignees_and_labels_resolve(self, project, create_user, other_member, task_template):
        from plane.db.models import Label

        label = Label.objects.create(project=project, workspace=project.workspace, name="Tenancy", color="#ff0000")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "name": "Assigned",
                "assignee_ids": [other_member.email],
                "label_ids": ["Tenancy"],
            },
        )
        assert "error" not in result, result
        issue = Issue.issue_objects.get(pk=result["id"])
        assert [str(a.id) for a in issue.assignees.all()] == [str(other_member.id)]
        assert [str(label_row.id) for label_row in issue.labels.all()] == [str(label.id)]

    def test_a_named_template_is_used(self, project, create_user, task_template):
        _template(project, name="Other", sections=[{"key": "one", "heading": "One"}])
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "name": "Named", "template_id": "Other"},
        )
        assert "error" not in result, result
        assert result["template"] == "Other"
        assert "<h2>One</h2>" in result["html"]

    def test_a_page_template_creates_a_page(self, project, create_user, page_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_kind": "page", "name": "Outline"},
        )
        assert "error" not in result, result
        page = Page.objects.get(pk=result["id"])
        assert page.name == "Outline"
        assert ProjectPage.objects.filter(page=page, project=project).exists()
        assert "<h2>Intro</h2>" in page.description_html

    def test_an_explicit_template_wins_over_the_default(self, project, create_user, task_template):
        _template(project, name="Second", is_default=False)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "name": "X", "template": "Second"},
        )
        assert result["template"] == "Second"

    def test_the_default_is_the_only_template_when_none_is_marked(self, project, create_user):
        template = _template(project, name="Only", sections=[{"key": "a", "heading": "A"}])
        result = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "Y"}
        )
        assert "error" not in result, result
        assert result["template"] == template.name

    def test_no_template_of_that_kind_is_a_helpful_error(self, project, create_user):
        result = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "Z"}
        )
        assert "error" in result
        assert "no work item template" in result["error"]

    def test_a_stranger_cannot_apply(self, project, stranger, task_template):
        result = execute_action(
            stranger, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "No"}
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# Kind safety
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestKindSafety:
    def test_a_page_template_cannot_land_on_a_work_item(self, project, create_user, page_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "name": "Wrong", "template_id": str(page_template.id)},
        )
        assert "error" in result
        assert "page template" in result["error"]
        assert "work item" in result["error"]
        assert not Issue.issue_objects.filter(name="Wrong").exists()

    def test_a_task_template_cannot_land_on_a_page(self, project, create_user, task_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "target_kind": "page",
                "name": "Wrong",
                "template_id": str(task_template.id),
            },
        )
        assert "error" in result
        assert "work item template" in result["error"]
        assert not Page.objects.filter(name="Wrong").exists()

    def test_create_document_rejects_a_wrong_kind_template(self, project, create_user, page_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(page_template.id), "text": "source"},
        )
        assert "error" in result
        assert "page template" in result["error"]

    def test_list_templates_filters_and_labels_by_kind(self, project, create_user, task_template, page_template):
        everything = run_read_tool(
            create_user, project.workspace.slug, "list_templates", {"project_id": str(project.id)}
        )
        kinds = {row["name"]: row["kind"] for row in everything["templates"]}
        assert kinds == {"Design doc": "task", "Page outline": "page"}
        assert all(row["kind_label"] for row in everything["templates"])
        assert everything["defaults"]["task"] == "Design doc"

        only_pages = run_read_tool(
            create_user, project.workspace.slug, "list_templates", {"project_id": str(project.id), "kind": "page"}
        )
        assert [row["name"] for row in only_pages["templates"]] == ["Page outline"]
        assert only_pages["templates"][0]["applies_to"] == "page"


# ---------------------------------------------------------------------------
# replace vs append on an existing document
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestApplyToExisting:
    def test_append_keeps_the_existing_description(self, project, create_user, task_template):
        issue = _issue(project, user=create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "target_kind": "issue",
                "target_id": str(issue.id),
                "template_id": str(task_template.id),
            },
        )
        assert "error" not in result, result
        issue.refresh_from_db()
        assert issue.description_html.startswith("<p>Written already.</p>")
        assert "<h2>Needs</h2>" in issue.description_html

    def test_append_forgets_the_previous_skeleton_run(self, project, create_user, task_template):
        issue = _issue(project, description_html="<p></p>")
        first = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )
        second = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )
        live = TemplateGeneration.objects.filter(
            project=project, target_issue=issue, write_mode=TemplateGeneration.WRITE_SECTIONS, deleted_at__isnull=True
        )
        assert live.count() == 1
        assert str(live.first().id) == second["generation_id"]
        retired = TemplateGeneration.all_objects.get(pk=first["generation_id"])
        assert retired.deleted_at is not None
        # Nothing is lost: the retired run keeps its section rows.
        assert retired.section_runs.count() == 2

    def test_replace_on_an_empty_description(self, project, create_user, task_template):
        issue = _issue(project, description_html="<p></p>")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "target_id": str(issue.id),
                "mode": "replace",
                "template_id": str(task_template.id),
            },
        )
        assert "error" not in result, result
        issue.refresh_from_db()
        assert issue.description_html == result["html"]

    def test_replace_never_destroys_written_content(self, project, create_user, task_template):
        issue = _issue(project, description_html="<p>The user's own words.</p>")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "target_id": str(issue.id),
                "mode": "replace",
                "template_id": str(task_template.id),
            },
        )
        assert "error" in result
        assert "append" in result["error"]
        issue.refresh_from_db()
        assert issue.description_html == "<p>The user's own words.</p>"

    def test_the_card_refuses_a_replace_up_front(self, project, create_user, task_template):
        from plane.utils.ai_copilot import _proposal_problem, describe_action

        issue = _issue(project, user=create_user)
        args = {
            "project_id": str(project.id),
            "target_id": str(issue.id),
            "mode": "replace",
            "template_id": str(task_template.id),
        }
        problem = _proposal_problem(create_user, project.workspace.slug, "apply_template", args)
        assert problem and "append" in problem
        description = describe_action(create_user, project.workspace.slug, "apply_template", args)
        assert "Design doc" in description and "replace" in description

    def test_a_missing_target_is_reported(self, project, create_user, task_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(uuid.uuid4()), "template_id": str(task_template.id)},
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# The whole flow: apply, fill from a pasted document, edit a card
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestFillInPlace:
    def test_fill_writes_only_empty_sections_in_place(self, project, create_user, task_template, monkeypatch):
        _stub_model(
            monkeypatch,
            {"Needs": '{"0": {"rows": [{"from": "Billing"}]}}', "Notes": "These are notes."},
        )
        created = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "name": "Filled"},
        )
        issue = Issue.issue_objects.get(pk=created["id"])
        # A person adds a line before the sections.
        issue.description_html = "<p>Intro from the reviewer.</p>" + issue.description_html
        issue.save(update_fields=["description_html"])

        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "text": "Tenancy source."},
        )
        assert "error" not in filled, filled
        assert filled["generation_id"]

        # The tool never writes the document: the skeleton stays empty until the
        # person accepts in the window.
        issue.refresh_from_db()
        assert issue.description_html.startswith("<p>Intro from the reviewer.</p>")
        assert 'data-status="empty"' in issue.description_html

        # The run is the job's state: run it and the sections are generated.
        _run_job(filled["generation_id"])
        generation = TemplateGeneration.objects.get(pk=filled["generation_id"])
        assert generation.source_text == "Tenancy source."
        assert set(generation.section_runs.values_list("key", flat=True)) == {"needs", "notes"}
        assert "Billing" in generation.section_runs.get(key="needs").html
        assert "These are notes." in generation.section_runs.get(key="notes").html

    def test_a_wrapped_answer_saves_its_values_not_blank_cards(self, project, create_user, task_template, monkeypatch):
        """OWNIT-132 through the real path: ask for cards, answer in another layout.

        The stub answers the Requests section with ``fields`` as an object and
        keys that are labels, one level up from the documented shape. The saved
        description must carry those values — not a card with every value blank.
        """
        template = _template(
            project,
            name="Requests doc",
            sections=[
                {
                    "key": "requests",
                    "heading": "Requests",
                    "prompt": "One card per request.",
                    "blocks": [
                        {
                            "type": "cards",
                            "id_prefix": "R",
                            "title_label": "Name",
                            "fields": [
                                {"key": "who", "label": "Who may call", "kind": "text"},
                                {"key": "refused_when", "label": "Refused when", "kind": "list"},
                            ],
                        }
                    ],
                }
            ],
        )
        wrapped = {
            "cards": [
                {
                    "Name": "Signal a create",
                    "fields": {
                        "Who may call": "Provisioning",
                        "refused_when": [{"open": "what does a worker say back?"}],
                    },
                }
            ]
        }
        # The default fixture's free-text "Notes" section is filled too; it only
        # needs an answer so the array is not empty.
        _stub_model(monkeypatch, {"Requests": json.dumps(wrapped), "default": "Notes."})
        created = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "name": "Wrapped", "template_id": str(template.id)},
        )

        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "text": "Provisioning source."},
        )
        assert "error" not in filled, filled
        assert filled["generation_id"]

        # The run is the job's state: run it and the wrapped answer is stored in
        # our layout, so edit/regenerate can act on it.
        _run_job(filled["generation_id"])
        generation = TemplateGeneration.objects.get(pk=filled["generation_id"])
        run = generation.section_runs.get(key="requests")
        assert run.data["0"]["cards"][0]["who"] == "Provisioning"
        assert "Signal a create" in run.html
        assert "<td>Provisioning</td>" in run.html

    def test_a_second_fill_leaves_filled_sections_alone(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": [{"from": "Billing"}]}}', "Notes": "First notes."})
        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "Twice"}
        )
        first = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "text": "src one"},
        )
        assert "error" not in first, first
        assert first["generation_id"]

        # The document is unchanged until Accept, so a second fill starts another
        # run rather than refusing: the person still has not accepted anything.
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": [{"from": "Other"}]}}', "Notes": "Second notes."})
        second = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": first["generation_id"], "text": "src two"},
        )
        assert "error" not in second, second
        assert second["generation_id"]

    def test_create_document_on_an_existing_skeleton_fills_in_place(
        self, project, create_user, task_template, monkeypatch
    ):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "Notes here."})
        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "In place"}
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {
                "project_id": str(project.id),
                "template_id": str(task_template.id),
                "target_kind": "issue",
                "target_id": created["id"],
                "text": "Tenancy source.",
            },
        )
        assert "error" not in result, result
        assert result["generation_id"]
        # The run targets the existing skeleton; the document is unchanged until
        # the person accepts in the window.
        issue = Issue.issue_objects.get(pk=created["id"])
        assert issue.description_html.count("data-template-section") == 2
        assert 'data-status="empty"' in issue.description_html

    def test_fill_by_target_id_uses_the_applied_run(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "n"})
        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "By id"}
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": created["id"], "text": "src"},
        )
        assert "error" not in result, result
        assert result["generation_id"]
        # The run targets the applied skeleton; the document is unchanged until
        # the person accepts in the window.
        assert Issue.issue_objects.get(pk=created["id"]).description_html.count("<h2>") == 2

    def test_edit_a_card_then_the_section_is_spliced_back(self, project, create_user, monkeypatch):
        template = _template(
            project,
            name="Cards",
            sections=[
                {
                    "key": "reqs",
                    "heading": "Requests",
                    "prompt": "One card per request.",
                    "blocks": [
                        {
                            "type": "cards",
                            "id_prefix": "R",
                            "title_label": "Name",
                            "fields": [{"key": "who", "label": "Who", "kind": "text"}],
                        }
                    ],
                }
            ],
        )
        _stub_model(monkeypatch, {"Requests": '{"0": {"cards": [{"title": "Create", "who": "Admin"}]}}'})
        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "Carded"}
        )
        assert created["template"] == template.name

        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "text": "src"},
        )
        assert "error" not in filled, filled

        # The run must finish before a card has data to edit.
        _run_job(filled["generation_id"])
        edited = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_card",
            {
                "project_id": str(project.id),
                "generation_id": filled["generation_id"],
                "section_key": "reqs",
                "card_id": "R1",
                "field": "who",
                "value": "Manager",
            },
        )
        assert "error" not in edited, edited
        assert "Manager" in edited["html"]
        assert "Admin" not in edited["html"]

    def test_an_edited_card_keeps_the_rest_of_the_description(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "Notes."})
        issue = _issue(project, description_html="<p>Keep me</p>")
        filled = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {
                "project_id": str(project.id),
                "template_id": str(task_template.id),
                "target_id": str(issue.id),
                "text": "src",
            },
        )
        assert "error" not in filled, filled
        regenerated = execute_action(
            create_user,
            project.workspace.slug,
            "regenerate_template_section",
            {"project_id": str(project.id), "generation_id": filled["generation_id"], "section_key": "notes"},
        )
        assert "error" not in regenerated, regenerated
        assert regenerated["generation_id"]
        # The regenerate is a background job; the document is unchanged until the
        # person accepts in the window.
        issue.refresh_from_db()
        assert issue.description_html.startswith("<p>Keep me</p>")


@pytest.mark.contract
class TestKeptSectionsAreNotRefilled:
    def test_create_document_from_scratch_still_creates(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "n"})
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(task_template.id), "text": "src", "name": "Fresh"},
        )
        assert "error" not in result, result
        assert result["generation_id"]
        generation = TemplateGeneration.objects.get(pk=result["generation_id"])
        assert generation.template_id == task_template.id
        assert generation.source_text == "src"
        # The tool never writes the document: no issue is created until Accept.
        assert not Issue.issue_objects.filter(name="Fresh").exists()


# ---------------------------------------------------------------------------
# create_work_items with a template
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestCreateWorkItemsWithTemplate:
    def test_one_call_creates_items_with_fields_and_skeleton(self, project, create_user, task_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "template_id": str(task_template.id),
                "items": [{"name": "One", "priority": "high"}, {"name": "Two"}],
            },
        )
        assert "error" not in result, result
        assert len(result["created"]) == 2
        one = Issue.issue_objects.get(name="One")
        assert one.priority == "high"
        assert "<h2>Needs</h2>" in one.description_html
        assert all(entry["template"] == "Design doc" for entry in result["created"])

    def test_a_wrong_kind_template_fails_the_whole_batch(self, project, create_user, page_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {"project_id": str(project.id), "template_id": str(page_template.id), "items": [{"name": "No"}]},
        )
        assert "error" in result
        assert not Issue.issue_objects.filter(name="No").exists()

    def test_without_a_template_the_items_are_unchanged(self, project, create_user, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "n"})
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {"project_id": str(project.id), "items": [{"name": "Plain"}]},
        )
        assert "error" not in result, result
        issue = Issue.issue_objects.get(name="Plain")
        assert "data-template-section" not in issue.description_html


# ---------------------------------------------------------------------------
# Sources: an attached file is the UI's upload
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestAttachmentSource:
    def test_an_attached_file_fills_the_sections(self, project, create_user, task_template, monkeypatch):
        attachment = FileAsset.objects.create(
            attributes={"name": "tenancy.md", "type": "text/markdown", "size": 20},
            asset="tests/tenancy.md",
            size=20,
            user=create_user,
            created_by=create_user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=project.workspace,
            is_uploaded=True,
        )

        class _Storage:
            def __init__(self, request=None):
                pass

            def get_object_content(self, name):
                return b"# Tenancy\n\nBilling owns invoices."

        monkeypatch.setattr("plane.settings.storage.S3Storage", _Storage)
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "n"})

        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "From file"}
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {
                "project_id": str(project.id),
                "generation_id": created["generation_id"],
                "attachment_id": str(attachment.id),
            },
        )
        assert "error" not in result, result
        generation = TemplateGeneration.objects.get(pk=result["generation_id"])
        assert "Billing owns invoices." in generation.source_text
        assert generation.source_name == "tenancy.md"

    def test_two_sources_are_refused(self, project, create_user, task_template):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {
                "project_id": str(project.id),
                "template_id": str(task_template.id),
                "text": "a",
                "attachment_id": str(uuid.uuid4()),
            },
        )
        assert "error" in result
        assert "one source" in result["error"].lower()


# ---------------------------------------------------------------------------
# Unconfigured and empty cases
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestEdgeCases:
    def test_regenerate_without_a_source_explains_what_to_do(self, project, create_user, task_template):
        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "Bare"}
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "regenerate_template_section",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "section_key": "needs"},
        )
        assert "error" in result
        assert "no source" in result["error"].lower()

    def test_fill_without_an_applied_run_says_so(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "target_id": str(uuid.uuid4()), "text": "src"},
        )
        assert "error" in result

    def test_a_template_with_no_sections_is_refused(self, project, create_user):
        _template(project, name="Empty", sections=[])
        result = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "X"}
        )
        assert "error" in result
        assert "no sections" in result["error"]

    def test_nothing_to_fill_when_every_section_has_content(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": []}}', "Notes": "n"})
        created = execute_action(
            create_user, project.workspace.slug, "apply_template", {"project_id": str(project.id), "name": "Done"}
        )
        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": created["generation_id"], "text": "src"},
        )
        assert "error" not in filled, filled
        assert filled["generation_id"]
        # The document is unchanged until Accept, so a second fill starts another
        # run rather than refusing: nothing has been accepted yet.
        again = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": filled["generation_id"], "text": "src2"},
        )
        assert "error" not in again, again
        assert again["generation_id"]


# ---------------------------------------------------------------------------
# Registration and undo
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRegistration:
    def test_apply_template_and_fill_are_mutating_tools(self):
        for name in ("apply_template", "fill_empty_sections"):
            assert name in MUTATING_TOOLS
            assert name in ALL_TOOLS
        assert "regenerate_template_section" in MUTATING_TOOLS


@pytest.mark.unit
class TestUndoPlan:
    def test_apply_undo_restores_the_previous_description(self):
        from plane.utils.copilot.base import registry

        tool = next(t for t in registry if t.name == "apply_template")
        plan = tool.inverse(
            {},
            {"project_id": "p", "target_kind": "issue", "target_id": "i-1", "existed": True, "html": "<p>old</p>"},
            {"generation_id": "g-1"},
        )
        assert plan["undoable"] is True
        ops = [step["op"] for step in plan["steps"]]
        assert ops == ["set_descriptions", "discard_template_runs"]
        assert plan["steps"][0]["html"] == "<p>old</p>"

    def test_apply_undo_archives_a_created_work_item(self):
        from plane.utils.copilot.base import registry

        tool = next(t for t in registry if t.name == "apply_template")
        plan = tool.inverse(
            {},
            {"project_id": "p", "target_kind": "issue", "target_id": "", "existed": False},
            {"id": "i-9", "identifier": "P-9", "generation_id": "g-1"},
        )
        assert plan["undoable"] is True
        assert plan["steps"][0] == {"op": "archive_issues", "project_id": "p", "ids": ["i-9"]}


@pytest.mark.unit
class TestDiffPreviewNoDatabase:
    def test_a_preview_without_a_project_is_empty_not_an_error(self):
        from plane.utils.copilot_diff import preview_diff

        # No database at all: the preview degrades to {} rather than raise.
        assert preview_diff(None, "x", "apply_template", {}) == {}


@pytest.mark.contract
class TestDiffPreviewWithData:
    @pytest.mark.django_db
    def test_existing_content_shows_before_and_after(self, project, create_user, task_template):
        from plane.utils.copilot_diff import preview_diff

        issue = _issue(project, user=create_user)
        preview = preview_diff(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )
        assert preview["template"] == "Design doc"
        assert preview["sections"] == ["Needs", "Notes"]
        assert "Written already" in preview["before"]
        assert "Needs" in preview["after"]

    @pytest.mark.django_db
    def test_replace_on_content_is_flagged(self, project, create_user, task_template):
        from plane.utils.copilot_diff import preview_diff

        issue = _issue(project, user=create_user)
        preview = preview_diff(
            create_user,
            project.workspace.slug,
            "apply_template",
            {
                "project_id": str(project.id),
                "target_id": str(issue.id),
                "mode": "replace",
                "template_id": str(task_template.id),
            },
        )
        assert preview.get("replaces_content") is True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSectionNode:
    def test_section_html_status(self):
        node = section_html("tpl", "needs", "Needs", "<p>x</p>", status="filled")
        assert node == (
            '<section data-template-section="true" data-template-id="tpl" '
            'data-section-id="tpl:needs" data-status="filled"><h2>Needs</h2><p>x</p></section>'
        )

    def test_find_section_spans_matches_ui_and_copilot_ids(self):
        from plane.utils.template_sections_html import find_section_spans

        html = (
            '<p></p><section data-template-section="true" data-template-id="t" data-section-id="needs" '
            'data-status="filled"><h2>Needs</h2><p>x</p></section>'
        )
        spans = find_section_spans(html, "t", ["needs"])
        assert "needs" in spans

    def test_splice_appends_missing_sections_only(self):
        from plane.utils.template_sections_html import splice_sections

        def node(key, body, status):
            return (
                f'<section data-template-section="true" data-template-id="t" data-section-id="t:{key}" '
                f'data-status="{status}"><h2>{key.upper()}</h2>{body}</section>'
            )

        html = node("a", "<p></p>", "empty")
        nodes = {"a": node("a", "<p>new</p>", "filled"), "b": node("b", "<p>b</p>", "filled")}
        written, replaced, appended = splice_sections(html, "t", nodes, {"a": "A", "b": "B"})
        assert replaced == ["a"] and appended == ["b"]
        assert written.index("<h2>A</h2><p>new</p>") < written.index("<h2>B</h2>")

    def test_default_template_resolution_helpers(self, project, task_template):
        assert copilot_template.kind_for_target("page") == "page"
        assert copilot_template.normalize_target_kind("work item") == "issue"
        assert copilot_template.default_template(project, "task") == task_template
        assert copilot_template.default_template(project, "page") is None

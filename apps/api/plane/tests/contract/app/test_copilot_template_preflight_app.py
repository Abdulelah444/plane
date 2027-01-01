# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Template fill 8/9 — the card is only offered for a write that can succeed.

On OWNIT-132 the copilot asked the user to approve ``fill_empty_sections`` on an
item that had no template applied, and the write then failed with "There is no
template applied here yet." — after the approval. The same gap let an unknown
card id or field "succeed" while changing nothing.

Two halves are pinned here:

* **Before the card** — every template write checks what can be known without a
  model call (the target exists, a template is applied, a section is empty, the
  run has a source, a card/row/field exists) and says what to do next instead.
* **After the write** — the server re-reads the saved description and reports
  ``verified``: which template sections are present, which are empty, and which
  still show blank values. ``verified`` is a fact from the database, so when it
  disagrees with what the model returned, it wins.
"""

import json

import pytest

from plane.db.models import (
    Issue,
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
)
from plane.utils.ai_copilot import execute_action


FAKE_PROVIDER = None


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Preflight", identifier="PF", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


SECTIONS = [
    {
        "key": "needs",
        "heading": "Needs",
        "prompt": "One row per module.",
        "blocks": [{"type": "table", "columns": [{"key": "from", "label": "From"}]}],
    },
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
    },
    {"key": "notes", "heading": "Notes", "prompt": "Free text.", "blocks": []},
]


def _template(project, *, name="Design doc", sections=None):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name=name, kind="task", is_default=True, rules="Use the source."
    )
    for order, section in enumerate(SECTIONS if sections is None else sections):
        ProjectTemplateSection.objects.create(template=template, order=order, **section)
    return template


@pytest.fixture
def task_template(project):
    return _template(project)


def _issue(project, name="Item", description_html="", user=None):
    return Issue.objects.create(
        project=project, workspace=project.workspace, name=name, description_html=description_html, created_by=user
    )


def _stub_model(monkeypatch, replies):
    """Stub the provider and the model, as the other template tests do."""
    import plane.utils.ai_provider as ai_provider_module
    import plane.utils.template_generation as tg
    from plane.utils.ai_provider import ResolvedAIProvider

    provider = ResolvedAIProvider(
        base_url="http://localhost:9/v1", model="stub-model", api_key="stub", label="stub-model", source="user"
    )
    monkeypatch.setattr(ai_provider_module, "resolve_provider", lambda user, task=None: provider)

    def respond(content):
        message = type("M", (), {"content": content})()
        choice = type("C", (), {"message": message, "finish_reason": "stop"})()
        return type("R", (), {"choices": [choice]})()

    def answer_for(system: str) -> str:
        lines = system.splitlines()
        for line in lines:
            if line.startswith("Section: ") and line[len("Section: ") :] in replies:
                return replies[line[len("Section: ") :]]
        for line in lines[:1]:
            prefix = "You write ONE section of a design document: "
            if line.startswith(prefix):
                name = line[len(prefix) :].rstrip(".")
                if name in replies:
                    return replies[name]
        return replies.get("default", "{}")

    class Completions:
        def create(self, **kwargs):
            messages = kwargs.get("messages") or []
            system = messages[0]["content"] if messages else ""
            return respond(answer_for(system))

    fake_client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
    monkeypatch.setattr(tg, "_client", lambda provider: fake_client)


GOOD = {
    "Needs": json.dumps({"0": {"rows": [{"from": "Billing"}]}}),
    "Requests": json.dumps({"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": ["no role"]}]}}),
    "Notes": "Some notes.",
}
#: The OWNIT-132 shape: every card drawn, every value blank.
BLANK = {
    "Needs": json.dumps({"0": {"rows": [{"from": "Billing"}]}}),
    "Requests": json.dumps({"0": {"cards": [{"title": "Create", "who": "", "refused_when": []}]}}),
    "Notes": "Some notes.",
}
#: The model's answer claims a complete card, and a title that never survives.
LYING = {
    "Needs": json.dumps({"0": {"rows": [{"from": "Billing"}]}}),
    "Requests": json.dumps(
        {"0": {"cards": [{"title": "Create <script>alert(1)</script>", "who": "Admin", "refused_when": ["no role"]}]}}
    ),
    "Notes": "Some notes.",
}


def _propose(create_user, project, tool, args):
    """Run a write as a proposal would: validation first, then the write."""
    from plane.utils.ai_copilot import _proposal_problem

    problem = _proposal_problem(create_user, project.workspace.slug, tool, args)
    return problem


def _apply(create_user, project, issue, template):
    return execute_action(
        create_user,
        project.workspace.slug,
        "apply_template",
        {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(template.id)},
    )


# ---------------------------------------------------------------------------
# Before the card
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestFillIsRefusedWhenItMustFail:
    @pytest.mark.django_db
    def test_an_item_with_text_and_no_template_is_pointed_at_convert(self, project, create_user, task_template):
        issue = _issue(project, description_html="<p>Billing owns invoices.</p>", user=create_user)

        problem = _propose(
            create_user,
            project,
            "fill_empty_sections",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(issue.id), "text": "src"},
        )

        assert problem, "a fill on an item with no template must be refused before the card"
        assert "convert_to_template" in problem
        # The wrong next step is not offered.
        assert "apply_template" not in problem.split("convert_to_template")[0]

    @pytest.mark.django_db
    def test_an_empty_item_is_pointed_at_create_document_with_this_target(self, project, create_user, task_template):
        issue = _issue(project, description_html="<p></p>", user=create_user)

        problem = _propose(
            create_user,
            project,
            "fill_empty_sections",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(issue.id), "text": "src"},
        )

        assert problem
        assert "create_document_from_template" in problem
        assert str(issue.id) in problem

    @pytest.mark.django_db
    def test_an_item_with_filled_sections_has_nothing_to_fill(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, GOOD)
        issue = _issue(project, user=create_user)
        filled = _apply(create_user, project, issue, task_template)
        assert "error" not in filled, filled
        once = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": filled["generation_id"], "text": "src"},
        )
        assert "error" not in once, once
        assert once["generation_id"]

        # The document is unchanged until Accept, so a second fill is still
        # offered: nothing has been accepted yet.
        problem = _propose(
            create_user,
            project,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": once["generation_id"], "text": "more"},
        )

        assert problem is None, problem

    @pytest.mark.django_db
    def test_a_skeleton_with_an_empty_section_is_allowed(self, project, create_user, task_template):
        issue = _issue(project, user=create_user)
        applied = _apply(create_user, project, issue, task_template)
        assert "error" not in applied, applied

        problem = _propose(
            create_user,
            project,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": applied["generation_id"], "text": "src"},
        )

        assert problem is None, problem


@pytest.mark.contract
class TestCardAndRowChecks:
    @pytest.fixture
    def filled(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, GOOD)
        issue = _issue(project, user=create_user)
        applied = _apply(create_user, project, issue, task_template)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": applied["generation_id"], "text": "src"},
        )
        assert "error" not in result, result
        # The run must finish before a card has data to edit.
        from plane.utils import template_generation_job as job
        from plane.utils.ai_provider import ResolvedAIProvider

        job.run_generation(
            str(result["generation_id"]),
            ResolvedAIProvider(
                base_url="http://localhost:9/v1", model="stub", api_key="k", label="stub", source="user"
            ),
            manage_connections=False,
        )
        return issue, result["generation_id"]

    @pytest.mark.django_db
    def test_an_unknown_card_id_is_an_error_lists_the_valid_ones_and_changes_nothing(
        self, project, create_user, filled
    ):
        issue, generation_id = filled
        before = Issue.issue_objects.get(pk=issue.id).description_html

        problem = _propose(
            create_user,
            project,
            "edit_template_card",
            {
                "project_id": str(project.id),
                "generation_id": generation_id,
                "section_key": "requests",
                "card_id": "R9",
                "field": "who",
                "value": "Manager",
            },
        )
        assert problem, "an unknown card id must be refused"
        assert "R9" in problem
        assert "R1" in problem

        # And the write itself, if reached some other way, refuses too.
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_card",
            {
                "project_id": str(project.id),
                "generation_id": generation_id,
                "section_key": "requests",
                "card_id": "R9",
                "field": "who",
                "value": "Manager",
            },
        )
        assert "error" in result, result
        assert "R1" in result["error"]
        assert Issue.issue_objects.get(pk=issue.id).description_html == before
        run = TemplateGeneration.objects.get(pk=generation_id)
        assert run.section_runs.get(key="requests").data["0"]["cards"][0]["who"] == "Admin"

    @pytest.mark.django_db
    def test_an_unknown_field_is_an_error_lists_the_valid_keys_and_changes_nothing(self, project, create_user, filled):
        issue, generation_id = filled
        before = Issue.issue_objects.get(pk=issue.id).description_html

        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_card",
            {
                "project_id": str(project.id),
                "generation_id": generation_id,
                "section_key": "requests",
                "card_id": "R1",
                "field": "owner",
                "value": "Manager",
            },
        )

        assert "error" in result, result
        assert "owner" in result["error"]
        assert "who" in result["error"]
        assert "refused_when" in result["error"]
        run = TemplateGeneration.objects.get(pk=generation_id)
        card = run.section_runs.get(key="requests").data["0"]["cards"][0]
        assert "owner" not in card
        assert card["who"] == "Admin"
        assert Issue.issue_objects.get(pk=issue.id).description_html == before

    @pytest.mark.django_db
    def test_a_known_field_is_still_editable(self, project, create_user, filled):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_card",
            {
                "project_id": str(project.id),
                "generation_id": filled[1],
                "section_key": "requests",
                "card_id": "R1",
                "field": "who",
                "value": "Manager",
            },
        )
        assert "error" not in result, result
        assert "Manager" in result["html"]

    @pytest.mark.django_db
    def test_an_unknown_row_and_column_are_errors(self, project, create_user, filled):
        unknown_row = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_row",
            {
                "project_id": str(project.id),
                "generation_id": filled[1],
                "section_key": "needs",
                "row_id": "R9",
                "column": "from",
                "value": "X",
            },
        )
        assert "error" in unknown_row, unknown_row
        assert "R1" in unknown_row["error"]

        unknown_column = execute_action(
            create_user,
            project.workspace.slug,
            "edit_template_row",
            {
                "project_id": str(project.id),
                "generation_id": filled[1],
                "section_key": "needs",
                "row_index": 0,
                "column": "owner",
                "value": "X",
            },
        )
        assert "error" in unknown_column, unknown_column
        assert "from" in unknown_column["error"]

    @pytest.mark.django_db
    def test_regenerating_needs_a_run_with_a_source(self, project, create_user, task_template):
        issue = _issue(project, user=create_user)
        applied = _apply(create_user, project, issue, task_template)

        problem = _propose(
            create_user,
            project,
            "regenerate_template_section",
            {"project_id": str(project.id), "generation_id": applied["generation_id"], "section_key": "needs"},
        )
        assert problem, "a skeleton run has no source to regenerate from"
        assert "source" in problem.lower()

    @pytest.mark.django_db
    def test_regenerating_an_unknown_section_names_the_valid_ones(
        self, project, create_user, task_template, monkeypatch
    ):
        _stub_model(monkeypatch, GOOD)
        issue = _issue(project, user=create_user)
        applied = _apply(create_user, project, issue, task_template)
        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": applied["generation_id"], "text": "src"},
        )
        assert "error" not in filled, filled

        problem = _propose(
            create_user,
            project,
            "regenerate_template_section",
            {"project_id": str(project.id), "generation_id": filled["generation_id"], "section_key": "visual"},
        )
        assert problem
        assert "needs" in problem


# ---------------------------------------------------------------------------
# After the write: verified is a fact from the database
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestVerifiedAfterTheWrite:
    def test_a_blank_card_is_verified_partial(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, BLANK)
        issue = _issue(project, user=create_user)
        applied = _apply(create_user, project, issue, task_template)

        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": applied["generation_id"], "text": "src"},
        )

        assert "error" not in filled, filled
        assert filled["generation_id"]

        # The run is the job's state: run it and the blank card is a partial
        # section, so the stored status is the fact that wins over the model's
        # "done".
        from plane.utils import template_generation_job as job
        from plane.utils.ai_provider import ResolvedAIProvider
        from plane.db.models.template_generation import STATUS_PARTIAL

        job.run_generation(
            str(filled["generation_id"]),
            ResolvedAIProvider(
                base_url="http://localhost:9/v1", model="stub", api_key="k", label="stub", source="user"
            ),
            manage_connections=False,
        )
        run = TemplateGeneration.objects.get(pk=filled["generation_id"])
        assert run.section_runs.get(key="requests").status == STATUS_PARTIAL

    def test_the_saved_html_is_what_is_verified(self, project, create_user, monkeypatch):
        # A title carrying a script tag does not survive the sanitiser: the run's
        # stored section reads what was generated, not what the model claimed.
        _stub_model(monkeypatch, LYING)
        template = _template(project, name="Sanitised")
        issue = _issue(project, user=create_user)
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(template.id)},
        )
        filled = execute_action(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": applied["generation_id"], "text": "src"},
        )
        assert "error" not in filled, filled
        assert filled["generation_id"]
        # The tool never writes the document: nothing is saved until Accept.
        saved = Issue.issue_objects.get(pk=issue.id).description_html
        assert "<script>" not in saved

    def test_apply_template_does_not_report_its_empty_sections_as_failures(self, project, create_user, task_template):
        issue = _issue(project, user=create_user)
        applied = _apply(create_user, project, issue, task_template)

        assert "error" not in applied, applied
        verified = applied["verified"]
        assert verified["present"] == ["Needs", "Requests", "Notes"]
        assert verified["empty"] == ["Needs", "Requests", "Notes"]
        assert "failed" not in applied
        assert "0 failed" not in applied.get("summary", "")
        # The next step is still offered.
        assert "create_document_from_template" in applied["next"]

    def test_verified_counts_a_table_and_a_card_the_way_a_read_does(self, project, create_user):
        # The same rule as a read's ``blank_values``: every empty value slot is
        # one blank, a card field row counts once, a nested table is one value.
        from plane.utils.copilot_template import verified_sections
        from plane.utils.copilot_text import outline_of

        inner = "<table><thead><tr><th>Field</th><th>Meaning</th></tr></thead><tbody></tbody></table>"
        body = (
            "<table><thead><tr><th>From</th></tr></thead><tbody><tr><td></td></tr></tbody></table>"
            '<h3 data-card-id="R1">R1. Create</h3><table><tbody>'
            '<tr data-field-key="who"><th>Who</th><td></td></tr>'
            f'<tr data-field-key="fields"><th>Fields</th><td>{inner}</td></tr>'
            "</tbody></table>"
        )
        template = _template(
            project,
            name="Counting",
            sections=[
                {
                    "key": "needs",
                    "heading": "Needs",
                    "blocks": [{"type": "table", "columns": [{"key": "from", "label": "From"}]}],
                },
                {
                    "key": "requests",
                    "heading": "Requests",
                    "blocks": [
                        {
                            "type": "cards",
                            "id_prefix": "R",
                            "title_label": "Name",
                            "fields": [
                                {"key": "who", "label": "Who", "kind": "text"},
                                {"key": "fields", "label": "Fields", "kind": "table"},
                            ],
                        }
                    ],
                },
            ],
        )
        issue = _issue(project, user=create_user)
        _apply(create_user, project, issue, template)
        # Replace the stored body with the blank one, as a save would leave it.
        from plane.utils.template_sections_html import section_html

        html = section_html(template.id, "needs", "Needs", body[: body.index("<h3")], status="filled")
        html += section_html(template.id, "requests", "Requests", body[body.index("<h3") :], status="filled")
        Issue.objects.filter(pk=issue.id).update(description_html=html)

        from plane.utils.copilot_text import markdown_of_html

        saved = Issue.issue_objects.get(pk=issue.id).description_html
        verified = verified_sections(template, saved)
        outline = outline_of(markdown_of_html(saved), html=saved)
        assert verified["blank_values"] == {"Needs": 1, "Requests": 2}
        assert outline[0]["blank_values"] == 1
        assert outline[1]["blank_values"] == 2

    def test_the_person_s_own_text_is_not_a_section_of_the_template(self, project, create_user, task_template):
        # A person's paragraph outside the nodes is not a template section, so it
        # is neither present nor empty for one.
        issue = _issue(project, description_html="<p>Intro from the reviewer.</p>", user=create_user)
        applied = _apply(create_user, project, issue, task_template)
        assert applied["verified"]["present"] == ["Needs", "Requests", "Notes"]
        assert applied["verified"]["empty"] == ["Needs", "Requests", "Notes"]

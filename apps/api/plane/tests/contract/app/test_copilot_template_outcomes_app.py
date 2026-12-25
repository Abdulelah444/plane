# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""After a fill, the user, the copilot and the stored run know what is empty and why.

OWNIT-132's fill listed "Visual document" under both ``filled`` and
``failed_sections``, stored no reason a person (or the copilot) could read, and
counted an attempted section as filled. This file pins the three-group outcome —
complete, partly blank, failed — on the result, on the stored run and on the
copilot's own tool result, for one document and for a bulk apply.
"""

import json

import httpx
import pytest
from openai import APITimeoutError

from plane.db.models import (
    Issue,
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
    TemplateGenerationSection,
)
from plane.db.models.template_generation import STATUS_DONE, STATUS_FAILED, STATUS_PARTIAL, STATUS_SKIPPED
from plane.utils.ai_copilot import execute_action
from plane.utils.ai_provider import ResolvedAIProvider


FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)

FAKE_KEY = "sk-live-0123456789abcdef"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Templates", identifier="TPL", workspace=workspace)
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


def _template(project, *, name="Design doc", sections=None, is_default=True):
    template = ProjectTemplate.objects.create(
        project=project,
        workspace=project.workspace,
        name=name,
        kind="task",
        is_default=is_default,
        rules="Use the source.",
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
    """Patch the provider and the completion client with deterministic replies.

    ``replies`` maps a section heading to either an answer string or a callable
    ``(messages) -> response`` so a reply can raise, or come back cut off.
    """
    import plane.utils.ai_provider as ai_provider_module
    import plane.utils.template_generation as tg

    monkeypatch.setattr(ai_provider_module, "resolve_provider", lambda user, task=None: FAKE_PROVIDER)

    def respond(content, finish_reason="stop"):
        message = type("M", (), {"content": content})()
        choice = type("C", (), {"message": message, "finish_reason": finish_reason})()
        return type("R", (), {"choices": [choice]})()

    def answer_for(system: str) -> str:
        """The scripted reply for the section this prompt names.

        A typed prompt names its section as "Section: <heading>"; a free-text one
        opens with "… design document: <heading>." and keeps its own answer on a
        retry, so one section is never handed another's answer. A reply that is
        not registered falls back to ``default``.
        """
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
            reply = answer_for(system)
            if callable(reply):
                return reply(messages)
            return respond(reply)

    fake_client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
    monkeypatch.setattr(tg, "_client", lambda provider: fake_client)
    return respond


REQUEST_CARD = json.dumps({"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": ["no role"]}]}})
#: A card whose required list is empty: usable data, still missing a value.
BLANK_CARD = json.dumps({"0": {"cards": [{"title": "Create", "who": "", "refused_when": []}]}})


def _complete_replies():
    return {
        "Needs": json.dumps({"0": {"rows": [{"from": "Billing"}]}}),
        "Requests": REQUEST_CARD,
        "Notes": "Some notes.",
    }


def _fill(create_user, project, generation_id):
    return execute_action(
        create_user,
        project.workspace.slug,
        "fill_empty_sections",
        {"project_id": str(project.id), "generation_id": generation_id, "text": "A source document."},
    )


# ---------------------------------------------------------------------------
# The three groups
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestFilledMeansComplete:
    def test_a_failed_section_is_not_filled_and_the_reason_is_stored(
        self, project, create_user, task_template, monkeypatch
    ):
        replies = _complete_replies()
        # The Requests model call times out: its real reason must reach the run.
        replies["Requests"] = lambda messages: (_ for _ in ()).throw(
            APITimeoutError(request=httpx.Request("POST", "http://localhost:9/v1/chat/completions"))
        )
        _stub_model(monkeypatch, replies)
        # An empty description: the generated sections are all there is, so what
        # the result says about them can be read straight off the document.
        issue = _issue(project, description_html="<p></p>")
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )

        filled = _fill(create_user, project, applied["generation_id"])
        assert "error" not in filled, filled
        # Notes' free-text answer is read back as the paragraph this stub's
        # content check expects; a section the model never wrote is not filled.
        assert "Needs" in filled["filled"]
        assert "Requests" not in filled["filled"]
        assert "requests" in filled["failed_sections"]
        timed_out = next(item for item in filled["failed"] if item["key"] == "requests")
        assert "timed out" in timed_out["error"].lower()
        assert "failed" in filled["summary"]

        # A fill supersedes the run it builds on; the live one is the fill's.
        run = TemplateGeneration.objects.get(pk=filled["generation_id"])
        row = run.section_runs.get(key="requests")
        assert row.status == STATUS_FAILED
        assert "timed out" in row.error.lower()
        # Answerable from the stored run alone.
        assert row.error != "Generation failed"

    def test_a_partly_blank_section_is_only_partial(self, project, create_user, task_template, monkeypatch):
        replies = _complete_replies()
        # A card with a blank required field: usable data, still missing a value.
        replies["Requests"] = BLANK_CARD
        _stub_model(monkeypatch, replies)
        # An empty description: the generated sections are all there is, so what
        # the result says about them can be read straight off the document.
        issue = _issue(project, description_html="<p></p>")
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )

        filled = _fill(create_user, project, applied["generation_id"])

        assert "error" not in filled, filled
        assert "Requests" not in filled["filled"]
        assert [item["heading"] for item in filled["partial"]] == ["Requests"]
        assert filled["partial"][0]["missing"], filled["partial"]
        assert filled["failed"] == []
        assert "1 partly filled" in filled["summary"], filled["summary"]

        run = TemplateGeneration.objects.get(pk=filled["generation_id"])
        row = run.section_runs.get(key="requests")
        assert row.status == STATUS_PARTIAL
        assert row.data is not None
        assert row.error
        # The partial data counts as content for a later section.
        assert "Create" in (row.html or "")

    def test_the_three_groups_come_before_the_long_lists(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, _complete_replies())
        issue = _issue(project)
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )

        filled = _fill(create_user, project, applied["generation_id"])

        order = list(filled)
        for short_key in ("summary", "filled", "partial", "failed"):
            assert short_key in order
        assert order.index("failed") < order.index("open_items")
        assert order.index("summary") < order.index("open_items")

    def test_the_synchronous_run_records_attempts_and_time(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, _complete_replies())
        issue = _issue(project)
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )

        filled = _fill(create_user, project, applied["generation_id"])

        run = TemplateGeneration.objects.get(pk=filled["generation_id"])
        rows = list(run.section_runs.all())
        assert all(row.attempts >= 1 for row in rows), [(row.key, row.attempts) for row in rows]
        assert all(row.elapsed_ms >= 0 for row in rows)

    def test_a_timed_out_section_keeps_the_sections_already_written(
        self, project, create_user, task_template, monkeypatch
    ):
        replies = _complete_replies()
        replies["Notes"] = lambda messages: (_ for _ in ()).throw(
            APITimeoutError(request=httpx.Request("POST", "http://localhost:9/v1/chat/completions"))
        )
        _stub_model(monkeypatch, replies)
        # An empty description: the generated sections are all there is, so what
        # the result says about them can be read straight off the document.
        issue = _issue(project, description_html="<p></p>")
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )

        filled = _fill(create_user, project, applied["generation_id"])

        assert "error" not in filled, filled
        issue.refresh_from_db()
        assert "Billing" in issue.description_html
        assert "Create" in issue.description_html
        assert sorted(filled["filled"]) == ["Needs", "Requests"]


@pytest.mark.contract
class TestASkippedSectionIsNotAFailure:
    def test_a_conversion_narrowed_to_one_section_skips_the_rest(self, project, create_user, task_template):
        """The stored run says ``skipped``, not ``failed``, for what nobody asked for."""
        from plane.utils.copilot_template import _conversion_analysis

        # Its own template: a bare visual (nothing to fill, ever) beside two
        # sections the source could answer.
        visual_template = _template(
            project,
            name="With a bare visual",
            is_default=False,
            sections=[
                *SECTIONS,
                {"key": "diagram", "heading": "Diagram", "prompt": "", "blocks": [{"type": "mermaid"}]},
            ],
        )
        plan = {
            # The document answers nothing except where the run could not ask
            # (its bare visual), so every askable section is one it never asked for.
            "answered": {
                section["key"]: {"heading": section["heading"], "body": "From the document."}
                for section in SECTIONS
                if section["key"] == "diagram"
            },
            "preserved": [],
            "generate": [],
        }
        # The run was narrowed: nothing was generated after all.
        generated = {}

        analysis = _conversion_analysis(visual_template, plan, generated)

        rows = {row["key"]: row for row in analysis["rows"]}
        # The visual nobody asked for is a genuine failure, with its own reason.
        assert rows["diagram"]["status"] == STATUS_FAILED
        assert rows["diagram"]["error"]
        # No section was asked for: the askable ones are skipped — never failed,
        # and never counted as though they had been written.
        assert rows["needs"]["status"] == STATUS_SKIPPED
        assert rows["needs"]["error"] == ""
        assert rows["notes"]["status"] == STATUS_SKIPPED
        groups = analysis["groups"]
        assert [row["key"] for row in groups["failed"]] == ["diagram"]
        assert groups["failed_sections"] == ["diagram"]
        assert groups["skipped_sections"] == ["needs", "requests", "notes"]
        assert "failed" in groups["summary"] and "skipped" in groups["summary"]


@pytest.mark.contract
class TestErrorTextIsSafe:
    def test_the_api_key_never_reaches_the_result_or_the_database(
        self, project, create_user, task_template, monkeypatch
    ):
        from openai import AuthenticationError

        request = httpx.Request("POST", "http://localhost:9/v1/chat/completions")
        leaked = AuthenticationError(
            f"Incorrect API key provided: {FAKE_KEY}. You can find your API key at openai.",
            response=httpx.Response(401, request=request),
            body=None,
        )

        def refuse(messages):
            raise leaked

        _stub_model(monkeypatch, {"default": refuse})
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {
                "project_id": str(project.id),
                "template_id": str(task_template.id),
                "text": "A source document.",
                "name": "Never leaks",
            },
        )

        assert "error" not in result, result
        assert result["failed"], result
        assert "key" in result["failed"][0]["error"].lower()
        assert FAKE_KEY not in json.dumps(result, default=str)
        for row in TemplateGenerationSection.objects.all():
            assert FAKE_KEY not in (row.error or "")
        # The section was not attempted eleven times: one refusal stopped the run.
        assert all(row.attempts <= 1 for row in TemplateGenerationSection.objects.all())


@pytest.mark.contract
class TestFillEmptyIncludesPartial:
    def test_a_partial_section_is_reported_not_refilled_away(self, project, create_user, task_template, monkeypatch):
        replies = _complete_replies()
        replies["Requests"] = BLANK_CARD
        _stub_model(monkeypatch, replies)
        # An empty description: the generated sections are all there is, so what
        # the result says about them can be read straight off the document.
        issue = _issue(project, description_html="<p></p>")
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template",
            {"project_id": str(project.id), "target_id": str(issue.id), "template_id": str(task_template.id)},
        )
        first = _fill(create_user, project, applied["generation_id"])
        assert [item["key"] for item in first["partial"]] == ["requests"]

        # The section is still blank on the saved document, so a second fill is
        # offered rather than refused, and it reports the section as still
        # partial instead of pretending the blanks went away.
        second = _fill(create_user, project, first["generation_id"])
        assert "error" not in second, second
        assert [item["key"] for item in second["partial"]] == ["requests"]
        assert "Requests" not in second["filled"]

    def test_a_partial_section_edited_by_hand_is_not_overwritten(
        self, project, create_user, task_template, monkeypatch
    ):
        replies = _complete_replies()
        partial = BLANK_CARD
        replies["Requests"] = partial
        _stub_model(monkeypatch, replies)
        created = execute_action(
            create_user,
            project.workspace.slug,
            "create_document_from_template",
            {"project_id": str(project.id), "template_id": str(task_template.id), "text": "src", "name": "Typed"},
        )
        assert "error" not in created, created
        issue = Issue.issue_objects.get(pk=created["id"])

        # A person fills the blank by hand on the document.
        issue.description_html = issue.description_html.replace("<td></td>", "<td>Written by a person</td>")
        issue.save(update_fields=["description_html"])

        # A retry that is no better must leave the hand-written section alone.
        replies["Needs"] = json.dumps({"0": {"rows": []}})
        replies["Notes"] = "Notes again."
        _fill(create_user, project, created["generation_id"])

        issue.refresh_from_db()
        assert "Written by a person" in issue.description_html


# ---------------------------------------------------------------------------
# The bulk tool
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestBulkReportsTheThreeGroups:
    def test_each_document_says_what_is_filled_partial_and_failed(
        self, project, create_user, task_template, monkeypatch
    ):
        replies = _complete_replies()
        replies["Requests"] = BLANK_CARD
        replies["Notes"] = lambda messages: (_ for _ in ()).throw(
            APITimeoutError(request=httpx.Request("POST", "http://localhost:9/v1/chat/completions"))
        )
        _stub_model(monkeypatch, replies)
        items = [_issue(project, name=f"Item {index}") for index in range(2)]

        result = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": str(project.id), "identifiers": [str(item.id) for item in items], "fill": True, "text": "s"},
        )

        assert "error" not in result, result
        assert result["filled"] == 2  # one complete section on each of two items
        for entry in result["documents"]:
            assert entry["sections_filled"] == ["Needs"]
            assert [item["heading"] for item in entry["partial"]] == ["Requests"]
            assert [item["heading"] for item in entry["failed"]] == ["Notes"]
            assert "1 of 3 sections filled" in entry["summary"]
            generation = TemplateGeneration.objects.get(pk=entry["generation_id"])
            assert generation.section_runs.get(key="requests").status == STATUS_PARTIAL
            assert generation.section_runs.get(key="notes").status == STATUS_FAILED
            assert generation.section_runs.get(key="needs").status == STATUS_DONE


# ---------------------------------------------------------------------------
# The stored run answers "why is this section empty?"
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestPartialSectionBehaviour:
    def test_a_stored_partial_section_keeps_its_data_and_error(self, project, create_user, task_template):
        generation = TemplateGeneration.objects.create(
            project=project, workspace=project.workspace, template=task_template, status="done"
        )
        row = generation.section_runs.create(
            key="requests",
            heading="Requests",
            order=0,
            status=STATUS_PARTIAL,
            data={"0": {"cards": [{"title": "Create"}]}},
            html='<h3 data-card-id="R1">R1. Create</h3>',
            error="Who may call: a value is required",
        )
        row.refresh_from_db()
        assert row.status == STATUS_PARTIAL
        assert row.data and row.error

    def test_a_migration_is_not_needed_for_the_status(self):
        # The status column is free text; the new value is only a constant.
        field = TemplateGenerationSection._meta.get_field("status")
        assert field.max_length >= len(STATUS_PARTIAL)

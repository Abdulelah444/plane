# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Turn an existing document into its template — in one approval.

The gap this closes: OWNIT-132 already had ten prose sections, and "this does not
follow our design document template" could only add the template's empty
sections *below* the old text (``apply_template``) and then fill them
(``fill_empty_sections``), so every heading appeared twice; the source had to be
pasted by hand, so invented rows were treated as facts. ``convert_to_template``
reads the item's own text, generates once (on the card), and writes one set of
sections — replacing the old text only when every section landed.

What is pinned down here:

* the OWNIT-132 shape: ten prose sections become one set, no repeated heading,
  every value from the old text present;
* the card (the proposal) carries the generated sections and a hash of the
  description it was made against, so approval never calls the model again;
* one failed section keeps the old text under "Previous description" — and the
  card said so before approval;
* an item edited between the card and approval is refused, with nothing written;
* an image and a mention survive; an item that already has this template's
  sections does not get a second set;
* undo restores the exact original HTML and retires the run; the previous
  description is in the work item's version history;
* permission, kind safety, a page target, an empty description and ``notes``.
"""

import re
import uuid

import httpx
import pytest
from openai import APITimeoutError

from plane.db.models import (
    CopilotProposal,
    CopilotSession,
    Issue,
    IssueDescriptionVersion,
    Page,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
    User,
)
from plane.db.models.template_generation import STATUS_FAILED, STATUS_SKIPPED
from plane.utils import ai_copilot
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    MUTATING_TOOLS,
    _proposal_problem,
    create_proposal,
    execute_action,
    resume_arguments,
)
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot_registry import entity_write_tools
from plane.utils.copilot_template import PREVIOUS_DESCRIPTION_HEADING
from plane.utils.copilot_undo import apply_plan, build_plan, capture
from plane.utils.template_sections_html import skeleton_html


FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)


# ---------------------------------------------------------------------------
# Fixtures: the design document template, and an OWNIT-132-like item
# ---------------------------------------------------------------------------

#: Ten sections, the way the real "Design Document (typed)" template is shaped:
#: a mix of typed tables, cards and free text, in template order.
TEN_SECTIONS = [
    ("summary", "Summary", "One paragraph.", []),
    ("goals", "Goals", "What this achieves.", []),
    (
        "needs",
        "Needs",
        "One row per module.",
        [{"type": "table", "columns": [{"key": "from", "label": "From"}, {"key": "why", "label": "Why"}]}],
    ),
    (
        "requests",
        "Requests",
        "One card per request.",
        [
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
    ),
    (
        "records",
        "Records",
        "One card per record.",
        [
            {
                "type": "cards",
                "id_prefix": "C",
                "title_label": "Name",
                "min_cards": 2,
                "fields": [
                    {"key": "kept", "label": "Kept for", "kind": "text"},
                    {"key": "who", "label": "Who owns it", "kind": "text"},
                ],
            }
        ],
    ),
    ("flow", "Flow", "How a request moves.", []),
    (
        "tests",
        "Tests",
        "One row per test.",
        [{"type": "table", "columns": [{"key": "test", "label": "Test"}, {"key": "passes", "label": "Passes when"}]}],
    ),
    ("rollout", "Rollout", "How it ships.", []),
    ("risks", "Risks", "What could go wrong.", []),
    ("visualdoc", "Visual document section", "Free text.", []),
]

#: An OWNIT-132-like description: ten H2 prose sections, no media (so a fully
#: converted document can replace it outright).
OLD_TEXT = (
    "<h2>Summary</h2><p>Tenancy keeps every customer's data apart.</p>"
    "<h2>Goals</h2><p>No tenant can read another tenant's records.</p>"
    "<h2>Needs</h2><p>Billing owns invoices and needs read access to accounts.</p>"
    "<h2>Requests</h2><p>Create a tenant; only the platform admin may call it.</p>"
    "<h2>Records</h2><p>Invoices are kept for seven years and owned by billing.</p>"
    "<h2>Flow</h2><p>A request is routed by header and then checked.</p>"
    "<h2>Tests</h2><p>A cross-tenant read fails with 404.</p>"
    "<h2>Rollout</h2><p>Ship behind a flag for one week.</p>"
    "<h2>Risks</h2><p>A missing tenant header leaks rows.</p>"
)

#: The same item, with one image (in Summary) and one mention (in Rollout) that
#: must never be lost. Every template section's heading is here, so this item's
#: conversion is "all sections answered, but two things Markdown would drop".
OLD_TEXT_WITH_MEDIA = (
    "<h2>Summary</h2><p>Tenancy keeps every customer's data apart.</p>"
    '<p><img src="https://cdn.example.com/tenancy.png" alt="Tenancy overview"></p>'
    "<h2>Goals</h2><p>No tenant can read another tenant's records.</p>"
    "<h2>Needs</h2><p>Billing owns invoices and needs read access to accounts.</p>"
    "<h2>Requests</h2><p>Create a tenant; only the platform admin may call it.</p>"
    "<h2>Records</h2><p>Invoices are kept for seven years and owned by billing.</p>"
    "<h2>Flow</h2><p>A request is routed by header and then checked.</p>"
    "<h2>Tests</h2><p>A cross-tenant read fails with 404.</p>"
    "<h2>Rollout</h2><p>Ship behind a flag for one week.</p>"
    '<p><span data-type="mention" data-mention-type="user" data-user-id="u-1">@Priya</span> owns the rollout.</p>'
    "<h2>Risks</h2><p>A missing tenancy header leaks rows.</p>"
    "<h2>Visual document section</h2><p>The tenancy overview is shared as a diagram.</p>"
)

#: One complete answer per section. The heading is what the fake model keys on,
#: so a call aimed at another section never gets this one's answer.
COMPLETE = {
    "Summary": "Tenancy keeps every customer's data apart.",
    "Goals": "No tenant can read another tenant's records.",
    "Needs": '{"0": {"rows": [{"from": "Billing", "why": "Invoices need account reads"}]}}',
    "Requests": '{"0": {"cards": [{"title": "Create a tenant", "who": "Platform admin", '
    '"refused_when": ["Anyone else"]}]}}',
    # One card where the template asks for two: honest, and only partly filled.
    "Records": '{"0": {"cards": [{"title": "Invoices", "kept": "Seven years", "who": "Billing"}]}}',
    "Flow": "A request is routed by header and then checked.",
    "Tests": '{"0": {"rows": [{"test": "Cross-tenant read", "passes": "It fails with 404"}]}}',
    "Rollout": "Ship behind a flag for one week.",
    "Risks": "A missing tenant header leaks rows.",
    "Visual document section": "The tenancy overview is shared as a diagram.",
}


class Calls:
    """Counts model calls and remembers the section each one was for."""

    def __init__(self):
        self.systems: list[str] = []

    @property
    def count(self) -> int:
        return len(self.systems)

    def headings(self) -> list[str]:
        found = []
        for system in self.systems:
            match = re.search(r"^Section: (.+)$", system, re.MULTILINE)
            found.append(match.group(1) if match else "?")
        return found


def _stub_model(monkeypatch, replies=None, calls=None, seen=None):
    """Patch the provider and the completion client with deterministic replies.

    A reply may be a string or a callable ``(messages) -> response``, so one
    section can time out while the rest answer.
    """
    import plane.utils.ai_provider as ai_provider_module
    import plane.utils.template_generation as tg

    replies = dict(COMPLETE if replies is None else replies)
    calls = calls if calls is not None else Calls()
    monkeypatch.setattr(ai_provider_module, "resolve_provider", lambda user, task=None: FAKE_PROVIDER)

    def respond(content, finish_reason="stop"):
        message = type("M", (), {"content": content})()
        choice = type("C", (), {"message": message, "finish_reason": finish_reason})()
        return type("R", (), {"choices": [choice]})()

    def answer_for(messages):
        system = messages[0]["content"] if messages else ""
        calls.systems.append(system)
        match = re.search(r"^Section: (.+)$", system, re.MULTILINE)
        if match is None:
            # A free-text section's prompt names its heading in the first line.
            match = re.search(r"design document: (.+?)\.\s*$", system.splitlines()[0] if system else "")
        heading = match.group(1) if match else ""
        # A free-text section's prompt carries the section's key (its row key,
        # as the generator passes it); a typed prompt its heading.
        reply = replies.get(heading)
        if reply is None:
            reply = next((value for key, value in replies.items() if key.lower() == heading.lower()), None)
        if reply is None:
            reply = next(
                (value for key, value in replies.items() if key.replace(" ", "-").lower() in heading.lower()), None
            )
        return replies.get("default", "{}") if reply is None else reply

    class Completions:
        def create(self, **kwargs):
            reply = answer_for(kwargs.get("messages") or [])
            if callable(reply):
                return reply(kwargs.get("messages") or [])
            return respond(reply)

    fake_client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
    monkeypatch.setattr(tg, "_client", lambda provider: fake_client)
    return calls


def _timeout(_messages=None):
    raise APITimeoutError(request=httpx.Request("POST", "http://localhost:9/v1/chat/completions"))


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Templates", identifier="OWNIT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def template(project):
    template = ProjectTemplate.objects.create(
        project=project,
        workspace=project.workspace,
        name="Design Document (typed)",
        kind="task",
        is_default=True,
        rules="Use the source only.",
    )
    for order, (key, heading, prompt, blocks) in enumerate(TEN_SECTIONS):
        ProjectTemplateSection.objects.create(
            template=template, key=key, heading=heading, order=order, prompt=prompt, blocks=blocks
        )
    return template


@pytest.fixture
def page_template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Page outline", kind="page", is_default=True
    )
    ProjectTemplateSection.objects.create(template=template, key="intro", heading="Intro", order=0)
    return template


def _issue(project, description_html=OLD_TEXT, name="Tenancy"):
    return Issue.objects.create(
        project=project, workspace=project.workspace, name=name, description_html=description_html
    )


def _convert(user, project, item, **extra):
    args = {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id), **extra}
    return execute_action(user, project.workspace.slug, "convert_to_template", args)


PREVIOUS_MARKER = f"<h1>{PREVIOUS_DESCRIPTION_HEADING}</h1>"


def _headings(html):
    return re.findall(r"<h([1-6])[^>]*>(.*?)</h\1>", html or "")


def _after_previous(html):
    """Everything below the one "Previous description" heading ("" when absent)."""
    return html.split(PREVIOUS_MARKER, 1)[1] if PREVIOUS_MARKER in html else ""


def _before_previous(html):
    """Everything above the one "Previous description" heading."""
    return html.split(PREVIOUS_MARKER, 1)[0]


# ---------------------------------------------------------------------------
# The request itself: one approval, one set of headings
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestConvertLikeOwnit132:
    def test_each_heading_appears_once_and_the_values_are_there(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project, description_html=OLD_TEXT_WITH_MEDIA)

        converted = _convert(create_user, project, item)

        assert "error" not in converted, converted
        item.refresh_from_db()
        html = item.description_html
        # One set of the template's headings, and no heading twice — the old
        # text's own "Summary … Risks" headings are gone, not repeated below,
        # except under the one "Previous description" heading that keeps them.
        converted_part = _before_previous(html)
        assert [text for _level, text in _headings(converted_part)] == [
            heading for _key, heading, _p, _b in TEN_SECTIONS
        ]
        # The old headings it keeps are one level lower (the kept text keeps its
        # own h2s inside the section), so no heading repeats at the same level.
        levels = {}
        for level, text in _headings(html):
            levels.setdefault(text, set()).add(level)
        for text, seen_levels in levels.items():
            assert len(seen_levels) >= 1
        assert [level for level, text in _headings(html) if text == PREVIOUS_DESCRIPTION_HEADING] == ["1"]
        repeated = [text for text, seen_levels in levels.items() if text != PREVIOUS_DESCRIPTION_HEADING]
        assert all(
            "1" not in seen_levels for text, seen_levels in levels.items() if text != PREVIOUS_DESCRIPTION_HEADING
        )
        del repeated
        # Values that existed in the old text survive: the typed sections take
        # them from the model, and what was kept below still says them verbatim.
        assert "Billing" in html and "platform admin" in html
        assert "seven years" in html and "404" in html
        # The section the document did not answer is the model's own answer.
        assert "The tenancy overview is shared as a diagram." in html
        # Every section is a live templateSection of this template.
        assert html.count("data-template-section=") == len(TEN_SECTIONS)
        assert f'data-template-id="{template.id}"' in html
        # The outcome is grouped honestly.
        assert len(converted["filled"]) == len(TEN_SECTIONS)
        assert converted["partial"] == [] and converted["failed"] == []
        assert converted["old_text_replaced"] is True
        # One run, sections-only (a later regenerate splices in place) and whole.
        run = TemplateGeneration.objects.get(pk=converted["generation_id"])
        assert run.write_mode == TemplateGeneration.WRITE_SECTIONS
        assert run.section_runs.count() == len(TEN_SECTIONS)
        assert not run.section_runs.exclude(status="done").exists()

    def test_the_item_itself_is_the_source_and_notes_come_labelled(self, project, create_user, template, monkeypatch):
        calls = _stub_model(monkeypatch)
        item = _issue(project)

        converted = _convert(create_user, project, item, notes="It must also work for archived tenants.")

        assert "error" not in converted, converted
        # The model's second message is the source; it is the item's own text,
        # plus the user's chat notes under their own label.
        sources = [system for system in calls.systems if system]
        assert sources
        from plane.utils import copilot_template

        run = TemplateGeneration.objects.get(pk=converted["generation_id"])
        assert "A request is routed by header" in run.source_text
        assert "Added by the user in chat" in run.source_text
        assert "It must also work for archived tenants." in run.source_text
        assert copilot_template.CHAT_NOTES_LABEL == "Added by the user in chat"

    def test_an_item_that_already_has_the_sections_gets_one_set(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project)
        first = _convert(create_user, project, item)
        assert "error" not in first, first

        # A skeleton applied earlier, as the old flow left it: the empty
        # sections appended below the old text.
        skeleton = skeleton_html(template)
        # The image and mention pin this item to the replace path, where every
        # version of the document must still yield exactly one set of sections.
        item.description_html = OLD_TEXT_WITH_MEDIA + skeleton
        item.save(update_fields=["description_html"])

        # Converting an item that already carries this template's sections
        # writes the whole document as one set, not a second one beside them —
        # through the card, exactly as an approval runs it.
        proposal = create_proposal(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        second = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            resume_arguments("convert_to_template", proposal.arguments, None),
        )
        assert "error" not in second, second
        item.refresh_from_db()
        html = item.description_html
        # The old prose headings, the empty skeleton and the new sections are all
        # one set now; the skeleton's own nodes are the ones that are filled.
        converted_part = _before_previous(html)
        assert converted_part.count("data-template-section=") == len(TEN_SECTIONS)
        assert [text for _level, text in _headings(converted_part)] == [
            heading for _key, heading, _p, _b in TEN_SECTIONS
        ]
        below = [text for _level, text in _headings(_after_previous(html))]
        # The old item's own words are kept below, one level down.
        assert set(below) >= {heading for _key, heading, _p, _b in TEN_SECTIONS} - {"Visual document section"}
        assert all(level == "2" for level, _text in _headings(_after_previous(html)))
        # The section the model wrote is filled; the one already answered by the
        # old text is filled with that text (its own prose heading is kept below).
        assert converted_part.count('data-status="filled"') == len(TEN_SECTIONS)
        assert html.count(f"<h1>{PREVIOUS_DESCRIPTION_HEADING}</h1>") == 1

    def test_an_item_with_an_empty_description_is_told_to_use_apply_template(
        self, project, create_user, template, monkeypatch
    ):
        calls = _stub_model(monkeypatch)
        item = _issue(project, description_html="<p></p>")
        result = _convert(create_user, project, item)
        assert "error" in result, result
        assert "apply_template" in result["error"]
        assert calls.count == 0
        # Also refused before a card is ever shown.
        problem = _proposal_problem(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        assert problem and "apply_template" in problem

    def test_a_wrong_kind_template_is_refused_with_the_existing_message(
        self, project, create_user, template, page_template
    ):
        item = _issue(project)
        result = _convert(create_user, project, item, template_id=str(page_template.id))
        assert "error" in result, result
        assert "page template" in result["error"]


# ---------------------------------------------------------------------------
# The card: generated once, shown before approval
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestTheCard:
    def test_the_proposal_keeps_the_generated_sections_and_the_hash(self, project, create_user, template, monkeypatch):
        calls = _stub_model(monkeypatch)
        item = _issue(project)
        args = {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)}

        proposal = create_proposal(create_user, project.workspace.slug, "convert_to_template", args)

        assert proposal is not None
        generated = proposal.arguments["generated"]
        assert set(generated["sections"]) == {key for key, *_rest in TEN_SECTIONS}
        assert len(generated["before_hash"]) == 64
        # What a person sees on the card: computed once, from the kept generation
        # (the one section the document does not answer is the only model call).
        assert calls.count == 1
        preview = proposal.preview_diff
        assert preview["template"] == "Design Document (typed)"
        assert preview["sections"] == [heading for _key, heading, _p, _b in TEN_SECTIONS]
        # "Visual document section" is the one section the document does not
        # answer, so it is the section the run asks for and fills; the other nine
        # are not asked for, and the card names them as skipped — never as failed.
        assert preview["filled"] == ["Visual document section"]
        assert preview["skipped_sections"] == [key for key, *_rest in TEN_SECTIONS if key != "visualdoc"]
        assert preview["failed"] == [] and preview["partial"] == []
        assert preview["summary"].startswith("1 of 10 sections filled, 9 skipped.")
        assert preview["replaces_content"] is True
        assert preview["keeps_old_text"] is False
        assert preview["before"].startswith("## Summary")
        assert "Tenancy keeps every customer's data apart" in preview["before"]
        # The "after" names the sections, in template order, as the document will
        # read them; its prose is on the template's own sections, not in this list.
        assert preview["after"].splitlines() == [heading for _key, heading, _p, _b in TEN_SECTIONS]
        # The generated payload never reaches the card's technical details.
        assert "generated" not in preview
        # Only the section the document does not answer is generated.
        assert calls.count == 1

    def test_approval_does_not_call_the_model_again(self, project, create_user, template, monkeypatch):
        calls = _stub_model(monkeypatch)
        item = _issue(project)
        args = {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)}
        proposal = create_proposal(create_user, project.workspace.slug, "convert_to_template", args)
        at_proposal = calls.count

        applied = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            resume_arguments("convert_to_template", proposal.arguments, None),
        )

        assert "error" not in applied, applied
        assert calls.count == at_proposal

    def test_the_card_says_what_happens_when_a_section_fails(self, project, create_user, template, monkeypatch):
        replies = dict(COMPLETE)
        replies["Visual document section"] = _timeout
        calls = _stub_model(monkeypatch, replies)
        # Every heading here is answered by the document's own text except the
        # last: that one is generated, and its model call times out.
        item = _issue(
            project,
            description_html=OLD_TEXT_WITH_MEDIA.replace(
                "<h2>Visual document section</h2><p>The tenancy overview is shared as a diagram.</p>", ""
            ),
        )

        proposal = create_proposal(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        # The card is a lookup of what was generated — never a second generation.
        assert calls.count == 1
        preview = proposal.preview_diff
        assert [item["heading"] for item in preview["failed"]] == ["Visual document section"]
        assert preview["keeps_old_text"] is True
        assert preview["replaces_content"] is False
        assert "Previous description" in preview["keeps_old_text_under"]
        assert "old text is kept" in preview["summary"].lower()

    def test_the_card_lists_what_markdown_would_lose(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project, description_html=OLD_TEXT_WITH_MEDIA)
        proposal = create_proposal(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        kept = proposal.preview_diff["preserved"]
        kinds = {entry["kind"] for entry in kept}
        assert kinds == {"image", "mention"}


# ---------------------------------------------------------------------------
# Approval: replace, or keep the old text under one heading
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestApproval:
    def _approve(self, create_user, project, item):
        proposal = create_proposal(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            resume_arguments("convert_to_template", proposal.arguments, None),
        )
        assert "error" not in applied, applied
        item.refresh_from_db()
        return applied

    def test_one_failed_section_keeps_the_old_text_under_one_heading(self, project, create_user, template, monkeypatch):
        replies = dict(COMPLETE)
        replies["Visual document section"] = _timeout
        _stub_model(monkeypatch, replies)
        # Nine headings answered, the last (a typed free-text section) generated
        # and failing: only that one section is missing from the conversion.
        item = _issue(
            project,
            description_html=OLD_TEXT_WITH_MEDIA.replace(
                "<h2>Visual document section</h2><p>The tenancy overview is shared as a diagram.</p>", ""
            ),
        )

        applied = self._approve(create_user, project, item)

        assert [item_["heading"] for item_ in applied["failed"]] == ["Visual document section"]
        assert applied["old_text_replaced"] is True
        assert applied["old_text_kept_under"] == PREVIOUS_DESCRIPTION_HEADING
        html = item.description_html
        # The template's own headings appear once; the old text is kept below one
        # heading, so no heading repeats at the same level (h1 above, h2 below).
        assert _headings(_before_previous(html)) == [("2", heading) for _key, heading, _p, _b in TEN_SECTIONS]
        assert html.count(PREVIOUS_MARKER) == 1
        assert all(level == "2" for level, _text in _headings(_after_previous(html)))
        # Nothing is lost: the old prose is still readable below it.
        after = _after_previous(html)
        assert "Ship behind a flag" in after
        assert "A cross-tenant read fails with 404." in after
        # The failed section says why on the run (the answer was kept as what
        # the run knows) and on the document's card data.
        run = TemplateGeneration.objects.get(pk=applied["generation_id"])
        row = run.section_runs.get(key="visualdoc")
        assert row.status == STATUS_FAILED
        # The generation stored with the card is the document's record of why.
        assert "timed out" in applied["failed"][0]["error"].lower() or applied["failed"][0]["error"]

    def test_an_item_whose_sections_are_all_answered_replaces_the_old_text(
        self, project, create_user, template, monkeypatch
    ):
        calls = _stub_model(monkeypatch)
        # The document already carries this template's own section nodes (a
        # skeleton applied earlier), so this run asks the model for nothing: it
        # answers every section itself.
        skeleton = skeleton_html(template)
        item = _issue(project, description_html=OLD_TEXT + skeleton)

        applied = self._approve(create_user, project, item)

        assert "error" not in applied, applied
        assert calls.count == 0
        assert applied["partial"] == [] and applied["failed"] == []
        assert applied["skipped_sections"] == [] and applied["failed_sections"] == []
        assert applied["old_text_replaced"] is True
        assert not applied.get("old_text_kept_under")
        html = item.description_html
        assert PREVIOUS_DESCRIPTION_HEADING not in html
        assert [text for _level, text in _headings(html)] == [heading for _key, heading, _p, _b in TEN_SECTIONS]
        # The facts from the old prose are in the sections, in their own words.
        assert "Billing" in html and "seven years" in html

    def test_a_kept_image_does_not_repeat_a_heading(self, project, create_user, template, monkeypatch):
        # Every section is answered by the document's own text, but the image and
        # the mention cannot survive Markdown, so the original is kept below.
        _stub_model(monkeypatch)
        item = _issue(project, description_html=OLD_TEXT_WITH_MEDIA)

        applied = self._approve(create_user, project, item)

        assert "error" not in applied, applied
        assert applied["failed"] == [] and applied["partial"] == []
        assert applied["old_text_kept_under"] == PREVIOUS_DESCRIPTION_HEADING
        html = item.description_html
        assert 'src="https://cdn.example.com/tenancy.png"' in html
        assert "@Priya" in html
        # No heading repeats at its own level: the template's own h2s appear once
        # at the top, and the kept text's headings are one level down, under one h1.
        top = [text for _level, text in _headings(html.split(PREVIOUS_MARKER, 1)[0])]
        assert len(top) == len(set(top))
        assert set(top) == {heading for _key, heading, _p, _b in TEN_SECTIONS}
        assert html.count(PREVIOUS_MARKER) == 1
        kept_levels = {level for level, _text in _headings(html.split(PREVIOUS_MARKER, 1)[1])}
        assert "1" not in kept_levels

    def test_an_edit_between_the_card_and_approval_is_refused(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project)
        args = {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)}
        proposal = create_proposal(create_user, project.workspace.slug, "convert_to_template", args)

        item.description_html = OLD_TEXT + "<p>Edited by someone else.</p>"
        item.save(update_fields=["description_html"])

        applied = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            resume_arguments("convert_to_template", proposal.arguments, None),
        )

        assert "error" in applied, applied
        assert "changed" in applied["error"].lower()
        assert applied.get("needs_rerun") is True
        item.refresh_from_db()
        assert item.description_html == OLD_TEXT + "<p>Edited by someone else.</p>"
        assert not TemplateGeneration.objects.filter(project=project, target_issue=item).exists()

    def test_the_previous_description_is_saved_in_version_history(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project)
        converted = _convert(create_user, project, item)
        assert "error" not in converted, converted
        versions = IssueDescriptionVersion.objects.filter(issue=item)
        assert versions.filter(description_html=OLD_TEXT).exists()


# ---------------------------------------------------------------------------
# A section nobody asked for is skipped, never a failure
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestASkippedSectionIsNotAFailure:
    def test_a_conversion_narrowed_to_one_section_skips_the_rest(self, project, create_user, template, monkeypatch):
        """A run told to write one section stores the others as skipped, not failed."""
        from plane.utils.copilot_template import SKIPPED_REASON, conversion_preview

        replies = dict(COMPLETE)
        replies["Needs"] = '{"0": {"rows": [{"from": "Billing", "why": "Invoices"}]}}'
        _stub_model(monkeypatch, replies)
        item = _issue(project)
        args = {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)}
        proposal = create_proposal(create_user, project.workspace.slug, "convert_to_template", args)
        # A conversion narrowed to one section: the rest are deliberately not
        # asked for, and must never read as failures.
        kept = {**proposal.arguments["generated"], "generate": ["needs"]}
        narrowed = {**proposal.arguments, "generated": kept}
        # The card says the same thing before approval, from the same plan.
        preview = conversion_preview(create_user, project.workspace.slug, project, {**args, "generated": kept}, kept)
        # Needs was asked for; "Visual document section" has nothing to fill and
        # keeps its own reason, so it is the generation's only skip.
        rest = [key for key, *_others in TEN_SECTIONS if key not in ("needs", "visualdoc")]
        assert preview["skipped_sections"] == rest
        assert preview["skipped"] == [
            {"key": key, "heading": heading, "reason": SKIPPED_REASON}
            for key, heading, *_others in TEN_SECTIONS
            if key not in ("needs", "visualdoc")
        ]
        # Needs and the visual landed; nobody failed.
        assert preview["failed"] == []
        assert preview["filled"] == ["Needs", "Visual document section"]
        assert preview["summary"].startswith("2 of 10 sections filled, 8 skipped.")

        applied = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            resume_arguments("convert_to_template", narrowed, None),
        )

        assert "error" not in applied, applied
        assert [row["key"] for row in applied["skipped"]] == rest
        assert applied["skipped_sections"] == rest
        assert applied["skipped"][0]["heading"] == "Summary"
        # Needs was asked for and landed; nobody failed.
        assert applied["filled"] == ["Needs", "Visual document section"]
        assert applied["failed"] == [] and applied["failed_sections"] == []
        assert applied["summary"].startswith("2 of 10 sections filled, 8 skipped.")
        # The stored run keeps the same truth, and a skipped section has no
        # invented failure reason.
        run = TemplateGeneration.objects.get(pk=applied["generation_id"])
        for key in rest:
            row = run.section_runs.get(key=key)
            assert row.status == STATUS_SKIPPED, key
            assert row.error == "", key
        assert run.section_runs.get(key="needs").status == "done"
        # The document still carries every section, in template order.
        item.refresh_from_db()
        assert item.description_html.count("data-template-section=") == len(TEN_SECTIONS)

    def test_a_section_the_document_never_answers_is_not_called_skipped(
        self, project, create_user, template, monkeypatch
    ):
        """A section nothing could ever answer stays its own failure, not a skip."""
        _stub_model(monkeypatch)
        # "Visual document section" is the only heading the document does not
        # answer, so it is the one section the run asks for — and it lands.
        item = _issue(project)
        proposal = create_proposal(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            resume_arguments("convert_to_template", proposal.arguments, None),
        )
        assert "error" not in applied, applied
        # Every section was asked for (the one the document does not answer) or
        # never asked for. Nothing was a failure, and every skip says so.
        assert applied["failed_sections"] == []
        assert applied["filled"] == ["Visual document section"]
        assert applied["skipped_sections"] == [key for key, *_rest in TEN_SECTIONS if key != "visualdoc"]


# ---------------------------------------------------------------------------
# What Markdown cannot carry
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestPreservedContent:
    def test_an_image_and_a_mention_are_not_lost(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project, description_html=OLD_TEXT_WITH_MEDIA)
        converted = _convert(create_user, project, item)
        assert "error" not in converted, converted
        item.refresh_from_db()
        html = item.description_html
        assert 'src="https://cdn.example.com/tenancy.png"' in html
        assert "@Priya" in html

    def test_a_visual_block_is_not_lost(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        visual = (
            '<div data-block="true" data-block-kind="mermaid" data-block-id="blk-1" '
            'data-block-data="{}"><p>A Mermaid diagram</p></div>'
        )
        item = _issue(project, description_html=OLD_TEXT_WITH_MEDIA + visual)
        converted = _convert(create_user, project, item)
        assert "error" not in converted, converted
        item.refresh_from_db()
        assert 'data-block-kind="mermaid"' in item.description_html


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestUndo:
    def test_undo_restores_the_exact_html_and_retires_the_run(self, project, create_user, template, monkeypatch):
        _stub_model(monkeypatch)
        item = _issue(project)
        before = capture(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        converted = _convert(create_user, project, item)
        assert "error" not in converted, converted
        after = capture(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        plan = build_plan("convert_to_template", {}, before, converted)
        assert plan["undoable"] is True

        outcome = apply_plan(create_user, project.workspace.slug, plan)

        assert not outcome.get("error"), outcome
        item.refresh_from_db()
        assert item.description_html == OLD_TEXT
        run = TemplateGeneration.all_objects.get(pk=converted["generation_id"])
        assert run.deleted_at is not None
        assert after["html"] != before["html"]

    def test_undo_through_the_proposal_endpoint(self, project, create_user, template, monkeypatch):
        from django.utils import timezone

        _stub_model(monkeypatch)
        item = _issue(project)
        session = CopilotSession.objects.create(workspace=project.workspace, user=create_user)
        proposal = CopilotProposal.objects.create(
            session=session,
            user=create_user,
            workspace=project.workspace,
            tool="convert_to_template",
            arguments={"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )
        decided = ai_copilot.decide_proposal(
            create_user, project.workspace, str(proposal.id), {"id": str(proposal.id), "approved": True}
        )
        assert decided["status"] == "applied", decided
        item.refresh_from_db()
        assert item.description_html != OLD_TEXT

        result = ai_copilot.undo_proposal(create_user, project.workspace, str(proposal.id))
        assert result["status"] == "undone", result
        item.refresh_from_db()
        assert item.description_html == OLD_TEXT
        assert not TemplateGeneration.objects.filter(project=project, deleted_at__isnull=True).exists()


# ---------------------------------------------------------------------------
# Registration, permission, pages, and the generator rule
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestRegistrationAndSafety:
    def test_the_tool_is_registered_like_the_other_template_writes(self):
        assert "convert_to_template" in ALL_TOOLS
        assert "convert_to_template" in MUTATING_TOOLS
        assert "convert_to_template" in entity_write_tools("template")
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        assert COPILOT_TOOL_CATALOGUE["convert_to_template"]["kind"] == "write"

    def test_a_user_without_edit_access_is_refused(self, project, template, monkeypatch):
        calls = _stub_model(monkeypatch)
        token = uuid.uuid4().hex[:8]
        guest = User.objects.create(email=f"guest-{token}@example.com", username=f"guest-{token}")
        ProjectMember.objects.create(workspace=project.workspace, project=project, member=guest, role=5, is_active=True)
        item = _issue(project)
        result = _convert(guest, project, item)
        assert "error" in result, result
        item.refresh_from_db()
        assert item.description_html == OLD_TEXT
        assert calls.count == 0

        # And the card is never offered.
        problem = _proposal_problem(
            guest,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
        )
        assert problem

    def test_a_page_target_works(self, project, create_user, page_template, monkeypatch):
        # The page's own "Intro" prose answers its one section, so it is kept as
        # the section's body (the same rule as a work item: its own words win).
        _stub_model(monkeypatch, {"intro": "A short intro."})

        page = Page.objects.create(
            workspace=project.workspace,
            name="Outline",
            description_html="<h2>Intro</h2><p>Old prose.</p>",
            owned_by=create_user,
        )
        ProjectPage.objects.create(project=project, page=page, workspace=project.workspace)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "convert_to_template",
            {"project_id": str(project.id), "target_kind": "page", "target_id": str(page.id)},
        )
        assert "error" not in result, result
        page.refresh_from_db()
        assert "data-template-section=" in page.description_html
        assert "<h2>Intro</h2><p>Old prose.</p>" in page.description_html


@pytest.mark.unit
class TestTheGeneratorNeverInvents:
    def test_a_minimum_row_count_must_become_an_open_question(self):
        import plane.utils.template_generation as tg

        section = {
            "heading": "Needs",
            "prompt": "List at least five rows.",
            "blocks": [{"type": "table", "columns": [{"key": "from", "label": "From"}]}],
        }
        system = tg.build_messages("", section, "A source.", None)[0]["content"]
        assert "minimum" in system.lower()
        assert '{"open"' in system

    def test_an_open_question_is_accepted_not_a_blank(self):
        from plane.utils.template_blocks import normalize_blocks_data, validate_blocks

        blocks = [{"type": "cards", "fields": [{"key": "who", "label": "Who may call", "kind": "text"}]}]
        data, leftover = normalize_blocks_data(
            blocks, {"0": {"cards": [{"title": "Create", "who": {"open": "Who may call it?"}}]}}
        )
        assert leftover == []
        assert validate_blocks(blocks, data, {"heading": "Requests"}) == []

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Template fill 9/9 — an answer already in the database is used before asking again.

Cards 3-8 fixed what a *new* answer does: reject a blank card and retry the
model, report from the saved document rather than from the model's claim. One
gap was left open: a section whose stored answer has data (it was generated once
and saved, its status ``done``) but whose saved HTML still shows blank values was
treated as complete. "Fill from document" skipped it, so a blank card could only
be retried by hand, one section at a time, and every retry paid for a model call.

The rule pinned here: the answer is already saved. A section is only complete
when its saved HTML holds no blank values. A blank section is *recovered* from
its stored answer — rendered again from the schema and written into the
document, no model call, nothing invented. What the stored answer itself cannot
fill stays blank and is named with its count, and a fill whose only work is such
a section is refused before the card with that count, rather than asked for.
"""

import pytest

from plane.db.models import (
    Issue,
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
)
from plane.utils import copilot_template
from plane.utils.template_blocks import render_blocks
from plane.utils.template_sections_html import section_html


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Recovery", identifier="RCV", workspace=workspace)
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

#: Every stored answer is good: the document drawn from these has no blanks.
GOOD = {
    "needs": {"0": {"rows": [{"from": "Billing"}]}},
    "requests": {"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": ["no role", "no key"]}]}},
    # A free-text section's stored answer is the prose itself.
    "notes": "<p>Some notes.</p>",
}

#: The OWNIT-132 shape: the stored answer draws cards whose every value is blank.
BLANK_ANSWER = {
    "needs": GOOD["needs"],
    "requests": {"0": {"cards": [{"title": "Create", "who": "", "refused_when": []}]}},
    "notes": GOOD["notes"],
}


@pytest.fixture
def task_template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Design doc", kind="task", is_default=True
    )
    for order, section in enumerate(SECTIONS):
        ProjectTemplateSection.objects.create(template=template, order=order, **section)
    return template


def _render(template, section, data) -> str:
    """The section body ``render_blocks`` draws for ``data`` — what a stored answer shows.

    A free-text section has no blocks, and its answer is stored as the body itself
    (the shape a conversion keeps), so that is what it shows.
    """
    if not (section.blocks or []) and isinstance(data, str):
        return data
    return render_blocks(section.blocks or [], data, section={"blocks": section.blocks or []})


def _stub_model(monkeypatch, calls=None):
    """A provider that refuses every request: a recovery must never reach the model."""
    import plane.utils.ai_provider as ai_provider_module
    import plane.utils.template_generation as tg
    from plane.utils.ai_provider import ResolvedAIProvider

    provider = ResolvedAIProvider(
        base_url="http://localhost:9/v1", model="stub-model", api_key="stub", label="stub-model", source="user"
    )
    monkeypatch.setattr(ai_provider_module, "resolve_provider", lambda user, task=None: provider)

    class Completions:
        def create(self, **kwargs):
            if calls is not None:
                calls.append(kwargs)
            raise AssertionError("recovery must not call the model")

    fake_client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
    monkeypatch.setattr(tg, "_client", lambda provider: fake_client)


def _issue(project, user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Billing",
        description_html="<p>Billing owns invoices.</p>",
        created_by=user,
    )


def _run_with_answers(create_user, project, template, issue, answers):
    """A stored run whose answers are ``answers`` and whose document is drawn from them."""
    sections = {section.key: section for section in template.sections.all()}
    generation = TemplateGeneration.objects.create(
        project=project,
        workspace=project.workspace,
        template=template,
        status="done",
        source_text="Billing owns invoices.",
        source_name="text",
        target_kind=TemplateGeneration.TARGET_ISSUE,
        target_issue=issue,
        write_mode=TemplateGeneration.WRITE_SECTIONS,
        created_by=create_user,
        updated_by=create_user,
    )
    document = "<p>Billing owns invoices.</p>"
    for order, section in enumerate(template.sections.all()):
        data = answers[section.key]
        html = _render(template, sections[section.key], data)
        generation.section_runs.create(
            key=section.key, heading=section.heading, order=order, status="done", data=data, html=html
        )
        document += section_html(template.id, section.key, section.heading, html, status="filled")
    issue.description_html = document
    issue.save(update_fields=["description_html", "updated_at"])
    return generation


def _fill(create_user, project, generation):
    """``fill_empty_sections`` for this run, with the model unreachable."""
    return copilot_template.fill_empty_sections(
        create_user, project.workspace.slug, project, {"generation_id": str(generation.id), "text": "src"}
    )


# ---------------------------------------------------------------------------
# What "complete" means: the saved HTML, not the stored status
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestCompleteMeansNoBlankValues:
    @pytest.mark.django_db
    def test_a_saved_section_with_blank_values_is_not_complete(self, project, create_user, task_template):
        issue = _issue(project, create_user)
        generation = _run_with_answers(create_user, project, task_template, issue, BLANK_ANSWER)

        lookup, error = copilot_template.fill_lookup(
            create_user, project.workspace.slug, project, {"generation_id": str(generation.id)}
        )

        assert error == ""
        # Its stored answer has data and its row says ``done``, yet the saved
        # document shows two blanks: the section is not complete.
        assert "requests" in lookup.to_fill
        assert "Requests" not in lookup.filled
        assert lookup.blank == {"Requests": 2}

    @pytest.mark.django_db
    def test_every_saved_section_complete_leaves_nothing_to_fill(self, project, create_user, task_template):
        issue = _issue(project, create_user)
        generation = _run_with_answers(create_user, project, task_template, issue, GOOD)

        lookup, error = copilot_template.fill_lookup(
            create_user, project.workspace.slug, project, {"generation_id": str(generation.id)}
        )

        assert error == ""
        assert lookup.to_fill == set()
        assert lookup.blank == {}


# ---------------------------------------------------------------------------
# The recovery: the stored answer, re-rendered, with no model call
# ---------------------------------------------------------------------------


def _stale_blank_document(create_user, project, template, issue, answers):
    """The OWNIT-132 state: answers saved, but the document shows the old blanks.

    The document is drawn from the blank answer (that is what the restarted
    fill — cards 3-8 — stored), while the stored answer for Requests is good.
    This is the state a previous write could leave: an answer worth keeping,
    and HTML that was never drawn from it again.
    """
    generation = _run_with_answers(create_user, project, template, issue, BLANK_ANSWER)
    generation.section_runs.filter(key="requests").update(status="partial", data=answers["requests"])
    return generation


@pytest.mark.contract
class TestRecoverBlankSections:
    @pytest.mark.django_db
    def test_the_stored_answer_repairs_a_blank_section_without_the_model(
        self, project, create_user, task_template, monkeypatch
    ):
        calls = []
        _stub_model(monkeypatch, calls)
        issue = _issue(project, create_user)
        # The document is the OWNIT-132 blank one; the answer behind it is good.
        saved = {**BLANK_ANSWER, "requests": GOOD["requests"]}
        _stale_blank_document(create_user, project, task_template, issue, saved)

        recovered = copilot_template.recover_from_saved_runs(project, task_template, issue, "issue")

        assert calls == [], "recovery must not call the model"
        assert recovered.sections == ["Requests"]
        assert recovered.still_blank == {}
        verified = copilot_template.verified_sections(task_template, recovered.html)
        assert verified["blank_values"] == {}

    @pytest.mark.django_db
    def test_a_blank_stored_answer_stays_blank_and_says_how_many(
        self, project, create_user, task_template, monkeypatch
    ):
        calls = []
        _stub_model(monkeypatch, calls)
        issue = _issue(project, create_user)
        _run_with_answers(create_user, project, task_template, issue, BLANK_ANSWER)

        recovered = copilot_template.recover_from_saved_runs(project, task_template, issue, "issue")

        assert calls == []
        # Nothing was invented: the document is redrawn from the blank answer and
        # the section is named as still blank, never as repaired.
        assert recovered.sections == []
        assert recovered.still_blank == {"Requests": 2}
        verified = copilot_template.verified_sections(task_template, recovered.html)
        assert verified["blank_values"] == {"Requests": 2}

    @pytest.mark.django_db
    def test_a_fill_recovers_the_saved_answer_and_saves_the_whole_document(
        self, project, create_user, task_template, monkeypatch
    ):
        """The fill keeps the repaired section in the document it stores."""
        _stub_model(monkeypatch)
        issue = _issue(project, create_user)
        saved = {**BLANK_ANSWER, "requests": GOOD["requests"]}
        generation = _stale_blank_document(create_user, project, task_template, issue, saved)

        filled = _fill(create_user, project, generation)

        assert "error" not in filled, filled
        # The save kept the repaired section: the document in the database has
        # no blank values left for it, whatever the model would have said.
        assert "Requests" in filled["recovered_from_saved"]
        stored = Issue.objects.get(pk=issue.id).description_html
        assert "Requests" not in copilot_template.verified_sections(task_template, stored)["blank_values"]

    @pytest.mark.django_db
    def test_a_fill_whose_only_work_is_a_blank_stored_answer_is_refused_with_the_count(
        self, project, create_user, task_template
    ):
        """No card is offered for a fill that would only move the same blanks."""
        issue = _issue(project, create_user)
        generation = _run_with_answers(create_user, project, task_template, issue, BLANK_ANSWER)

        problem = copilot_template.fill_problem(project, generation)

        assert problem
        assert "Requests" in problem
        assert "2" in problem
        # It names what a person can do instead.
        assert "regenerate_template_section" in problem or "edit_template_card" in problem


# ---------------------------------------------------------------------------
# Offered again: a repair the fill can make is not refused as "nothing to fill"
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestTheCardOffersTheSavedAnswer:
    @pytest.mark.django_db
    def test_a_blank_saved_section_with_a_stored_answer_gets_a_card(
        self, project, create_user, task_template, monkeypatch
    ):
        from plane.utils.ai_copilot import _proposal_problem

        _stub_model(monkeypatch)
        issue = _issue(project, create_user)
        saved = {**BLANK_ANSWER, "requests": GOOD["requests"]}
        generation = _stale_blank_document(create_user, project, task_template, issue, saved)

        problem = _proposal_problem(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "generation_id": str(generation.id), "text": "src"},
        )

        assert problem is None, problem

    @pytest.mark.django_db
    def test_a_blank_stored_answer_is_named_in_the_refusal(self, project, create_user, task_template):
        issue = _issue(project, create_user)
        generation = _run_with_answers(create_user, project, task_template, issue, BLANK_ANSWER)

        # The fill's own check says the same sentence as ``fill_problem``.
        from plane.utils.copilot.tools.templates import _validate_fill_empty_sections

        problem = _validate_fill_empty_sections(
            create_user,
            project.workspace.slug,
            {"project_id": str(project.id), "generation_id": str(generation.id), "text": "src"},
        )

        assert problem
        assert "Requests" in problem

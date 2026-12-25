# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""One template across many work items: ``apply_template_to_many``.

The gap this closes: every template tool took one ``target_id``, so "redo all 18
items with the Design Document template" meant eighteen approval cards. This one
call writes one template into many documents — named explicitly or resolved from
a scope — and becomes ONE card that lists them.

What is pinned down here:

* the skeleton lands on every item, named or scoped, in one call;
* ``fill`` generates the sections for every item from one source, in place;
* all-or-nothing: the first failure rolls the whole batch back (``bulk_apply``);
* scope drift: a scope that changed size between proposal and approval is
  refused instead of silently applying to a different set of items;
* kind safety, the card's description and preview, the proposal hook that pins
  the items (and generated sections) onto the card, and the undo plan.

The card's "one approval card" property is the proposal: ``create_proposal``
keeps every item on ``arguments["targets"]`` and the preview lists them.
"""

import uuid

import pytest

from plane.db.models import (
    CopilotProposal,
    Issue,
    Page,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
    TemplateGenerationSection,
    User,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    MUTATING_TOOLS,
    _proposal_problem,
    create_proposal,
    describe_action,
    execute_action,
    resume_arguments,
)
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot_registry import entity_write_tools
from plane.utils.copilot_undo import build_plan, capture
from plane.utils.template_sections_html import skeleton_html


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
def stranger():
    token = uuid.uuid4().hex[:8]
    return User.objects.create(email=f"bulk-tpl-{token}@example.com", username=f"bulk-tpl-{token}")


SECTIONS = [
    {
        "key": "needs",
        "heading": "Needs",
        "prompt": "One row per module.",
        "blocks": [{"type": "table", "columns": [{"key": "from", "label": "From"}]}],
    },
    {"key": "notes", "heading": "Notes", "prompt": "Free text.", "blocks": []},
]


def _template(project, *, name="Design doc", kind="task", is_default=True, sections=None):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name=name, kind=kind, is_default=is_default, rules="Use it."
    )
    for order, section in enumerate(SECTIONS if sections is None else sections):
        ProjectTemplateSection.objects.create(template=template, order=order, **section)
    return template


@pytest.fixture
def task_template(project):
    return _template(project)


@pytest.fixture
def page_template(project):
    return _template(
        project, name="Page outline", kind="page", is_default=False, sections=[{"key": "intro", "heading": "Intro"}]
    )


def _issue(project, name="Item", description_html="", user=None):
    return Issue.objects.create(
        project=project, workspace=project.workspace, name=name, description_html=description_html, created_by=user
    )


def _page(project, name, user):
    page = Page.objects.create(workspace=project.workspace, name=name, created_by=user, owned_by=user)
    ProjectPage.objects.create(project=project, workspace=project.workspace, page=page, created_by=user)
    return page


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


def _page_template(project):
    """The page counterpart of the default task template (one per project)."""
    existing = ProjectTemplate.objects.filter(project=project, kind="page", deleted_at__isnull=True).first()
    if existing is not None:
        return existing
    return _template(
        project, name="Page outline", kind="page", is_default=False, sections=[{"key": "intro", "heading": "Intro"}]
    )


def _run(user, project, args):
    return execute_action(
        user, project.workspace.slug, "apply_template_to_many", {"project_id": str(project.id), **args}
    )


# ---------------------------------------------------------------------------
# The skeleton, on many items, in one call
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestApplyToMany:
    def test_named_identifiers_get_the_skeleton_in_one_call(self, project, create_user, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(4)]
        result = _run(
            create_user,
            project,
            {
                "target_kind": "issue",
                "template_id": str(task_template.id),
                "identifiers": [str(item.id) for item in items],
            },
        )
        assert "error" not in result, result
        assert result["count"] == 4
        assert result["template"] == "Design doc"
        assert len(result["documents"]) == 4
        for item in items:
            item.refresh_from_db()
            assert skeleton_html(task_template) in item.description_html
            assert 'data-status="empty"' in item.description_html
        # Each document gets its own stored run, exactly as a single apply leaves it.
        assert TemplateGeneration.objects.filter(project=project, deleted_at__isnull=True).count() == 4
        for entry in result["documents"]:
            generation = TemplateGeneration.objects.get(pk=entry["generation_id"])
            assert set(generation.section_runs.values_list("key", flat=True)) == {"needs", "notes"}

    def test_identifiers_accept_the_human_identifier(self, project, create_user, task_template):
        item = _issue(project, name="One")
        identifier = f"TPL-{item.sequence_id}"
        result = _run(create_user, project, {"identifiers": [identifier]})
        assert "error" not in result, result
        assert result["documents"][0]["identifier"] == identifier
        item.refresh_from_db()
        assert "<h2>Needs</h2>" in item.description_html

    def test_a_scope_resolves_every_matching_item(self, project, create_user, task_template):
        tenancy = [_issue(project, name=f"Item {index}") for index in range(3)]
        other = _issue(project, name="Unrelated")
        result = _run(create_user, project, {"scope": {"query": "Item"}})
        assert "error" not in result, result
        assert result["count"] == 3
        for item in tenancy:
            item.refresh_from_db()
            assert "<h2>Needs</h2>" in item.description_html
        other.refresh_from_db()
        assert other.description_html == ""

    def test_append_keeps_the_written_description(self, project, create_user, task_template):
        item = _issue(project, name="Written", description_html="<p>The user's own words.</p>")
        second = _issue(project, name="Empty")
        result = _run(create_user, project, {"identifiers": [str(item.id), str(second.id)]})
        assert "error" not in result, result
        item.refresh_from_db()
        assert item.description_html.startswith("<p>The user's own words.</p>")
        assert "<h2>Needs</h2>" in item.description_html

    def test_replace_applies_to_empty_descriptions_only(self, project, create_user, task_template):
        item = _issue(project, name="Empty")
        result = _run(create_user, project, {"identifiers": [str(item.id)], "mode": "replace"})
        assert "error" not in result, result
        item.refresh_from_db()
        assert item.description_html.startswith("<section")

    def test_pages_can_be_named_the_way_a_person_names_them(self, project, create_user, task_template):
        first = _page(project, "Tenancy outline", create_user)
        second = _page(project, "Billing outline", create_user)
        result = _run(
            create_user,
            project,
            {
                "target_kind": "page",
                "template_id": str(_page_template(project).id),
                "identifiers": ["Tenancy outline", "Billing outline"],
            },
        )
        assert "error" not in result, result
        for page in (first, second):
            page.refresh_from_db()
            assert "<h2>Intro</h2>" in page.description_html

    def test_a_work_item_can_be_named_by_its_title(self, project, create_user, task_template):
        item = _issue(project, name="Tenancy module")
        result = _run(create_user, project, {"identifiers": ["tenancy module"]})
        assert "error" not in result, result
        item.refresh_from_db()
        assert "<h2>Needs</h2>" in item.description_html

    def test_a_page_template_lands_on_pages(self, project, create_user, page_template):
        pages = []
        for name in ("Outline A", "Outline B"):
            pages.append(_page(project, name, create_user))
        result = _run(
            create_user,
            project,
            {"target_kind": "page", "identifiers": [str(page.id) for page in pages]},
        )
        assert "error" not in result, result
        assert result["kind"] == "page"
        for page in pages:
            page.refresh_from_db()
            assert "<h2>Intro</h2>" in page.description_html


# ---------------------------------------------------------------------------
# fill: generate the sections for every item from one source
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestFillMany:
    def test_fill_writes_every_item_from_one_source(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": [{"from": "Billing"}]}}', "Notes": "These are notes."})
        items = [_issue(project, name=f"Item {index}") for index in range(3)]
        result = _run(
            create_user,
            project,
            {
                "identifiers": [str(item.id) for item in items],
                "fill": True,
                "text": "Item source.",
            },
        )
        assert "error" not in result, result
        assert result["filled"] == 6  # two sections on each of three items
        assert result["filled_from"] == "Pasted source"
        for item in items:
            item.refresh_from_db()
            html = item.description_html
            assert html.count("data-template-section") == 2
            assert 'data-status="filled"' in html
            assert "Billing" in html
            assert "These are notes." in html
        for entry in result["documents"]:
            generation = TemplateGeneration.objects.get(pk=entry["generation_id"])
            assert generation.source_text == "Item source."
            # Queried fresh: the relation manager reads rows the write cached
            # before its savepoint closed. Every section is recorded — the
            # typed one as data, the free-text one as markdown.
            runs = list(TemplateGenerationSection.objects.filter(generation=generation))
            assert {run.key for run in runs} == {"needs", "notes"}
            assert all(run.data is not None or run.markdown for run in runs)

    def test_fill_needs_a_source(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": "{}", "Notes": "n"})
        items = [_issue(project, name=f"Item {index}") for index in range(2)]
        result = _run(create_user, project, {"identifiers": [str(item.id) for item in items], "fill": True})
        assert "error" in result
        assert "source" in result["error"]
        assert Issue.issue_objects.filter(description_html__contains="data-template-section").count() == 0

    def test_generated_sections_on_the_proposal_are_reused(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": [{"from": "Billing"}]}}', "Notes": "Reused."})
        items = [_issue(project, name=f"Item {index}") for index in range(2)]
        # What the proposal kept: generation already ran, so approving must not.
        calls = {"count": 0}
        import plane.utils.template_generation as tg

        original = tg.generate_document

        def counting(*args, **kwargs):
            calls["count"] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(tg, "generate_document", counting)
        # What the proposal kept already has the shape the write stores, so the
        # write records it and reads nothing from the model at all.
        generated = {
            str(item.id): {
                "sections": {
                    "needs": {
                        "data": {"0": {"rows": [{"from": "Billing"}]}},
                        "markdown": "",
                        "html": "<table><tbody><tr><td>Billing</td></tr></tbody></table>",
                        "error": None,
                    },
                    "notes": {
                        "data": {"0": {"paragraphs": ["Reused."]}},
                        "markdown": "Reused.",
                        "html": "<p>Reused.</p>",
                        "error": None,
                    },
                }
            }
            for item in items
        }
        result = _run(
            create_user,
            project,
            {"identifiers": [str(item.id) for item in items], "fill": True, "text": "src", "generated": generated},
        )
        assert "error" not in result, result
        assert calls["count"] == 0
        for item in items:
            item.refresh_from_db()
            assert "Reused." in item.description_html


# ---------------------------------------------------------------------------
# All-or-nothing, and scope drift
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestBulkSafety:
    def test_a_failing_item_rolls_the_whole_batch_back(self, project, create_user, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(3)]
        calls = 0

        def flaky_write(*_args, **_kwargs):
            raise RuntimeError("the model wrote something the sanitizer refused")

        from plane.utils import copilot_template

        original = copilot_template._store_skeleton_run

        def store(user, template, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                flaky_write()
            return original(user, template, **kwargs)

        import unittest.mock

        with unittest.mock.patch.object(copilot_template, "_store_skeleton_run", store):
            result = _run(create_user, project, {"identifiers": [str(item.id) for item in items]})
        assert "error" in result, result
        assert result["rolled_back"] is True
        assert "Nothing was changed" in result["error"]
        for item in items:
            item.refresh_from_db()
            assert item.description_html == ""
        # The runs created before the failure are rolled back with the writes.
        assert TemplateGeneration.objects.filter(project=project).count() == 0

    def test_a_non_empty_description_refuses_replace_before_the_card(self, project, create_user, task_template):
        written = _issue(project, name="Written", description_html="<p>Keep me.</p>")
        empty = _issue(project, name="Empty")
        problem = _proposal_problem(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {
                "project_id": str(project.id),
                "identifiers": [str(written.id), str(empty.id)],
                "mode": "replace",
            },
        )
        assert problem
        assert "append" in problem
        assert "Written" in problem

    def test_an_unknown_identifier_is_reported_and_nothing_is_written(self, project, create_user, task_template):
        item = _issue(project, name="Known")
        result = _run(create_user, project, {"identifiers": [str(item.id), "TPL-999999"]})
        assert "error" in result
        assert "TPL-999999" in result["error"]
        item.refresh_from_db()
        assert item.description_html == ""

    def test_one_item_is_pointed_at_the_single_tools(self, project, create_user, task_template):
        item = _issue(project, name="Only one")
        problem = _proposal_problem(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": str(project.id), "identifiers": [str(item.id)]},
        )
        assert problem
        assert "apply_template" in problem

    def test_scope_drift_is_refused_on_approval(self, project, create_user, task_template, monkeypatch):
        from plane.utils.copilot.bulk import scope_drift, scope_snapshot

        _issue(project, name="Item A")
        _issue(project, name="Item B")
        args = {"project_id": str(project.id), "scope": {"query": "Item"}}
        snapshot = scope_snapshot(create_user, project.workspace.slug, args)
        assert snapshot["count"] == 2
        assert scope_drift(create_user, project.workspace.slug, args, snapshot) is None

        # A third item appears between the card and its approval.
        later = _issue(project, name="Item C")
        drift = scope_drift(create_user, project.workspace.slug, args, snapshot)
        assert drift is not None
        assert drift["expected"] == 2 and drift["actual"] == 3
        later.refresh_from_db()
        assert later.description_html == ""


# ---------------------------------------------------------------------------
# Kind safety and access
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestKindAndAccess:
    def test_a_page_template_cannot_be_applied_to_work_items(self, project, create_user, task_template, page_template):
        items = [_issue(project, name=f"Item {index}") for index in range(2)]
        result = _run(
            create_user,
            project,
            {"identifiers": [str(item.id) for item in items], "template_id": str(page_template.id)},
        )
        assert "error" in result
        assert "page template" in result["error"]
        for item in items:
            item.refresh_from_db()
            assert item.description_html == ""

    def test_a_stranger_cannot_apply(self, project, stranger, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(2)]
        result = _run(stranger, project, {"identifiers": [str(item.id) for item in items]})
        assert "error" in result
        assert "access denied" in result["error"].lower() or "not found" in result["error"].lower()


# ---------------------------------------------------------------------------
# The one card: description, preview, proposal hook
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestOneCard:
    def test_the_description_names_the_count_and_the_template(self, project, create_user, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(3)]
        description = describe_action(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": str(project.id), "identifiers": [str(item.id) for item in items]},
        )
        assert "Design doc" in description
        assert "3 work items" in description

    def test_the_description_folds_a_long_list(self, project, create_user, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(12)]
        description = describe_action(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": str(project.id), "identifiers": [str(item.id) for item in items]},
        )
        assert "12 work items" in description
        assert "…" in description

    def test_the_description_says_when_sections_are_filled(self, project, create_user, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(2)]
        description = describe_action(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {
                "project_id": str(project.id),
                "identifiers": [str(item.id) for item in items],
                "fill": True,
                "text": "src",
            },
        )
        assert description.startswith("Fill")

    def test_the_preview_lists_every_document_with_its_before_and_after(self, project, create_user, task_template):
        from plane.utils.copilot_diff import preview_diff

        first = _issue(project, name="First", description_html="<p>Existing text.</p>")
        second = _issue(project, name="Second")
        preview = preview_diff(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": str(project.id), "identifiers": [str(first.id), str(second.id)]},
        )
        assert preview["tool"] == "apply_template_to_many"
        assert preview["count"] == 2
        assert preview["template"] == "Design doc"
        assert preview["sections"] == ["Needs", "Notes"]
        identifiers = [row["identifier"] for row in preview["items"]]
        assert identifiers == [f"TPL-{first.sequence_id}", f"TPL-{second.sequence_id}"]
        row = preview["items"][0]["fields"][0]
        assert row["is_text"] is True
        assert "Existing text." in row["before"]
        assert "Existing text." in row["after"] and "Needs" in row["after"]

    def test_the_proposal_keeps_every_item_on_one_card(self, workspace, create_user, project, task_template):
        items = [_issue(project, name=f"Item {index}") for index in range(5)]
        args = {"project_id": str(project.id), "identifiers": [str(item.id) for item in items]}
        proposal = create_proposal(create_user, project.workspace.slug, "apply_template_to_many", args)
        assert proposal is not None
        assert proposal.arguments["targets"] == [str(item.id) for item in items]
        assert proposal.preview_diff["count"] == 5
        assert len(proposal.preview_diff["items"]) == 5
        # One proposal row for all five items — the property the card depends on.
        assert CopilotProposal.objects.filter(workspace=workspace, tool="apply_template_to_many").count() == 1

    def test_the_proposal_generates_fills_once(self, workspace, create_user, project, task_template, monkeypatch):
        _stub_model(monkeypatch, {"Needs": '{"0": {"rows": [{"from": "Billing"}]}}', "Notes": "Notes."})
        items = [_issue(project, name=f"Item {index}") for index in range(2)]
        args = {
            "project_id": str(project.id),
            "identifiers": [str(item.id) for item in items],
            "fill": True,
            "text": "s",
        }
        proposal = create_proposal(create_user, project.workspace.slug, "apply_template_to_many", args)
        assert proposal is not None
        assert set(proposal.arguments["generated"]) == {str(item.id) for item in items}
        # The card's technical details do not carry the generated payload.
        assert "generated" not in proposal.preview_diff
        # Approving runs the same call with the pinned arguments and writes each item.
        applied = execute_action(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            resume_arguments("apply_template_to_many", proposal.arguments, None),
        )
        assert "error" not in applied, applied
        for item in items:
            item.refresh_from_db()
            assert "Billing" in item.description_html

    def test_the_proposal_survives_a_bad_argument(self, workspace, create_user, project, task_template):
        # A raw identifier reaching a UUID lookup must not abort the proposal.
        proposal = create_proposal(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": "TPL", "identifiers": ["nope"]},
        )
        assert proposal is not None
        assert "targets" not in proposal.arguments


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestUndoAndRegistration:
    def test_the_tool_is_registered_and_mutating(self):
        assert "apply_template_to_many" in ALL_TOOLS
        assert "apply_template_to_many" in MUTATING_TOOLS
        assert "apply_template_to_many" in entity_write_tools("template")

    def test_the_inverse_restores_every_document_and_discards_every_run(self):
        plan = build_plan(
            "apply_template_to_many",
            {"project_id": "p-1"},
            {
                "project_id": "p-1",
                "documents": [
                    {"target_kind": "issue", "target_id": "i-1", "html": "<p>one</p>"},
                    {"target_kind": "issue", "target_id": "i-2", "html": "<p>two</p>"},
                ],
            },
            {
                "count": 2,
                "documents": [
                    {"id": "i-1", "generation_id": "g-1"},
                    {"id": "i-2", "generation_id": "g-2"},
                ],
            },
        )
        assert plan["undoable"] is True
        ops = [step["op"] for step in plan["steps"]]
        assert ops == ["set_descriptions", "set_descriptions", "discard_template_runs"]
        assert [step["html"] for step in plan["steps"][:2]] == ["<p>one</p>", "<p>two</p>"]
        assert plan["steps"][2]["generation_ids"] == ["g-1", "g-2"]

    def test_a_failed_bulk_apply_is_not_undoable(self):
        plan = build_plan("apply_template_to_many", {}, {}, {"error": "rolled back"})
        assert plan["undoable"] is False

    def test_the_snapshot_records_every_touched_description(self, project, create_user, task_template):
        first = _issue(project, name="First", description_html="<p>one</p>")
        second = _issue(project, name="Second", description_html="<p>two</p>")
        snapshot = capture(
            create_user,
            project.workspace.slug,
            "apply_template_to_many",
            {"project_id": str(project.id), "identifiers": [str(first.id), str(second.id)]},
        )
        assert [document["target_id"] for document in snapshot["documents"]] == [str(first.id), str(second.id)]
        assert [document["html"] for document in snapshot["documents"]] == ["<p>one</p>", "<p>two</p>"]

    def test_apply_then_undo_restores_the_descriptions(self, project, create_user, task_template):
        from plane.utils.copilot_undo import apply_plan

        first = _issue(project, name="First", description_html="<p>one</p>")
        second = _issue(project, name="Second", description_html="")
        args = {"project_id": str(project.id), "identifiers": [str(first.id), str(second.id)]}
        before = capture(create_user, project.workspace.slug, "apply_template_to_many", args)
        result = _run(create_user, project, {"identifiers": args["identifiers"]})
        assert "error" not in result, result
        plan = build_plan("apply_template_to_many", args, before, result)
        assert plan["undoable"] is True
        undo = apply_plan(create_user, project.workspace.slug, plan)
        assert "error" not in undo, undo
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.description_html == "<p>one</p>"
        assert second.description_html == ""
        assert TemplateGeneration.objects.filter(project=project, deleted_at__isnull=True).count() == 0


@pytest.mark.unit
class TestConvertManyRegistration:
    """The bulk conversion is registered wherever the other template writes are."""

    def test_the_tool_and_its_undo_hooks_are_registered(self):
        from plane.utils.copilot_undo import INVERSE, SNAPSHOT

        assert "convert_to_template_to_many" in ALL_TOOLS
        assert "convert_to_template_to_many" in MUTATING_TOOLS
        assert "convert_to_template_to_many" in entity_write_tools("template")
        assert "convert_to_template_to_many" in SNAPSHOT
        assert "convert_to_template_to_many" in INVERSE

    def test_the_diff_module_knows_the_tool(self):
        from plane.utils.copilot_diff import _TEMPLATE_TOOLS

        assert "convert_to_template_to_many" in _TEMPLATE_TOOLS

    def test_the_description_states_the_count_and_the_template(self, project, create_user, task_template):
        first = _issue(project, name="First")
        second = _issue(project, name="Second")
        described = describe_action(
            create_user,
            project.workspace.slug,
            "convert_to_template_to_many",
            {
                "project_id": str(project.id),
                "target_kind": "issue",
                "identifiers": [str(first.id), str(second.id)],
            },
        )
        assert "2" in described
        assert "Design doc" in described
        assert "convert" in described.lower()

    def test_the_inverse_restores_every_document_and_discards_every_run(self):
        plan = build_plan(
            "convert_to_template_to_many",
            {"project_id": "p-1"},
            {
                "project_id": "p-1",
                "documents": [
                    {"target_kind": "issue", "target_id": "i-1", "html": "<p>one</p>"},
                    {"target_kind": "issue", "target_id": "i-2", "html": "<p>two</p>"},
                ],
            },
            {
                "count": 2,
                "documents": [
                    {"id": "i-1", "generation_id": "g-1", "status": "converted"},
                    {"id": "i-2", "generation_id": "g-2", "status": "converted"},
                ],
            },
        )
        assert plan["undoable"] is True
        assert [step["op"] for step in plan["steps"]] == [
            "set_descriptions",
            "set_descriptions",
            "discard_template_runs",
        ]
        assert [step["html"] for step in plan["steps"][:2]] == ["<p>one</p>", "<p>two</p>"]
        assert plan["steps"][2]["generation_ids"] == ["g-1", "g-2"]

    def test_a_batch_that_wrote_nothing_is_not_undoable(self):
        plan = build_plan(
            "convert_to_template_to_many",
            {},
            {"project_id": "p-1", "documents": []},
            {"count": 0, "documents": [], "error": "nothing to convert"},
        )
        assert plan["undoable"] is False

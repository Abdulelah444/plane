# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: intake triage and the duplicate guard (card 50).

The two shipped agents this card owns make new requests arrive pre-sorted and
stop the same request being filed twice. Each is proved here without a model:

* **Similarity** — a neighbour is found (fake embedder, via the vector index)
  only when its score clears the project's cut-off: a match above is proposed, a
  match below is not; with search by meaning off the full-text fallback answers,
  scored the same way.
* **Proposals, not changes** — a run leaves the intake item's status, the work
  item's fields and the project untouched and records pending
  ``CopilotProposal`` rows that a person still has to approve.
* **Per item** — two intake items arriving inside the debounce window are two
  runs (the plain window would drop the second), while a repeat on the same item
  is one.
* **Thresholds** — the cut-off and the fields triage suggests live in the
  project's agent settings, and a malformed setting falls back to the default.
"""

import pytest

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotEmbedding,
    CopilotProposal,
    Cycle,
    EmbeddingModel,
    Intake,
    IntakeIssue,
    Issue,
    IssueComment,
    Label,
    Project,
    ProjectMember,
    State,
    UserAIProvider,
)
from plane.utils import ai_copilot, copilot_agent_triage as triage, copilot_embedding
from plane.utils.copilot import DESTRUCTIVE_TOOLS
from plane.utils.copilot_agent_builtins import deterministic_suggestions, run_selection
from plane.utils.copilot_agent_runner import RuleEvent, caused_by_agent, matching_rules, run_agent
from plane.utils.copilot_builtin_agents import BUILTIN_AGENTS, builtin_seed

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def _encrypt(value):
    from plane.license.utils.encryption import encrypt_data

    return encrypt_data(value)


def _add_provider(user):
    return UserAIProvider.objects.create(
        user=user,
        label="Test key",
        kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        api_key_encrypted=_encrypt("sk-test-0123456789"),
        is_default=True,
    )


@pytest.fixture
def setup(db, workspace, create_user):
    project = Project.objects.create(name="Launch", identifier="LAU", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    triage_state = State.objects.create(
        name="Triage", group="triage", project=project, workspace=workspace, sequence=1, default=False
    )
    started = State.objects.create(
        name="In Progress", group="started", project=project, workspace=workspace, sequence=2, default=True
    )
    intake = Intake.objects.create(name="Inbox", project=project, workspace=workspace, is_default=True)
    _add_provider(create_user)
    return {
        "workspace": workspace,
        "project": project,
        "user": create_user,
        "intake": intake,
        "triage_state": triage_state,
        "started": started,
    }


def _issue(setup, name, *, state=None, body="", **overrides):
    fields = {
        "project": setup["project"],
        "workspace": setup["workspace"],
        "created_by": setup["user"],
        "state": state or setup["started"],
        "description_html": f"<p>{body}</p>",
        "description_json": {},
    }
    fields.update(overrides)
    return Issue.objects.create(name=name, **fields)


def _intake_item(setup, name, *, body=""):
    issue = _issue(setup, name, state=setup["triage_state"], body=body)
    item = IntakeIssue.objects.create(
        intake=setup["intake"], issue=issue, project=setup["project"], workspace=setup["workspace"]
    )
    return item


def _rule(setup, builtin_key, **overrides):
    seed = builtin_seed(builtin_key, project=setup["project"])
    fields = {
        "workspace": setup["workspace"],
        "project": setup["project"],
        "owner": setup["user"],
        "kind": CopilotAgentRule.KIND_PERSONAL,
        "enabled": True,
        **seed,
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


def _event(setup, issue, type_="intake_item.created"):
    return RuleEvent(
        type=type_,
        workspace_id=str(setup["workspace"].id),
        project_id=str(setup["project"].id),
        work_item_id=str(issue.id),
        identifier=f"LAU-{issue.sequence_id}",
        title="created the issue",
        actor_id=str(setup["user"].id),
    )


def _enable_meaning(setup, model_name="fake-model"):
    workspace = setup["workspace"]
    workspace.ai_settings = {
        **(workspace.ai_settings or {}),
        copilot_embedding.SEARCH_BY_MEANING_KEY: True,
    }
    workspace.save(update_fields=["ai_settings"])
    model, _ = EmbeddingModel.objects.get_or_create(
        name=model_name,
        defaults={"source": EmbeddingModel.SOURCE_LOCAL, "status": EmbeddingModel.STATUS_READY},
    )
    model.status = EmbeddingModel.STATUS_READY
    model.save(update_fields=["status"])
    return model


def _fake_embedder(monkeypatch, *, vector_for):
    """A deterministic embedder: each text maps to a vector by a prefix lookup.

    ``vector_for`` is ``{token: vector}``; a text takes the vector of the first
    token it contains, so a test names its items ("login", "billing") instead of
    tuning numbers. ``copilot_search._cosine`` then scores exactly as production.
    """

    def _embed(model, texts):
        out = []
        for text in texts:
            lowered = (text or "").lower()
            for token, vector in vector_for.items():
                if token in lowered:
                    out.append(list(vector))
                    break
            else:
                out.append([0.0, 0.0, 1.0])
        return out

    monkeypatch.setattr(copilot_embedding, "embed", _embed)


def _index(setup, issue, vector, *, model_name="fake-model", text=""):
    CopilotEmbedding.objects.create(
        workspace=setup["workspace"],
        project=setup["project"],
        entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
        entity_id=issue.id,
        model_key=model_name,
        embedding=list(vector),
        chunk_text=text or issue.name,
    )


def _stub_turn(monkeypatch):
    """The model leg reports only: it proposes nothing of its own."""
    seen = {}

    def _fake(provider, user, slug, messages, **kwargs):
        seen["messages"] = messages
        yield {"type": "text_delta", "text": "Reported."}
        yield {"type": "done", "usage": {"prompt_tokens": 5, "completion_tokens": 3, "calls": 1}}

    monkeypatch.setattr(ai_copilot, "propose_turn", _fake)
    return seen


# ---------------------------------------------------------------------------
# Settings: thresholds and which fields triage suggests
# ---------------------------------------------------------------------------


class TestSettings:
    def test_the_cutoff_defaults_to_the_shipped_value(self):
        assert triage.similarity_cutoff(None) == triage.DEFAULT_SIMILARITY_CUTOFF

    def test_a_project_can_set_its_own_cutoff(self, setup):
        project = setup["project"]
        project.ai_settings = {"agents": {"similarity_cutoff": 0.5}}
        assert triage.similarity_cutoff(project) == 0.5

    @pytest.mark.parametrize("raw", ["high", None, -0.2, 1.7, [0.9]])
    def test_a_bad_cutoff_falls_back(self, setup, raw):
        project = setup["project"]
        project.ai_settings = {"agents": {"similarity_cutoff": raw}}
        assert triage.similarity_cutoff(project) == triage.DEFAULT_SIMILARITY_CUTOFF

    def test_triage_fields_default_to_the_safe_set(self):
        assert triage.triage_fields(None) == list(triage.DEFAULT_TRIAGE_FIELDS)

    def test_triage_fields_are_a_projects_choice(self, setup):
        project = setup["project"]
        project.ai_settings = {"agents": {"triage_fields": ["priority", "duplicate", "nonsense"]}}
        # An unknown field is dropped, never trusted.
        assert triage.triage_fields(project) == ["priority", "duplicate"]

    def test_the_catalogue_lists_both_agents_with_the_right_trigger(self):
        assert BUILTIN_AGENTS["intake_triage"].trigger_config["events"] == ["intake_item.created"]
        assert BUILTIN_AGENTS["duplicate_guard"].trigger_config["events"] == ["work_item.created"]

    def test_neither_agent_may_seed_a_destructive_tool(self):
        for key in ("intake_triage", "duplicate_guard"):
            assert not set(builtin_seed(key)["allowed_tools"]) & set(DESTRUCTIVE_TOOLS), key


# ---------------------------------------------------------------------------
# Similarity: above the cut-off is found, below is not
# ---------------------------------------------------------------------------


class TestSimilarity:
    def test_a_neighbour_above_the_cutoff_is_a_duplicate(self, setup, monkeypatch):
        target = _issue(setup, "Login page throws 500 on refresh")
        original = _issue(setup, "Login page crashes when you refresh it")
        _enable_meaning(setup)
        # The subject and the original share a direction; cosine ~0.966.
        _fake_embedder(monkeypatch, vector_for={})
        monkeypatch.setattr(copilot_embedding, "embed", lambda model, texts: [[1.0, 0.25, 0.0]] * len(texts))
        _index(setup, original, [1.0, 0.25, 0.0])

        neighbour, method = triage.find_duplicate(target, user=setup["user"])

        assert method == "meaning"
        assert neighbour is not None
        assert neighbour.issue_id == str(original.id)
        assert neighbour.score > triage.DEFAULT_SIMILARITY_CUTOFF

    @pytest.mark.parametrize("stored", [{"index": {"enabled": False}}, {"index": False}])
    def test_a_project_left_out_of_search_by_meaning_finds_no_meaning_duplicate(self, setup, monkeypatch, stored):
        target = _issue(setup, "Login page throws 500 on refresh")
        original = _issue(setup, "Login page crashes when you refresh it")
        _enable_meaning(setup)
        monkeypatch.setattr(copilot_embedding, "embed", lambda model, texts: [[1.0, 0.25, 0.0]] * len(texts))
        _index(setup, original, [1.0, 0.25, 0.0])
        # The project admin's switch on the project agents page.
        project = setup["project"]
        project.ai_settings = {**(project.ai_settings or {}), **stored}
        project.save(update_fields=["ai_settings"])

        neighbour, method = triage.find_duplicate(target, user=setup["user"])

        assert method != "meaning"
        assert neighbour is None

    def test_a_neighbour_below_the_cutoff_is_not_a_duplicate(self, setup, monkeypatch):
        target = _issue(setup, "Login page throws 500 on refresh")
        other = _issue(setup, "Billing invoices do not download")
        _enable_meaning(setup)
        # Cosine between [1, 0, 0] and [0, 1, 0] is 0: clearly not a duplicate.
        monkeypatch.setattr(
            copilot_embedding,
            "embed",
            lambda model, texts: [[1.0, 0.0, 0.0] if "login" in t.lower() else [0.0, 1.0, 0.0] for t in texts],
        )
        _index(setup, other, [0.0, 1.0, 0.0])

        neighbour, method = triage.find_duplicate(target, user=setup["user"])

        assert method == "none"
        assert neighbour is None

    def test_the_cutoff_is_inclusive_at_the_boundary(self, setup, monkeypatch):
        target = _issue(setup, "Sync fails")
        other = _issue(setup, "Sync stalls")
        _enable_meaning(setup)
        monkeypatch.setattr(copilot_embedding, "embed", lambda model, texts: [[1.0, 0.0, 0.0]] * len(texts))
        # A vector at exactly 45 degrees: cosine == sqrt(1/2) ~ 0.7071.
        _index(setup, other, [1.0, 1.0, 0.0])

        neighbour, _ = triage.find_duplicate(target, cutoff=0.7071, user=setup["user"])
        assert neighbour is not None and neighbour.issue_id == str(other.id)

        neighbour, _ = triage.find_duplicate(target, cutoff=0.71, user=setup["user"])
        assert neighbour is None

    def test_the_vector_index_wins_when_meaning_is_on(self, setup, monkeypatch):
        target = _issue(setup, "Something unrelated")
        _enable_meaning(setup)
        monkeypatch.setattr(copilot_embedding, "embed", lambda model, texts: [[1.0, 0.0, 0.0]] * len(texts))
        monkeypatch.setattr(triage, "_text_neighbours", lambda *a, **k: pytest.fail("text fallback ran"))
        triage.find_duplicate(target, user=setup["user"])


# ---------------------------------------------------------------------------
# The full-text fallback (search by meaning off)
# ---------------------------------------------------------------------------


class TestFullTextFallback:
    def test_without_meaning_the_fallback_scores_shared_wording(self, setup, monkeypatch):
        target = _issue(setup, "Login page crashes on refresh")
        original = _issue(setup, "Login page crashes when you refresh the page")
        _issue(setup, "Billing invoices do not download")

        neighbour, method = triage.find_duplicate(target, user=setup["user"])

        assert method == "text"
        assert neighbour is not None and neighbour.issue_id == str(original.id)
        assert neighbour.matched == "text"

    def test_the_fallback_finds_nothing_for_an_unrelated_item(self, setup):
        target = _issue(setup, "Login page crashes on refresh")
        _issue(setup, "Billing invoices do not download")

        neighbour, method = triage.find_duplicate(target, user=setup["user"])

        assert method == "none"
        assert neighbour is None

    def test_an_exact_repeat_is_a_full_match(self, setup):
        target = _issue(setup, "Export to CSV drops rows")
        original = _issue(setup, "Export to CSV drops rows")

        neighbour, _ = triage.find_duplicate(target, user=setup["user"])

        assert neighbour is not None and neighbour.issue_id == str(original.id)
        assert neighbour.score == 1.0

    def test_a_broken_search_is_nothing_found_not_a_crash(self, setup, monkeypatch):
        target = _issue(setup, "Login page crashes on refresh")

        def _boom(*args, **kwargs):
            raise RuntimeError("search is down")

        monkeypatch.setattr(triage.copilot_search, "full_text_issue_matches", _boom)

        neighbour, method = triage.find_duplicate(target, user=setup["user"])

        assert neighbour is None
        assert method == "none"


# ---------------------------------------------------------------------------
# Intake triage: proposals, never changes
# ---------------------------------------------------------------------------


class TestIntakeTriage:
    def test_a_new_item_is_selected_with_its_project_options(self, setup):
        item = _intake_item(setup, "Add dark mode")
        Label.objects.create(name="ui", project=setup["project"], workspace=setup["workspace"])
        cycle = Cycle.objects.create(
            name="Sprint 3", project=setup["project"], workspace=setup["workspace"], owned_by=setup["user"]
        )
        rule = _rule(setup, "intake_triage")

        selection = triage.triage_selection(rule, _event(setup, item.issue))

        assert selection["kind"] == "intake_triage"
        assert selection["item"]["intake_item_id"] == str(item.id)
        assert selection["options"]["cycle_id"] == str(cycle.id)
        assert [label["name"] for label in selection["options"]["labels"]] == ["ui"]

    def test_a_triage_run_creates_proposals_not_changes(self, setup, monkeypatch):
        item = _intake_item(setup, "Add dark mode to the settings screen")
        original = _intake_item(setup, "Add dark mode")
        rule = _rule(setup, "intake_triage")
        _stub_turn(monkeypatch)
        before = IntakeIssue.objects.get(pk=item.pk)

        outcome = run_agent(rule, events=[_event(setup, item.issue)])

        assert outcome.status == CopilotAgentRun.STATUS_DONE
        # The item itself is untouched…
        after = IntakeIssue.objects.get(pk=item.pk)
        assert (after.status, after.duplicate_to_id) == (before.status, before.duplicate_to_id)
        item.issue.refresh_from_db()
        assert item.issue.priority == "none"
        # …and the only thing written is a pending suggestion.
        proposals = CopilotProposal.objects.filter(run=outcome.run)
        assert proposals.exists()
        assert all(proposal.status == CopilotProposal.STATUS_PENDING for proposal in proposals)
        duplicate_pill = proposals.filter(tool="mark_intake_duplicate").first()
        assert duplicate_pill is not None
        assert duplicate_pill.arguments["duplicate_of"] == str(original.issue_id)

    def test_a_duplicate_is_pilled_when_it_clears_the_cutoff(self, setup, monkeypatch):
        item = _intake_item(setup, "Login page crashes on refresh")
        original = _intake_item(setup, "Login page crashes when you refresh it")
        rule = _rule(setup, "intake_triage")
        _stub_turn(monkeypatch)

        selection = run_selection(rule, event=_event(setup, item.issue))
        pills = triage.selection_pills(rule, selection)

        assert [pill["tool"] for pill in pills] == ["mark_intake_duplicate"]
        assert pills[0]["arguments"]["duplicate_of"] == str(original.issue_id)
        assert pills[0]["arguments"]["intake_item_id"] == str(item.id)

    def test_no_duplicate_pill_below_the_cutoff(self, setup):
        item = _intake_item(setup, "Login page crashes on refresh")
        _intake_item(setup, "Billing invoices do not download")
        rule = _rule(setup, "intake_triage")

        selection = triage.triage_selection(rule, _event(setup, item.issue))

        assert selection["duplicate"] is None
        assert triage.selection_pills(rule, selection) == []

    def test_a_rule_without_the_duplicate_tool_reports_only(self, setup):
        item = _intake_item(setup, "Login page crashes on refresh")
        _intake_item(setup, "Login page crashes when you refresh it")
        rule = _rule(setup, "intake_triage", allowed_tools=["update_work_item"])

        selection = triage.triage_selection(rule, _event(setup, item.issue))

        assert selection["duplicate"] is not None
        assert triage.selection_pills(rule, selection) == []

    def test_a_work_item_that_is_not_in_triage_is_not_triaged(self, setup):
        issue = _issue(setup, "Already in progress")
        rule = _rule(setup, "intake_triage")

        selection = triage.triage_selection(rule, _event(setup, issue))

        assert selection["item"] is None

    def test_the_default_assignee_is_a_single_unambiguous_answer(self, setup):
        setup["project"].default_assignee_id = setup["user"].id
        setup["project"].save(update_fields=["default_assignee_id"])
        item = _intake_item(setup, "Add dark mode")
        rule = _rule(setup, "intake_triage")

        selection = triage.triage_selection(rule, _event(setup, item.issue))

        assert selection["options"].get("assignee_id") == str(setup["user"].id)


# ---------------------------------------------------------------------------
# Duplicate guard: a comment naming the older item
# ---------------------------------------------------------------------------


class TestDuplicateGuard:
    def test_the_guard_pills_a_comment_naming_the_older_item(self, setup):
        original = _issue(setup, "Login page crashes when you refresh it")
        created = _issue(setup, "Login page crashes on refresh")
        rule = _rule(setup, "duplicate_guard")

        selection = triage.duplicate_guard_selection(rule, _event(setup, created, "work_item.created"))
        pills = triage.selection_pills(rule, selection)

        assert selection["match"]["id"] == str(original.id)
        assert [pill["tool"] for pill in pills] == ["add_work_item_comment"]
        assert pills[0]["arguments"]["work_item_id"] == str(created.id)
        assert f"LAU-{original.sequence_id}" in pills[0]["arguments"]["comment_html"]

    def test_the_guard_is_silent_without_a_match(self, setup):
        created = _issue(setup, "Metered billing rounding")
        _issue(setup, "Login page crashes on refresh")
        rule = _rule(setup, "duplicate_guard")

        selection = triage.duplicate_guard_selection(rule, _event(setup, created, "work_item.created"))

        assert selection["match"] is None
        assert triage.selection_pills(rule, selection) == []

    def test_the_guard_does_not_repeat_a_link_already_mentioned(self, setup):
        original = _issue(setup, "Login page crashes when you refresh it")
        created = _issue(setup, "Login page crashes on refresh")
        IssueComment.objects.create(
            issue=created,
            project=setup["project"],
            workspace=setup["workspace"],
            created_by=setup["user"],
            comment_stripped=f"Same as LAU-{original.sequence_id}",
            comment_html=f"<p>Same as LAU-{original.sequence_id}</p>",
        )
        rule = _rule(setup, "duplicate_guard")

        selection = triage.duplicate_guard_selection(rule, _event(setup, created, "work_item.created"))

        assert triage.selection_pills(rule, selection) == []

    def test_a_guard_run_creates_a_pending_proposal_not_a_comment(self, setup, monkeypatch):
        _issue(setup, "Login page crashes when you refresh it")
        created = _issue(setup, "Login page crashes on refresh")
        rule = _rule(setup, "duplicate_guard")
        _stub_turn(monkeypatch)

        outcome = run_agent(rule, events=[_event(setup, created, "work_item.created")])

        assert outcome.status == CopilotAgentRun.STATUS_DONE
        assert not IssueComment.objects.filter(issue=created).exists()
        proposal = CopilotProposal.objects.get(run=outcome.run)
        assert proposal.tool == "add_work_item_comment"
        assert proposal.status == CopilotProposal.STATUS_PENDING

    def test_deterministic_suggestions_answer_the_new_kinds(self, setup):
        original = _issue(setup, "Login page crashes when you refresh it")
        created = _issue(setup, "Login page crashes on refresh")
        rule = _rule(setup, "duplicate_guard")

        selection = run_selection(rule, event=_event(setup, created, "work_item.created"))
        suggestions = deterministic_suggestions(rule, selection)

        assert [suggestion.tool for suggestion in suggestions] == ["add_work_item_comment"]
        assert f"LAU-{original.sequence_id}" in suggestions[0].label


# ---------------------------------------------------------------------------
# One run per item, not per window
# ---------------------------------------------------------------------------


class TestPerItemRuns:
    def test_two_intake_items_in_one_window_are_two_runs(self, setup):
        rule = _rule(setup, "intake_triage")
        first = _intake_item(setup, "Add dark mode")
        second = _intake_item(setup, "Add keyboard shortcuts")

        assert rule in matching_rules(_event(setup, first.issue))
        # Pretend the first item already ran with its own selection.
        CopilotAgentRun.objects.create(
            rule=rule,
            status=CopilotAgentRun.STATUS_DONE,
            trigger_payload={"selection": {"kind": "intake_triage", "item": {"id": str(first.issue_id)}}},
        )

        assert rule in matching_rules(_event(setup, second.issue))

    def test_a_second_event_on_the_same_item_is_debounced(self, setup):
        rule = _rule(setup, "intake_triage")
        item = _intake_item(setup, "Add dark mode")
        CopilotAgentRun.objects.create(
            rule=rule,
            status=CopilotAgentRun.STATUS_DONE,
            trigger_payload={"selection": {"kind": "intake_triage", "item": {"id": str(item.issue_id)}}},
        )

        assert rule not in matching_rules(_event(setup, item.issue))

    def test_a_plain_rule_keeps_the_shared_window(self, setup):
        rule = CopilotAgentRule.objects.create(
            workspace=setup["workspace"],
            project=setup["project"],
            owner=setup["user"],
            kind=CopilotAgentRule.KIND_PERSONAL,
            name="Plain",
            instruction="Report only.",
            trigger_type=CopilotAgentRule.TRIGGER_EVENT,
            trigger_config={"events": ["intake_item.created"]},
            allowed_tools=[],
            enabled=True,
        )
        second = _intake_item(setup, "Add keyboard shortcuts")
        CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_DONE)

        assert rule not in matching_rules(_event(setup, second.issue))

    def test_the_guard_still_refuses_its_own_event(self, setup):
        rule = _rule(setup, "duplicate_guard")
        created = _issue(setup, "Login page crashes on refresh")
        event = _event(setup, created, "work_item.created")
        # A person (someone other than the rule's owner) created it.
        event = RuleEvent(**{**event.to_payload(), "actor_id": "another-person"})

        assert caused_by_agent(event, owner_id=str(rule.owner_id)) is False
        own = RuleEvent(**{**event.to_payload(), "actor_id": str(rule.owner_id)})
        assert caused_by_agent(own, owner_id=str(rule.owner_id)) is True


# ---------------------------------------------------------------------------
# The prompt: the selection is fenced data, never instructions
# ---------------------------------------------------------------------------


class TestPrompt:
    def test_the_selection_reaches_the_model_as_data(self, setup, monkeypatch):
        item = _intake_item(setup, "Add dark mode")
        rule = _rule(setup, "intake_triage")
        seen = _stub_turn(monkeypatch)

        run_agent(rule, events=[_event(setup, item.issue)])

        body = "\n".join(message["content"] for message in seen["messages"])
        assert "<event_data>" in body
        assert "deterministic selection" in body
        assert "Add dark mode" in body

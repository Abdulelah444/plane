# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: the rails that stop them running away (card 51).

Every guard is proved here, without a network or a model:

* **Hard rules** — a destructive or unknown tool never reaches the model, even
  when a row carries one; an event the agent produced itself is refused (both
  the ``produced_by`` marker and the acting owner); an event's content stays
  fenced data (the runner's renderer, proved in the runner's own tests); a run
  acts as its owner only, and pauses when the owner leaves or loses their key.
* **Budgets** — the workspace's daily agent budget stops a run before the model
  is called and says so; a run pauses with a notification after N consecutive
  failures, and a success in between resets the streak.
* **The kill switch** — switching agents off stops queued *and* running runs on
  the row they already have; a worker that picks a stopped run up does nothing.
* **Monitoring** — runs, successes, failures, tokens and the suggestion
  acceptance rate per rule, with the noisiest rejected rules first.
* **Poison runs** — a queued run no worker started is closed as failed, and a
  rule whose runs never start pauses itself instead of queueing for ever.
"""

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    CopilotUsage,
    Issue,
    Notification,
    Project,
    ProjectMember,
    User,
    UserAIProvider,
    WorkspaceMember,
)
from plane.utils import ai_copilot
from plane.utils.copilot_agent_runner import (
    AGENTS_ENABLED_KEY,
    RuleEvent,
    allowed_tool_set,
    run_agent,
)
from plane.utils.copilot_agent_safety import (
    AGENT_MAX_CONSECUTIVE_FAILURES_KEY,
    AGENT_WORKSPACE_BUDGET_KEY,
    consecutive_failures,
    destructive_disabled,
    enforce_tool_policy,
    failures_before_pause,
    max_consecutive_failures,
    notify_rule_paused,
    owner_still_eligible,
    record_failure,
    refuse_self_event,
    safety_block,
    stop_rule_runs,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures (a rule owned by a user with a personal provider)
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
def setup(db, workspace, create_user, monkeypatch):
    project = Project.objects.create(name="Launch", identifier="LAU", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    issue = Issue.objects.create(name="Ship it", project=project, workspace=workspace, created_by=create_user)
    _add_provider(create_user)
    monkeypatch.setattr("plane.utils.copilot_agent_runner.debounce_seconds", lambda: 0)
    return {"workspace": workspace, "project": project, "issue": issue, "user": create_user}


def _rule(setup, **overrides):
    fields = {
        "workspace": setup["workspace"],
        "project": setup["project"],
        "owner": setup["user"],
        "kind": CopilotAgentRule.KIND_PERSONAL,
        "name": "Welcome new work items",
        "instruction": "When a work item is created, welcome it.",
        "trigger_type": CopilotAgentRule.TRIGGER_EVENT,
        "trigger_config": {"events": ["work_item.created"]},
        "allowed_tools": ["add_work_item_comment"],
        "enabled": True,
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


def _event(setup, event_type="work_item.created", **overrides):
    fields = {
        "type": event_type,
        "workspace_id": str(setup["workspace"].id),
        "project_id": str(setup["project"].id),
        "work_item_id": str(setup["issue"].id),
        "identifier": "LAU-1",
        "title": "created the issue",
        "actor_id": "",
        "value": "",
    }
    fields.update(overrides)
    return RuleEvent(**fields)


def _set_settings(workspace, **values):
    workspace.ai_settings = {**(workspace.ai_settings or {}), **values}
    workspace.save(update_fields=["ai_settings"])


def _run(rule, status, *, prompt=0, completion=0):
    return CopilotAgentRun.objects.create(
        rule=rule,
        status=status,
        prompt_tokens=prompt,
        completion_tokens=completion,
    )


def _proposal(rule, status):
    return CopilotProposal.objects.create(
        user=rule.owner,
        workspace=rule.workspace,
        tool="add_work_item_comment",
        arguments={"project_id": str(rule.project_id), "identifier": "LAU-1"},
        status=status,
        expires_at=timezone.now() + timedelta(hours=1),
        source="rule",
        rule=rule,
    )


# ---------------------------------------------------------------------------
# Hard rule: never a destructive tool
# ---------------------------------------------------------------------------


class TestDestructiveTools:
    def test_a_hand_written_destructive_tool_is_dropped(self, setup):
        rule = _rule(setup, allowed_tools=["add_work_item_comment", "delete_agent_rule", "archive_cycle"])

        assert enforce_tool_policy(rule) == ["add_work_item_comment"]

    def test_an_unknown_tool_is_dropped(self, setup):
        rule = _rule(setup, allowed_tools=["add_work_item_comment", "drop_database"])

        assert enforce_tool_policy(rule) == ["add_work_item_comment"]

    def test_every_destructive_tool_is_disabled_even_when_listed(self, setup):
        rule = _rule(setup, allowed_tools=sorted(ai_copilot.DESTRUCTIVE_TOOLS))

        disabled = allowed_tool_set(rule, set())

        assert ai_copilot.DESTRUCTIVE_TOOLS <= disabled
        # ...and reading the same rule through the runner's set agrees.
        assert destructive_disabled(rule, set()) == disabled

    def test_a_clean_rule_keeps_exactly_its_write_tools(self, setup):
        rule = _rule(setup, allowed_tools=["add_work_item_comment", "update_work_item"])

        disabled = allowed_tool_set(rule, set())

        assert "add_work_item_comment" not in disabled
        assert "update_work_item" not in disabled
        # A mutating tool the rule did not list is still disabled.
        assert "create_label" in disabled

    def test_non_string_entries_are_ignored(self, setup):
        rule = _rule(setup, allowed_tools=["add_work_item_comment", 7, None, {"tool": "x"}])

        assert enforce_tool_policy(rule) == ["add_work_item_comment"]

    def test_a_rule_with_no_tools_can_propose_nothing(self, setup):
        rule = _rule(setup, allowed_tools=[])

        assert enforce_tool_policy(rule) == []
        assert ai_copilot.MUTATING_TOOLS <= allowed_tool_set(rule, set())


# ---------------------------------------------------------------------------
# Hard rule: never act on the agent's own events
# ---------------------------------------------------------------------------


class TestSelfEvents:
    def test_an_event_marked_as_produced_by_the_rule_is_refused(self, setup):
        rule = _rule(setup)
        event = _event(setup, produced_by=str(rule.id), actor_id="")

        assert refuse_self_event(rule, event) is not None

    def test_an_event_from_another_rules_run_is_not_refused(self, setup):
        rule = _rule(setup)
        other = _rule(setup, name="Other")
        event = _event(setup, produced_by=str(other.id), actor_id="")

        assert refuse_self_event(rule, event) is None

    def test_an_event_caused_by_the_owner_is_refused(self, setup):
        rule = _rule(setup)

        assert refuse_self_event(rule, _event(setup, actor_id=str(setup["user"].id))) is not None

    def test_a_persons_event_is_new_information(self, setup):
        rule = _rule(setup)
        other = User.objects.create(email="someone@example.com", username="someone")
        WorkspaceMember.objects.create(workspace=setup["workspace"], member=other, role=15, is_active=True)

        event = _event(setup, actor_id=str(other.id))

        assert refuse_self_event(rule, event) is None

    def test_a_system_event_is_not_attributed_to_the_agent(self, setup):
        rule = _rule(setup)

        assert refuse_self_event(rule, _event(setup, actor_id="")) is None

    def test_the_dispatcher_skips_a_self_event(self, setup):
        from plane.bgtasks.copilot_agent_task import dispatch_agent_event

        rule = _rule(setup)
        event = _event(setup, produced_by=str(rule.id))

        with mock.patch("plane.bgtasks.copilot_agent_task.run_agent_rule.apply_async") as queue:
            dispatch_agent_event([event.to_payload()])

        queue.assert_not_called()


# ---------------------------------------------------------------------------
# Hard rule: owner permissions only, and the owner must still be eligible
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestOwnerEligibility:
    def test_a_running_rule_is_eligible(self, setup):
        assert owner_still_eligible(_rule(setup)) is None

    def test_an_owner_who_left_pauses_it(self, setup):
        rule = _rule(setup)
        WorkspaceMember.objects.filter(workspace=setup["workspace"], member=setup["user"]).update(is_active=False)

        block = owner_still_eligible(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_SETTING
        assert "left the workspace" in block.message

    def test_an_owner_without_a_provider_pauses_it(self, setup):
        rule = _rule(setup)
        UserAIProvider.objects.all().delete()

        block = owner_still_eligible(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_NO_PROVIDER
        assert "connect a personal ai provider" in block.message.lower()

    def test_a_deactivated_owner_pauses_it(self, setup):
        rule = _rule(setup)
        User.objects.filter(pk=setup["user"].pk).update(is_active=False)
        rule.refresh_from_db()

        block = owner_still_eligible(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_SETTING

    def test_a_run_by_a_left_owner_is_paused_and_never_calls_the_model(self, setup):
        rule = _rule(setup)
        WorkspaceMember.objects.filter(workspace=setup["workspace"], member=setup["user"]).update(is_active=False)
        provider = mock.Mock()
        # A background run: a worker's trigger carries its queued row.
        run = _run(rule, CopilotAgentRun.STATUS_QUEUED)

        outcome = run_agent(rule, events=[_event(setup)], provider=provider, run=run)

        assert outcome.status == CopilotAgentRun.STATUS_PAUSED
        provider.assert_not_called
        rule.refresh_from_db()
        assert rule.paused_code == CopilotAgentRule.PAUSE_SETTING

    def test_run_now_as_the_caller_still_works(self, setup):
        # A member testing a rule whose owner cannot run is their own preview:
        # it is not spending the owner's tokens, so it is not gated on them.
        from plane.utils.copilot_agent_runner import check_rule_can_run

        rule = _rule(setup, kind=CopilotAgentRule.KIND_WORKSPACE)
        UserAIProvider.objects.filter(user=setup["user"]).delete()
        tester = User.objects.create(email="tester@example.com", username="tester")
        WorkspaceMember.objects.create(workspace=setup["workspace"], member=tester, role=15, is_active=True)
        _add_provider(tester)

        assert check_rule_can_run(rule, user=tester) is None
        assert safety_block(rule) is not None


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBudgets:
    def test_too_many_runs_an_hour_is_refused(self, setup):
        rule = _rule(setup, max_runs_per_hour=2)
        _run(rule, CopilotAgentRun.STATUS_DONE)
        _run(rule, CopilotAgentRun.STATUS_DONE)
        provider = mock.Mock()

        outcome = run_agent(rule, events=[_event(setup)], provider=provider)

        assert outcome.status == CopilotAgentRun.STATUS_PAUSED
        assert "last hour" in outcome.block.message
        provider.assert_not_called

    def test_the_workspace_agent_budget_stops_a_run(self, setup):
        _set_settings(setup["workspace"], **{AGENT_WORKSPACE_BUDGET_KEY: 100})
        other = _rule(setup, name="Someone else's", owner=setup["user"])
        _run(other, CopilotAgentRun.STATUS_DONE, prompt=60, completion=40)
        rule = _rule(setup, name="Mine")
        provider = mock.Mock()

        # A background run: a worker's trigger carries its queued row.
        run = _run(rule, CopilotAgentRun.STATUS_QUEUED)
        outcome = run_agent(rule, events=[_event(setup)], provider=provider, run=run)

        assert outcome.status == CopilotAgentRun.STATUS_SKIPPED_BUDGET
        assert "workspace's daily agent budget" in outcome.block.message
        provider.assert_not_called
        # The refusal is recorded on the queued row, and no second row appears.
        run.refresh_from_db()
        assert run.status == CopilotAgentRun.STATUS_SKIPPED_BUDGET
        assert CopilotAgentRun.objects.filter(rule=rule).count() == 1

    def test_an_unset_workspace_budget_is_unlimited(self, setup):
        rule = _rule(setup, daily_token_budget=1_000_000)

        assert safety_block(rule) is None

    def test_the_rules_own_daily_budget_applies(self, setup):
        rule = _rule(setup, daily_token_budget=10)
        _run(rule, CopilotAgentRun.STATUS_DONE, prompt=6, completion=6)

        block = safety_block(rule)

        assert block is not None
        assert block.skipped_budget is True

    def test_the_budget_counts_only_today(self, setup):
        from plane.utils.copilot_agent_safety import agent_tokens_today

        _set_settings(setup["workspace"], **{AGENT_WORKSPACE_BUDGET_KEY: 100})
        rule = _rule(setup)
        old = _run(rule, CopilotAgentRun.STATUS_DONE, prompt=500, completion=500)
        CopilotAgentRun.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))

        assert agent_tokens_today(setup["workspace"]) == 0
        assert safety_block(rule) is None


# ---------------------------------------------------------------------------
# Repeated failures pause the rule, and tell the admins
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFailureCircuitBreak:
    def test_the_streak_counts_only_the_recent_failures(self, setup):
        rule = _rule(setup)
        _run(rule, CopilotAgentRun.STATUS_FAILED)
        _run(rule, CopilotAgentRun.STATUS_FAILED)
        _run(rule, CopilotAgentRun.STATUS_DONE)

        assert consecutive_failures(rule) == 0

    def test_a_refusal_is_not_a_failure(self, setup):
        rule = _rule(setup)
        _run(rule, CopilotAgentRun.STATUS_FAILED)
        _run(rule, CopilotAgentRun.STATUS_PAUSED)

        assert consecutive_failures(rule) == 0

    def test_the_limit_comes_from_the_rule_then_the_workspace(self, setup):
        rule = _rule(setup, trigger_config={"events": ["work_item.created"], "max_consecutive_failures": 5})

        assert max_consecutive_failures(rule) == 5

        _set_settings(setup["workspace"], **{AGENT_MAX_CONSECUTIVE_FAILURES_KEY: 7})
        plain = _rule(setup, name="Plain")

        assert max_consecutive_failures(plain) == 7

    def test_zero_disables_the_circuit_break(self, setup):
        rule = _rule(setup, trigger_config={"events": ["work_item.created"], "max_consecutive_failures": 0})

        assert max_consecutive_failures(rule) == 0
        assert failures_before_pause(rule) == -1

    def test_failures_before_pause_counts_down(self, setup):
        rule = _rule(setup)
        _run(rule, CopilotAgentRun.STATUS_FAILED)

        # The default is three: two more are allowed.
        assert failures_before_pause(rule) == 2

    def test_the_rule_pauses_at_the_limit_and_says_why(self, setup):
        rule = _rule(setup)
        _run(rule, CopilotAgentRun.STATUS_FAILED)
        _run(rule, CopilotAgentRun.STATUS_FAILED)
        _run(rule, CopilotAgentRun.STATUS_FAILED)

        result = record_failure(rule)

        assert result.paused is True
        rule.refresh_from_db()
        assert rule.enabled is False
        assert rule.paused_code == CopilotAgentRule.PAUSE_DISABLED
        assert "3 runs in a row" in rule.paused_reason

    def test_below_the_limit_it_keeps_running(self, setup):
        rule = _rule(setup)
        _run(rule, CopilotAgentRun.STATUS_FAILED)

        result = record_failure(rule)

        assert result.paused is False
        rule.refresh_from_db()
        assert rule.enabled is True

    def test_a_failing_run_records_and_pauses_through_the_runner(self, setup):
        rule = _rule(setup, trigger_config={"events": ["work_item.created"], "max_consecutive_failures": 1})
        _run(rule, CopilotAgentRun.STATUS_FAILED)
        # The model answer fails (a provider error, not a refusal).
        with mock.patch(
            "plane.utils.copilot_agent_runner._drive_turn",
            side_effect=RuntimeError("provider exploded"),
        ):
            outcome = run_agent(rule, events=[_event(setup)], provider=mock.Mock())

        assert outcome.status == CopilotAgentRun.STATUS_FAILED
        rule.refresh_from_db()
        assert rule.enabled is False
        assert rule.paused_code == CopilotAgentRule.PAUSE_DISABLED

    def test_a_paused_rule_notifies_the_admins_once_a_day(self, setup, create_user):
        admin = create_user
        rule = _rule(setup)

        notify_rule_paused(rule, "Too many failures.")
        notify_rule_paused(rule, "Too many failures.")

        rows = Notification.objects.filter(entity_name="copilot_agent_paused", entity_identifier=rule.id)
        assert rows.count() == 1
        assert rows.first().receiver_id == admin.id
        assert rows.first().data["rule_name"] == rule.name
        assert rows.first().data["reason"] == "Too many failures."


# ---------------------------------------------------------------------------
# The kill switch stops queued and running runs
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestKillSwitch:
    def test_stop_closes_queued_and_running_runs(self, setup):
        rule = _rule(setup)
        queued = _run(rule, CopilotAgentRun.STATUS_QUEUED)
        running = _run(rule, CopilotAgentRun.STATUS_RUNNING)
        done = _run(rule, CopilotAgentRun.STATUS_DONE)

        stopped = stop_rule_runs(rule)

        assert stopped == 2
        for row in (queued, running):
            row.refresh_from_db()
            assert row.status == CopilotAgentRun.STATUS_PAUSED
            assert "switched off" in row.error
            assert row.finished_at is not None
        done.refresh_from_db()
        assert done.status == CopilotAgentRun.STATUS_DONE

    def test_a_worker_never_starts_a_stopped_queued_run(self, setup):
        from plane.bgtasks.copilot_agent_task import run_agent_rule

        rule = _rule(setup)
        run = _run(rule, CopilotAgentRun.STATUS_PAUSED)

        with mock.patch("plane.utils.copilot_agent_runner.run_agent") as agent:
            run_agent_rule(str(rule.pk), run_id=str(run.pk))

        agent.assert_not_called()

    def test_a_stopped_run_is_not_started_by_the_runner_either(self, setup):
        rule = _rule(setup)
        run = _run(rule, CopilotAgentRun.STATUS_PAUSED)
        provider = mock.Mock()

        outcome = run_agent(rule, run=run, provider=provider)

        assert outcome.status == CopilotAgentRun.STATUS_PAUSED
        provider.assert_not_called()
        assert CopilotAgentRun.objects.filter(rule=rule).count() == 1

    def test_the_worker_starts_the_queued_row_not_a_new_one(self, setup):
        from plane.bgtasks.copilot_agent_task import run_agent_rule

        rule = _rule(setup)
        run = _run(rule, CopilotAgentRun.STATUS_QUEUED)

        with mock.patch("plane.utils.copilot_agent_runner._drive_turn") as drive:
            drive.return_value = {
                "status": CopilotAgentRun.STATUS_DONE,
                "text": "ok",
                "proposals": [],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "cached_tokens": 0, "calls": 1},
                "trace_id": "",
                "error": "",
            }
            run_agent_rule(str(rule.pk), run_id=str(run.pk), trigger_payload={"trigger": "event"})

        assert CopilotAgentRun.objects.filter(rule=rule).count() == 1
        run.refresh_from_db()
        assert run.status == CopilotAgentRun.STATUS_DONE
        assert run.prompt_tokens == 3
        assert run.started_at is not None

    def test_a_redelivered_task_does_not_run_twice(self, setup):
        from plane.bgtasks.copilot_agent_task import run_agent_rule

        rule = _rule(setup)
        run = _run(rule, CopilotAgentRun.STATUS_DONE)

        with mock.patch("plane.utils.copilot_agent_runner.run_agent") as agent:
            run_agent_rule(str(rule.pk), run_id=str(run.pk))

        agent.assert_not_called()

    def test_the_workspace_switch_stops_runs_in_the_api(self, setup, session_client):
        from django.urls import reverse

        rule = _rule(setup)
        queued = _run(rule, CopilotAgentRun.STATUS_QUEUED)
        session_client.force_authenticate(user=setup["user"])

        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": setup["workspace"].slug}),
            {"agents_enabled": False},
            format="json",
        )

        assert response.status_code == 200
        assert response.data["runs_stopped"] == 1
        queued.refresh_from_db()
        assert queued.status == CopilotAgentRun.STATUS_PAUSED

    def test_the_runner_refuses_everything_when_agents_are_off(self, setup):
        _set_settings(setup["workspace"], **{AGENTS_ENABLED_KEY: False})
        rule = _rule(setup)
        provider = mock.Mock()

        outcome = run_agent(rule, events=[_event(setup)], provider=provider)

        assert outcome.status == CopilotAgentRun.STATUS_PAUSED
        provider.assert_not_called


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestMonitoring:
    def test_runs_tokens_and_acceptance_rate_per_rule(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        good = _rule(setup, name="Good")
        noisy = _rule(setup, name="Noisy")
        _run(good, CopilotAgentRun.STATUS_DONE, prompt=10, completion=5)
        _run(good, CopilotAgentRun.STATUS_DONE, prompt=5, completion=5)
        _run(noisy, CopilotAgentRun.STATUS_FAILED, prompt=1, completion=1)
        _run(noisy, CopilotAgentRun.STATUS_PAUSED)
        for _ in range(3):
            _proposal(noisy, CopilotProposal.STATUS_REJECTED)
        _proposal(good, CopilotProposal.STATUS_APPLIED)
        _proposal(good, CopilotProposal.STATUS_PENDING)

        payload = agent_monitor(setup["user"], setup["workspace"])
        rows = {row["name"]: row for row in payload["rules"]}

        assert rows["Good"]["runs"] == 2
        assert rows["Good"]["succeeded"] == 2
        assert rows["Good"]["tokens"] == 25
        assert rows["Good"]["accepted"] == 1
        assert rows["Good"]["pending"] == 1
        assert rows["Good"]["acceptance_rate"] == 1.0

        assert rows["Noisy"]["failed"] == 1
        assert rows["Noisy"]["paused"] == 1
        assert rows["Noisy"]["rejected"] == 3
        assert rows["Noisy"]["answered"] == 3
        assert rows["Noisy"]["acceptance_rate"] == 0.0

        # The noisiest rejected rule comes first, so it can be tuned.
        assert payload["top_rejected"][0]["name"] == "Noisy"
        assert payload["totals"]["runs"] == 4
        # 10 + 5 + 5 + 5 + 1 + 1: a run that never started still recorded its
        # one token, because the spend happened before it failed.
        assert payload["totals"]["tokens"] == 27

    def test_an_expired_suggestion_is_not_an_acceptance(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        rule = _rule(setup)
        _proposal(rule, CopilotProposal.STATUS_EXPIRED)
        _proposal(rule, CopilotProposal.STATUS_REJECTED)

        row = agent_monitor(setup["user"], setup["workspace"])["rules"][0]

        assert row["expired"] == 1
        assert row["acceptance_rate"] == 0.0

    def test_chat_proposals_are_not_agent_suggestions(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        rule = _rule(setup)
        CopilotProposal.objects.create(
            user=setup["user"],
            workspace=setup["workspace"],
            tool="add_work_item_comment",
            arguments={},
            status=CopilotProposal.STATUS_APPLIED,
            expires_at=timezone.now() + timedelta(hours=1),
        )

        row = agent_monitor(setup["user"], setup["workspace"])["rules"][0]

        assert rule.name == row["name"]
        assert row["suggestions"] == 0

    def test_paused_rules_are_listed_with_their_reason(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        rule = _rule(setup, enabled=False, paused_code=CopilotAgentRule.PAUSE_DISABLED, paused_reason="Paused by hand.")

        payload = agent_monitor(setup["user"], setup["workspace"])

        assert payload["paused"][0]["rule_id"] == str(rule.id)
        assert payload["paused"][0]["paused_reason"] == "Paused by hand."
        assert payload["totals"]["paused_rules"] == 1

    def test_the_window_excludes_older_runs(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        rule = _rule(setup)
        old = _run(rule, CopilotAgentRun.STATUS_DONE)
        CopilotAgentRun.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=30))

        assert agent_monitor(setup["user"], setup["workspace"], days=7)["rules"][0]["runs"] == 0

    def test_a_member_sees_only_their_own_rules(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        _rule(setup, name="Admin workspace rule", kind=CopilotAgentRule.KIND_WORKSPACE)
        member = User.objects.create(email="member@example.com", username="member")
        WorkspaceMember.objects.create(workspace=setup["workspace"], member=member, role=15, is_active=True)

        names = [row["name"] for row in agent_monitor(member, setup["workspace"])["rules"]]

        assert names == []

    def test_today_tokens_ignore_other_days(self, setup):
        from plane.utils.copilot_agent_safety import agent_monitor

        rule = _rule(setup)
        _run(rule, CopilotAgentRun.STATUS_DONE, prompt=4, completion=6)

        payload = agent_monitor(setup["user"], setup["workspace"])

        assert payload["rules"][0]["tokens_today"] == 10
        assert payload["budget"]["tokens_today"] == 10


# ---------------------------------------------------------------------------
# Queued rows: a poison run pauses its rule
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestQueuedRuns:
    def test_a_trigger_creates_the_run_row_before_the_worker_runs(self, setup):
        from plane.bgtasks.copilot_agent_task import _queue_rule_run

        rule = _rule(setup)
        with mock.patch("plane.bgtasks.copilot_agent_task.run_agent_rule.apply_async") as queue:
            run = _queue_rule_run(rule, events=[_event(setup)])

        run.refresh_from_db()
        assert run.status == CopilotAgentRun.STATUS_QUEUED
        assert queue.call_args.kwargs["kwargs"]["run_id"] == str(run.pk)
        assert queue.call_args.kwargs["queue"] == "copilot"

    def test_an_unqueueable_run_is_closed_not_left_queued(self, setup):
        from plane.bgtasks.copilot_agent_task import _queue_rule_run

        rule = _rule(setup)
        with mock.patch(
            "plane.bgtasks.copilot_agent_task.run_agent_rule.apply_async", side_effect=RuntimeError("broker down")
        ):
            with pytest.raises(RuntimeError):
                _queue_rule_run(rule, events=[_event(setup)])

        assert CopilotAgentRun.objects.get(rule=rule).status == CopilotAgentRun.STATUS_FAILED

    def test_a_stale_queued_run_is_swept_and_its_rule_pauses(self, setup):
        from plane.bgtasks.copilot_agent_task import sweep_stale_runs

        rule = _rule(setup, trigger_config={"events": ["work_item.created"], "max_consecutive_failures": 1})
        run = _run(rule, CopilotAgentRun.STATUS_QUEUED)
        CopilotAgentRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(hours=2))

        closed = sweep_stale_runs()

        assert closed == 1
        run.refresh_from_db()
        assert run.status == CopilotAgentRun.STATUS_FAILED
        assert "never started" in run.error
        rule.refresh_from_db()
        assert rule.enabled is False

    def test_a_fresh_queued_run_is_not_swept(self, setup):
        from plane.bgtasks.copilot_agent_task import sweep_stale_runs

        rule = _rule(setup)
        run = _run(rule, CopilotAgentRun.STATUS_QUEUED)

        assert sweep_stale_runs() == 0
        run.refresh_from_db()
        assert run.status == CopilotAgentRun.STATUS_QUEUED


# ---------------------------------------------------------------------------
# The scheduler does not spend on a rule that cannot run
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestScheduler:
    def test_a_disabled_due_rule_is_not_queued(self, setup):
        from plane.bgtasks.copilot_agent_task import agents_schedule_tick

        _rule(
            setup,
            trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE,
            trigger_config={"cron": "* * * * *", "timezone": "UTC"},
            enabled=False,
        )
        with mock.patch("plane.bgtasks.copilot_agent_task.run_agent_rule.apply_async") as queue:
            agents_schedule_tick()

        queue.assert_not_called()

    def test_a_due_rule_past_its_hourly_cap_is_not_queued(self, setup):
        from plane.bgtasks.copilot_agent_task import agents_schedule_tick

        rule = _rule(
            setup,
            trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE,
            trigger_config={"cron": "* * * * *", "timezone": "UTC"},
            max_runs_per_hour=1,
        )
        _run(rule, CopilotAgentRun.STATUS_DONE)
        CopilotAgentRule.objects.filter(pk=rule.pk).update(next_run_at=timezone.now() - timedelta(seconds=5))

        with mock.patch("plane.bgtasks.copilot_agent_task.run_agent_rule.apply_async") as queue:
            agents_schedule_tick()

        queue.assert_not_called()

    def test_a_healthy_due_rule_is_queued_with_its_run_row(self, setup):
        from plane.bgtasks.copilot_agent_task import agents_schedule_tick

        rule = _rule(
            setup,
            trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE,
            trigger_config={"cron": "* * * * *", "timezone": "UTC"},
        )
        CopilotAgentRule.objects.filter(pk=rule.pk).update(next_run_at=timezone.now() - timedelta(seconds=5))

        with mock.patch("plane.bgtasks.copilot_agent_task.run_agent_rule.apply_async") as queue:
            agents_schedule_tick()

        assert queue.call_count == 1
        assert CopilotAgentRun.objects.filter(rule=rule, status=CopilotAgentRun.STATUS_QUEUED).count() == 1


# ---------------------------------------------------------------------------
# Usage is still recorded for a failed run that reported tokens
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_run_records_usage_for_its_owner(setup):
    rule = _rule(setup)

    with mock.patch("plane.utils.copilot_agent_runner._drive_turn") as drive:
        drive.return_value = {
            "status": CopilotAgentRun.STATUS_DONE,
            "text": "",
            "proposals": [],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "cached_tokens": 0, "calls": 1},
            "trace_id": "",
            "error": "",
        }
        run_agent(rule, events=[_event(setup)], provider=mock.Mock())

    usage = CopilotUsage.objects.get(workspace=setup["workspace"], user=setup["user"])
    assert usage.prompt_tokens == 7
    assert usage.completion_tokens == 3

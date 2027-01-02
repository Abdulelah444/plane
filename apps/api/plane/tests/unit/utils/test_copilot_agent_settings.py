# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive settings: built-ins, the three levels, and who may do what (card 52).

The decisions this card locks in:

* An admin's master switch is a kill switch: with agents off, every rule pauses
  with a sentence saying so, whether or not it is enabled.
* A built-in is narrow-able but never widenable: a project admin switches one
  off for their project, a person switches suggest-only agents off for
  themselves, and no level can open what the level above closed.
* Members can be barred from creating personal rules without barring admins.
* Suggested-only agents never get a destructive tool.
* A person paused rule keeps its Pause, and only a Resume lifts it.
* "Run now" acts as the caller, so a test never spends the owner's tokens.
"""

import pytest

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    Project,
    User,
    UserCopilotSettings,
    WorkspaceMember,
)
from plane.utils.copilot import DESTRUCTIVE_TOOLS
from plane.utils.copilot_agent_rules import (
    MEMBERS_RULES_KEY,
    RunBlock,
    apply_pause,
    can_approve_agent_suggestions,
    can_create_personal_rules,
    check_rule_can_run,
    effective_copilot_settings,
    pause_rule,
    resume_rule,
    user_agents_settings,
)
from plane.utils.copilot_agent_runner import AGENTS_ENABLED_KEY, default_allowed_tools, run_agent
from plane.utils.copilot_builtin_agents import (
    BUILTIN_AGENTS,
    BUILTIN_AVAILABILITY_KEY,
    PROJECT_AGENTS_KEY,
    builtin_seed,
    project_agents_enabled,
)
from plane.utils.copilot_trigger_text import describe_cron, describe_event

pytestmark = pytest.mark.unit


def _rule(workspace, owner, **overrides):
    fields = {
        "workspace": workspace,
        "owner": owner,
        "kind": CopilotAgentRule.KIND_PERSONAL,
        "name": "rule",
        "instruction": "do the thing",
        "trigger_type": CopilotAgentRule.TRIGGER_SCHEDULE,
        "trigger_config": {"cron": "0 9 * * 1", "timezone": "UTC"},
        "allowed_tools": ["update_work_item"],
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


@pytest.fixture
def project_for_seed(db, workspace):
    """A project a seeded built-in can target (not shadowed by pytest's own
    ``project`` fixture, which is a *directory* path)."""
    return _project(workspace)


def _project(workspace, **ai_settings):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"P{Project.objects.count() + 1}",
        workspace=workspace,
    )
    if ai_settings:
        project.ai_settings = ai_settings
        project.save(update_fields=["ai_settings"])
    return project


# ---------------------------------------------------------------------------
# The built-in catalogue
# ---------------------------------------------------------------------------


class TestBuiltinCatalogue:
    def test_no_builtin_can_propose_a_destructive_tool(self):
        for key in BUILTIN_AGENTS:
            tools = builtin_seed(key)["allowed_tools"]
            assert not set(tools) & set(DESTRUCTIVE_TOOLS), key

    def test_a_seed_is_a_complete_rule(self):
        seed = builtin_seed("weekly_digest")

        assert seed["builtin_key"] == "weekly_digest"
        assert seed["trigger_type"] == CopilotAgentRule.TRIGGER_SCHEDULE
        assert seed["instruction"]
        assert seed["enabled"] is True

    def test_a_seed_for_a_project_only_fires_there(self, project_for_seed):
        seed = builtin_seed("stale_work", project=project_for_seed)

        assert seed["trigger_config"]["filters"]["project_id"]

    def test_stale_days_lands_in_the_instruction(self):
        seed = builtin_seed("stale_work", options={"stale_days": 21})

        assert "21 days" in seed["instruction"]
        assert "{stale_days}" not in seed["instruction"]

    def test_a_bad_stale_days_falls_back_to_a_sentence_that_reads(self):
        # A malformed preference must not produce "not moved in  days".
        seed = builtin_seed("stale_work", options={"stale_days": "lots"})

        assert "7 days" in seed["instruction"]

    def test_a_seeded_rule_remembers_the_chosen_stale_days(self):
        # Stored beside the trigger so the rule's card can show the choice, and
        # the instruction still carries it.
        seed = builtin_seed("stale_work", options={"stale_days": 3})

        assert seed["trigger_config"]["options"] == {"stale_days": 3}
        assert "3 days" in seed["instruction"]

    @pytest.mark.parametrize("raw", ["lots", 0, 366, 4.5, True, None])
    def test_a_seeded_rule_drops_a_nonsense_stale_days(self, raw):
        # Nothing malformed is ever stored as if the person had chosen it.
        seed = builtin_seed("stale_work", options={"stale_days": raw})

        assert "options" not in seed["trigger_config"]
        assert "7 days" in seed["instruction"]

    def test_a_seeded_rule_keeps_only_the_choices_its_agent_offers(self):
        seed = builtin_seed("stale_work", options={"stale_days": 5, "digest_frequency": "daily"})

        # Stale work takes days, not a digest frequency.
        assert seed["trigger_config"]["options"] == {"stale_days": 5}
        assert "5 days" in seed["instruction"]

    def test_a_saved_seeded_rule_carries_its_days_on_the_card(self, workspace, create_user, project_for_seed):
        # The whole path: seed → rule row → what the card's serializer reports.
        seed = builtin_seed("stale_work", project=project_for_seed, options={"stale_days": 4})
        rule = CopilotAgentRule.objects.create(
            workspace=workspace,
            owner=create_user,
            kind=CopilotAgentRule.KIND_PERSONAL,
            project=project_for_seed,
            **seed,
        )
        from plane.app.serializers import CopilotAgentRuleSerializer

        data = CopilotAgentRuleSerializer(rule, context={"workspace": workspace}).data

        assert "4 days" in rule.instruction
        assert data["preferences"] == {"stale_days": 4}

    def test_a_plain_rule_reports_no_builtin_preferences(self, workspace, create_user):
        from plane.app.serializers import CopilotAgentRuleSerializer

        rule = _rule(workspace, create_user)
        data = CopilotAgentRuleSerializer(rule, context={"workspace": workspace}).data

        assert data["preferences"] == {}

    def test_default_tools_are_the_mutating_set_minus_destructive(self):
        tools = default_allowed_tools(None)

        assert tools
        assert not set(tools) & set(DESTRUCTIVE_TOOLS)

    def test_a_seed_runs_in_the_owners_timezone(self):
        assert builtin_seed("weekly_digest")["trigger_config"]["timezone"] == "UTC"
        assert builtin_seed("weekly_digest", timezone="Europe/Berlin")["trigger_config"]["timezone"] == "Europe/Berlin"

    def test_an_unknown_builtin_seeds_nothing(self):
        assert builtin_seed("nope") == {}


# ---------------------------------------------------------------------------
# The kill switch
# ---------------------------------------------------------------------------


class TestKillSwitch:
    def test_agents_off_pauses_every_rule_with_a_reason(self, workspace, create_user):
        workspace.ai_settings = {AGENTS_ENABLED_KEY: False}
        workspace.save(update_fields=["ai_settings"])
        rule = _rule(workspace, create_user)

        block = check_rule_can_run(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_SETTING
        assert block.kind == "config"

    def test_my_agents_off_pauses_my_rules_with_a_reason(self, workspace, create_user):
        UserCopilotSettings.objects.create(user=create_user, agents_enabled=False)
        rule = _rule(workspace, create_user)

        block = check_rule_can_run(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_SETTING
        assert block.kind == "config"
        assert "profile" in block.message

    def test_my_agents_off_does_not_stop_a_workspace_rule(self, workspace, create_user):
        UserCopilotSettings.objects.create(user=create_user, agents_enabled=False)
        rule = _rule(workspace, create_user, kind=CopilotAgentRule.KIND_WORKSPACE)

        block = check_rule_can_run(rule)
        # Whatever else may stop it (here: no provider), the owner's own switch
        # is never what stops a rule that runs for everyone.
        assert block is None or block.code != CopilotAgentRule.PAUSE_SETTING


# ---------------------------------------------------------------------------
# Built-in narrowing
# ---------------------------------------------------------------------------


class TestBuiltinNarrowing:
    def test_unlisted_at_workspace_level_pauses(self, workspace, create_user):
        workspace.ai_settings = {BUILTIN_AVAILABILITY_KEY: ["weekly_digest"]}
        workspace.save(update_fields=["ai_settings"])
        rule = _rule(workspace, create_user, builtin_key="weekly_digest")

        block = check_rule_can_run(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_SETTING

    def test_switched_off_for_a_project_pauses_only_there(self, workspace, create_user):
        visible = _project(workspace)
        hidden = _project(workspace, **{PROJECT_AGENTS_KEY: {"disabled": ["weekly_digest"]}})
        # One live built-in per owner (a database constraint), so the two rules
        # are the same agent placed in two projects in turn.
        rule = _rule(workspace, create_user, builtin_key="weekly_digest", project=visible)
        assert check_rule_can_run(rule).code == CopilotAgentRule.PAUSE_NO_PROVIDER

        rule.project = hidden
        rule.save(update_fields=["project"])
        # The project switched this agent off, and that beats "no provider".
        assert check_rule_can_run(rule).code == CopilotAgentRule.PAUSE_SETTING

    def test_a_project_master_switch_switches_agents_off(self, workspace, create_user):
        project = _project(workspace, **{PROJECT_AGENTS_KEY: {"enabled": False}})

        assert project_agents_enabled(project) is False
        assert project_agents_enabled(_project(workspace)) is True

    def test_a_plain_rule_is_never_blocked_by_the_catalogue(self, workspace, create_user):
        workspace.ai_settings = {BUILTIN_AVAILABILITY_KEY: list(BUILTIN_AGENTS)}
        workspace.save(update_fields=["ai_settings"])
        rule = _rule(workspace, create_user, builtin_key="")

        block = check_rule_can_run(rule)

        # No provider is the reason, not the catalogue: a plain rule has no
        # built-in to be switched off.
        assert block is not None and block.code == CopilotAgentRule.PAUSE_NO_PROVIDER


# ---------------------------------------------------------------------------
# Precedence: the narrowest level wins, and cannot widen
# ---------------------------------------------------------------------------


class TestEffectiveSettings:
    def test_every_level_on_means_the_agents_run(self, workspace, create_user):
        project = _project(workspace)

        effective = effective_copilot_settings(create_user, workspace, project)

        assert effective["workspace"]["agents_enabled"] is True
        assert effective["personal"]["suggest_only_agents"] is True
        assert all(agent["enabled"] for agent in effective["agents"])

    def test_a_person_cannot_widen_past_the_workspace(self, workspace, create_user):
        workspace.ai_settings = {AGENTS_ENABLED_KEY: False}
        workspace.save(update_fields=["ai_settings"])

        effective = effective_copilot_settings(create_user, workspace)

        assert all(agent["enabled"] is False for agent in effective["agents"])

    def test_a_project_cannot_widen_past_the_workspace(self, workspace, create_user):
        workspace.ai_settings = {BUILTIN_AVAILABILITY_KEY: ["weekly_digest"]}
        workspace.save(update_fields=["ai_settings"])
        project = _project(workspace)  # nothing switched off here

        effective = effective_copilot_settings(create_user, workspace, project)

        digest = next(agent for agent in effective["agents"] if agent["key"] == "weekly_digest")
        assert effective["workspace"]["agents_enabled"] is True
        assert digest["workspace_enabled"] is False
        assert digest["enabled"] is False

    def test_a_person_can_narrow_for_themselves_only(self, workspace, create_user):
        UserCopilotSettings.objects.create(user=create_user, agents_enabled=False)

        mine = effective_copilot_settings(create_user, workspace)

        assert mine["personal"]["suggest_only_agents"] is False
        assert all(agent["enabled"] is False for agent in mine["agents"])
        # Their own switch never changes what the workspace allows.
        assert mine["workspace"]["agents_enabled"] is True

    def test_the_approval_policy_is_reported(self, workspace, create_user):
        effective = effective_copilot_settings(create_user, workspace)

        assert effective["workspace"]["approval_policy"] == "admins_only"
        assert effective["permissions"]["can_manage_workspace_agents"] is True

    def test_project_management_is_the_project_admins_call(self, workspace, create_user):
        project = _project(workspace)

        item = effective_copilot_settings(create_user, workspace, project, can_manage_project_agents=False)

        assert item["permissions"]["can_manage_project_agents"] is False
        assert item["project"]["project_id"] == str(project.id)


# ---------------------------------------------------------------------------
# Who may create personal rules
# ---------------------------------------------------------------------------


class TestPersonalRulePermission:
    def test_members_may_by_default(self, workspace, create_user):
        # ``create_user`` is a member of the fixture workspace.
        assert can_create_personal_rules(create_user, workspace) is True

    def test_an_admin_can_bar_members_without_barring_admins(self, workspace):
        admin = User.objects.create(email="admin@example.com", username="admin-user")
        member = User.objects.create(email="member@example.com", username="member-user")
        for user, role in ((admin, 20), (member, 15)):
            WorkspaceMember.objects.create(workspace=workspace, member=user, role=role, is_active=True)
        workspace.ai_settings = {MEMBERS_RULES_KEY: False}
        workspace.save(update_fields=["ai_settings"])

        assert can_create_personal_rules(member, workspace) is False
        # The admins keep it: a block that also stopped admins would lock the
        # setting behind itself.
        assert can_create_personal_rules(admin, workspace) is True


# ---------------------------------------------------------------------------
# The approval policy is per level, not global
# ---------------------------------------------------------------------------


class TestApprovalPolicyLevels:
    def test_a_barred_member_still_cannot_approve_under_admins_only(self, workspace):
        member = User.objects.create(email="x@example.com", username="x-user")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)

        assert can_approve_agent_suggestions(member, workspace) is False


# ---------------------------------------------------------------------------
# Pause and resume
# ---------------------------------------------------------------------------


class TestPauseResume:
    def test_pausing_records_that_a_person_did_it(self, workspace, create_user):
        rule = _rule(workspace, create_user)

        pause_rule(rule, "Paused by hand.")

        rule.refresh_from_db()
        assert rule.enabled is False
        assert rule.paused_code == CopilotAgentRule.PAUSE_DISABLED
        assert rule.paused_reason == "Paused by hand."

    def test_a_pause_survives_a_transient_check(self, workspace, create_user):
        rule = _rule(workspace, create_user, enabled=False, paused_code="disabled", paused_reason="Paused by hand.")

        apply_pause(rule, None)

        rule.refresh_from_db()
        assert rule.paused_code == CopilotAgentRule.PAUSE_DISABLED
        assert rule.paused_reason == "Paused by hand."

    def test_resume_clears_the_pause_and_keeps_the_rule_off_until_then(self, workspace, create_user):
        rule = _rule(workspace, create_user, enabled=False, paused_code="disabled", paused_reason="Paused by hand.")

        resume_rule(rule, create_user)

        rule.refresh_from_db()
        assert rule.enabled is True
        # No provider: the live reason replaces the manual one.
        assert rule.paused_code == CopilotAgentRule.PAUSE_NO_PROVIDER

    def test_a_config_block_is_not_cleared_by_a_transient_check(self, workspace, create_user):
        rule = _rule(workspace, create_user)
        apply_pause(rule, RunBlock(CopilotAgentRule.PAUSE_NO_PROVIDER, "Connect a provider.", kind="config"))

        rule.refresh_from_db()
        assert rule.paused_code == CopilotAgentRule.PAUSE_NO_PROVIDER


# ---------------------------------------------------------------------------
# "Run now" acts as the caller
# ---------------------------------------------------------------------------


class TestRunNowActor:
    def test_a_run_records_the_actor_not_the_owner(self, workspace, create_user):
        caller = User.objects.create(email="caller@example.com", username="caller-user")
        rule = _rule(workspace, create_user)

        outcome = run_agent(rule, events=[], trigger_payload={"trigger": "run_now"}, actor=caller)

        # Without a provider for the caller the run is paused — as the caller,
        # never as the owner (whose tokens a test must not spend).
        assert outcome.status == CopilotAgentRun.STATUS_PAUSED
        assert outcome.block is not None
        assert outcome.block.code == CopilotAgentRule.PAUSE_NO_PROVIDER
        assert CopilotProposal.objects.count() == 0


# ---------------------------------------------------------------------------
# Personal settings
# ---------------------------------------------------------------------------


class TestPersonalSettings:
    def test_defaults_are_on_inbox_and_no_time(self, create_user):
        settings_ = user_agents_settings(create_user)

        assert settings_ == {"suggest_only_agents": True, "digest_time": "", "digest_delivery": "inbox"}

    def test_the_stored_row_wins(self, create_user):
        UserCopilotSettings.objects.create(user=create_user, agents_enabled=False, digest_time="08:30")

        settings_ = user_agents_settings(create_user)

        assert settings_["suggest_only_agents"] is False
        assert settings_["digest_time"] == "08:30"


# ---------------------------------------------------------------------------
# Plain trigger text
# ---------------------------------------------------------------------------


class TestTriggerText:
    def test_a_weekday_schedule_reads_as_a_sentence(self):
        assert describe_cron("0 9 * * 1") == "Every Monday at 09:00 (UTC)"

    def test_a_daily_schedule_names_its_timezone(self):
        assert describe_cron("30 7 * * *", "Europe/Berlin") == "Every day at 07:30 (Europe/Berlin)"

    def test_an_unusual_cron_is_shown_as_is(self):
        assert describe_cron("*/15 * * * *") == "*/15 * * * *"

    def test_events_read_as_clauses(self):
        assert describe_event("work_item.created") == "a work item is created"

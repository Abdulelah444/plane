# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Pure helpers behind proactive agents: tool and trigger validation, the
approval policy, pause bookkeeping and the model's own guarantees.

These run without an HTTP request, so a regression in the rules a run depends
on (destructive tools refused, an unknown cron or timezone rejected, a pause
cleared only for the real no-provider case) fails here, not at run time.
"""

import pytest

from plane.db.models import CopilotAgentRule, CopilotAgentRun, Project
from plane.utils.copilot import DESTRUCTIVE_TOOLS, MUTATING_TOOLS
from plane.utils.copilot_agent_rules import (
    ALLOWED_AGENT_TOOLS,
    APPROVAL_ADMINS_AND_MEMBERS,
    APPROVAL_ADMINS_ONLY,
    DEFAULT_APPROVAL_POLICY,
    EVENT_TYPES,
    RunBlock,
    apply_pause,
    approval_policy,
    check_rule_can_run,
    owner_provider,
    provider_label,
    sanitize_allowed_tools,
    validate_allowed_tools,
    validate_trigger,
)


@pytest.mark.unit
class TestToolValidation:
    def test_write_tools_are_accepted(self):
        write_tools = sorted(MUTATING_TOOLS - DESTRUCTIVE_TOOLS)[:2]
        tools, error = validate_allowed_tools(write_tools)

        assert error is None
        assert tools == write_tools

    def test_duplicates_are_collapsed(self):
        tool = sorted(ALLOWED_AGENT_TOOLS)[0]
        tools, error = validate_allowed_tools([tool, tool])

        assert error is None
        assert tools == [tool]

    @pytest.mark.parametrize("name", sorted(DESTRUCTIVE_TOOLS)[:3])
    def test_destructive_tools_are_never_allowed(self, name):
        tools, error = validate_allowed_tools([name])

        assert error is not None
        assert tools == []

    def test_unknown_tool_is_rejected(self):
        tools, error = validate_allowed_tools(["not_a_tool"])

        assert error is not None

    def test_non_list_is_rejected(self):
        _tools, error = validate_allowed_tools("update_work_item")

        assert error is not None

    def test_none_means_no_tools(self):
        assert validate_allowed_tools(None) == ([], None)
        assert sanitize_allowed_tools(None) == []


@pytest.mark.unit
class TestTriggerValidation:
    def test_schedule_is_normalised(self):
        config, error = validate_trigger("schedule", {"cron": "0   9 * * 1", "timezone": "Europe/Berlin"})

        assert error is None
        assert config["cron"] == "0 9 * * 1"
        assert config["timezone"] == "Europe/Berlin"

    def test_schedule_defaults_to_utc(self):
        config, error = validate_trigger("schedule", {"cron": "*/5 * * * *"})

        assert error is None
        assert config["timezone"] == "UTC"

    @pytest.mark.parametrize(
        "config",
        [
            {},
            {"cron": "every day"},
            {"cron": "0 9 * * 1", "timezone": "Mars/Olympus"},
        ],
    )
    def test_bad_schedules_are_rejected(self, config):
        _config, error = validate_trigger("schedule", config)

        assert error is not None

    def test_event_needs_a_known_event(self):
        config, error = validate_trigger("event", {"events": [EVENT_TYPES[0]]})

        assert error is None
        assert config["events"] == [EVENT_TYPES[0]]

        _config, error = validate_trigger("event", {"events": ["nope"]})
        assert error is not None

        _config, error = validate_trigger("event", {"events": []})
        assert error is not None

    def test_unknown_trigger_type_is_rejected(self):
        _config, error = validate_trigger("webhook", {"cron": "0 9 * * 1"})

        assert error is not None


@pytest.mark.unit
@pytest.mark.django_db
class TestApprovalPolicy:
    def test_default_is_admins_only(self, workspace):
        assert approval_policy(workspace) == DEFAULT_APPROVAL_POLICY == APPROVAL_ADMINS_ONLY

    def test_policy_is_read_from_ai_settings(self, workspace):
        workspace.ai_settings = {"agent_approval_policy": APPROVAL_ADMINS_AND_MEMBERS}
        workspace.save(update_fields=["ai_settings"])

        assert approval_policy(workspace) == APPROVAL_ADMINS_AND_MEMBERS

    def test_unknown_policy_falls_back_to_the_safe_default(self, workspace):
        workspace.ai_settings = {"agent_approval_policy": "everyone"}
        workspace.save(update_fields=["ai_settings"])

        assert approval_policy(workspace) == APPROVAL_ADMINS_ONLY


@pytest.mark.unit
@pytest.mark.django_db
class TestPauseBookkeeping:
    def _rule(self, workspace, owner, **fields):
        return CopilotAgentRule.objects.create(
            workspace=workspace,
            owner=owner,
            kind=CopilotAgentRule.KIND_PERSONAL,
            name="rule",
            instruction="x",
            **fields,
        )

    def test_no_provider_pause_is_recorded(self, workspace, create_user):
        rule = self._rule(workspace, create_user)
        block = RunBlock(CopilotAgentRule.PAUSE_NO_PROVIDER, "Connect a personal AI provider to run this agent.")

        apply_pause(rule, block)

        rule.refresh_from_db()
        assert rule.paused_code == CopilotAgentRule.PAUSE_NO_PROVIDER
        assert "provider" in rule.paused_reason.lower()

    def test_transient_block_does_not_pause(self, workspace, create_user):
        rule = self._rule(workspace, create_user)
        apply_pause(rule, RunBlock(CopilotAgentRule.PAUSE_BUDGET, "spent", skipped_budget=True))

        rule.refresh_from_db()
        assert rule.paused_code == ""
        assert rule.paused_reason == ""

    def test_a_cleared_block_clears_a_stale_pause(self, workspace, create_user):
        rule = self._rule(
            workspace,
            create_user,
            paused_code=CopilotAgentRule.PAUSE_NO_PROVIDER,
            paused_reason="Connect a personal AI provider to run this agent.",
        )

        apply_pause(rule, None)

        rule.refresh_from_db()
        assert rule.paused_code == ""
        assert rule.paused_reason == ""


@pytest.mark.unit
@pytest.mark.django_db
class TestOwnerProvider:
    """A background run resolves on ``agents``, so its owner can pin a cheap
    model to it and keep a strong one for copilot chat."""

    def _provider(self, user, label, model, *, is_default=False, tasks=None):
        from plane.db.models import UserAIProvider
        from plane.license.utils.encryption import encrypt_data

        return UserAIProvider.objects.create(
            user=user,
            label=label,
            kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
            base_url="https://api.openai.com/v1",
            model=model,
            api_key_encrypted=encrypt_data("sk-test-0123456789"),
            is_default=is_default,
            task_overrides=list(tasks or []),
        )

    def _rule(self, workspace, owner):
        return CopilotAgentRule.objects.create(
            workspace=workspace,
            owner=owner,
            kind=CopilotAgentRule.KIND_PERSONAL,
            name="rule",
            instruction="x",
        )

    def test_owner_provider_resolves_with_agents(self, workspace, create_user):
        self._provider(create_user, "Strong", "gpt-4o", is_default=True, tasks=["chat"])
        self._provider(create_user, "Cheap", "gpt-4o-mini", tasks=["agents"])
        rule = self._rule(workspace, create_user)

        provider = owner_provider(rule)

        assert provider is not None
        assert provider.model == "gpt-4o-mini"

    def test_nothing_pinned_to_agents_uses_the_default_and_says_so(self, workspace, create_user):
        self._provider(create_user, "OpenAI", "gpt-4o", is_default=True, tasks=["chat"])
        rule = self._rule(workspace, create_user)

        assert owner_provider(rule).model == "gpt-4o"
        # The card's "Uses" row names the account and the model that will run.
        assert provider_label(rule) == "OpenAI · gpt-4o"

    def test_no_provider_means_no_label(self, workspace, create_user):
        rule = self._rule(workspace, create_user)

        assert owner_provider(rule) is None
        assert provider_label(rule) == ""

    def test_owner_without_a_provider_for_agents_is_paused(self, workspace, create_user):
        # Nothing at all: the run refuses on ``agents`` exactly as on ``chat``.
        rule = self._rule(workspace, create_user)

        block = check_rule_can_run(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_NO_PROVIDER


@pytest.mark.unit
@pytest.mark.django_db
class TestModelGuarantees:
    def test_run_total_tokens(self, workspace, create_user):
        rule = CopilotAgentRule.objects.create(workspace=workspace, owner=create_user, name="r", instruction="x")
        run = CopilotAgentRun.objects.create(rule=rule, prompt_tokens=10, completion_tokens=5)

        assert run.total_tokens == 15

    def test_a_builtin_can_only_be_added_once_per_owner(self, workspace, create_user):
        from django.db import IntegrityError, transaction

        CopilotAgentRule.objects.create(
            workspace=workspace, owner=create_user, name="Digest", instruction="x", builtin_key="weekly_digest"
        )
        with pytest.raises(IntegrityError), transaction.atomic():
            CopilotAgentRule.objects.create(
                workspace=workspace, owner=create_user, name="Digest", instruction="x", builtin_key="weekly_digest"
            )

    def test_a_personal_rule_may_span_the_workspace(self, workspace, create_user):
        rule = CopilotAgentRule.objects.create(workspace=workspace, owner=create_user, name="r", instruction="x")

        assert rule.project_id is None
        assert rule.kind == CopilotAgentRule.KIND_PERSONAL

    def test_a_rule_context_keeps_the_project(self, workspace, create_user):
        project = Project.objects.create(name="P", identifier="PRJ1", workspace=workspace)
        rule = CopilotAgentRule.objects.create(
            workspace=workspace, owner=create_user, project=project, name="r", instruction="x"
        )

        assert rule.project_id == project.id

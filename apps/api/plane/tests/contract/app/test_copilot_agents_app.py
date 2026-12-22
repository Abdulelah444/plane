# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: who may see, create, edit and run a rule (card 44).

The decisions this card locks in:

* Admins create, edit and delete workspace rules; members create, edit and
  delete only their own personal rules — and never see anyone else's.
* A personal rule can only target a project its owner can access, and a
  workspace rule whose owner cannot reach the project is refused.
* ``allowed_tools`` is write-tier only: a destructive tool is never accepted.
* Run eligibility: a rule can run while its owner has a personal provider and
  the daily/hourly caps are not spent; otherwise it is blocked with a plain
  sentence, and a no-provider block pauses it.
* The approval policy is a workspace setting ("admins only" by default), and
  only an admin may change it.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotUsage,
    Project,
    ProjectMember,
    User,
    UserAIProvider,
    WorkspaceMember,
)
from plane.utils.copilot_agent_rules import (
    APPROVAL_ADMINS_AND_MEMBERS,
    APPROVAL_ADMINS_ONLY,
    APPROVAL_POLICY_KEY,
    can_approve_agent_suggestions,
    check_rule_can_run,
)

PAYLOAD = {
    "name": "Weekly block report",
    "instruction": "Every Monday, list what is blocked and why.",
    "trigger_type": "schedule",
    "trigger_config": {"cron": "0 9 * * 1", "timezone": "Europe/Berlin"},
    "allowed_tools": ["update_work_item", "add_work_item_comment"],
    "delivery": "inbox",
}


def _add_provider(user, *, key="sk-test-0123456789"):
    return UserAIProvider.objects.create(
        user=user,
        label="Test key",
        kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        api_key_encrypted=_encrypt(key),
        is_default=True,
    )


def _encrypt(value):
    from plane.license.utils.encryption import encrypt_data

    return encrypt_data(value)


def _member(workspace, role=15):
    from uuid import uuid4

    suffix = uuid4().hex[:8]
    member = User.objects.create(email=f"m-{suffix}@example.com", username=f"m{suffix}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    return member


def _project(workspace, members=()):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"PR{Project.objects.count() + 1}",
        workspace=workspace,
    )
    for member in members:
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=20, is_active=True)
    return project


def _rule(workspace, owner, kind=CopilotAgentRule.KIND_PERSONAL, **overrides):
    fields = {
        "name": "rule",
        "instruction": "do the thing",
        "trigger_type": CopilotAgentRule.TRIGGER_SCHEDULE,
        "trigger_config": {"cron": "0 9 * * 1", "timezone": "UTC"},
        "allowed_tools": ["update_work_item"],
        "kind": kind,
        "owner": owner,
        "workspace": workspace,
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


def _url(slug):
    return reverse("copilot-agents", kwargs={"slug": slug})


@pytest.mark.contract
class TestRulesPermissions:
    @pytest.mark.django_db
    def test_admin_creates_workspace_rule(self, session_client, workspace, create_user):
        response = session_client.post(_url(workspace.slug), {**PAYLOAD, "kind": "workspace"}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        rule = CopilotAgentRule.objects.get(pk=response.data["id"])
        assert rule.kind == CopilotAgentRule.KIND_WORKSPACE
        assert rule.owner_id == create_user.id
        # Which controls to show are reported back per caller.
        assert str(response.data["owner"]["id"]) == str(create_user.id)

    @pytest.mark.django_db
    def test_member_cannot_create_workspace_rule(self, session_client, workspace, create_user):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(_url(workspace.slug), {**PAYLOAD, "kind": "workspace"}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert CopilotAgentRule.objects.filter(kind=CopilotAgentRule.KIND_WORKSPACE).count() == 0

    @pytest.mark.django_db
    def test_member_creates_personal_rule(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(_url(workspace.slug), {**PAYLOAD, "kind": "personal"}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        rule = CopilotAgentRule.objects.get(pk=response.data["id"])
        assert rule.kind == CopilotAgentRule.KIND_PERSONAL
        assert rule.owner_id == member.id

    @pytest.mark.django_db
    def test_member_sees_only_their_own_personal_rules(self, session_client, workspace, create_user):
        # An admin's shared workspace rule and another member's personal rule
        # must both be invisible to a plain member.
        _rule(workspace, create_user, kind=CopilotAgentRule.KIND_WORKSPACE, name="shared")
        other = _member(workspace)
        _rule(workspace, other, name="someone else's")
        mine = _member(workspace)
        _rule(workspace, mine, name="mine")
        session_client.force_authenticate(user=mine)

        response = session_client.get(_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        names = [row["name"] for row in response.data["rules"]]
        assert names == ["mine"]
        assert response.data["permissions"]["can_create_workspace"] is False

    @pytest.mark.django_db
    def test_admin_sees_workspace_rules_and_own_personal_rules(self, session_client, workspace, create_user):
        _rule(workspace, create_user, kind=CopilotAgentRule.KIND_WORKSPACE, name="shared")
        other = _member(workspace)
        _rule(workspace, other, name="not mine")
        _rule(workspace, create_user, name="my personal")

        response = session_client.get(_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        assert {row["name"] for row in response.data["rules"]} == {"shared", "my personal"}
        assert response.data["permissions"]["can_create_workspace"] is True

    @pytest.mark.django_db
    def test_member_cannot_read_or_edit_another_rule(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user, kind=CopilotAgentRule.KIND_WORKSPACE)
        member = _member(workspace)
        session_client.force_authenticate(user=member)
        detail = reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})

        assert session_client.get(detail).status_code == status.HTTP_404_NOT_FOUND
        assert session_client.patch(detail, {"name": "hijacked"}, format="json").status_code == (
            status.HTTP_404_NOT_FOUND
        )
        assert session_client.delete(detail).status_code == status.HTTP_404_NOT_FOUND
        rule.refresh_from_db()
        assert rule.name == "rule"

    @pytest.mark.django_db
    def test_member_edits_and_deletes_own_personal_rule(self, session_client, workspace):
        member = _member(workspace)
        rule = _rule(workspace, member)
        session_client.force_authenticate(user=member)
        detail = reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})

        patched = session_client.patch(detail, {"name": "renamed"}, format="json")
        assert patched.status_code == status.HTTP_200_OK
        assert patched.data["name"] == "renamed"

        assert session_client.delete(detail).status_code == status.HTTP_204_NO_CONTENT
        assert not CopilotAgentRule.objects.filter(pk=rule.id).exists()

    @pytest.mark.django_db
    def test_admin_edits_another_admins_workspace_rule(self, session_client, workspace, create_user):
        other_admin = _member(workspace, role=20)
        rule = _rule(workspace, other_admin, kind=CopilotAgentRule.KIND_WORKSPACE)
        detail = reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})

        response = session_client.patch(detail, {"enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        rule.refresh_from_db()
        assert rule.enabled is False

    @pytest.mark.django_db
    def test_personal_rule_can_only_target_an_accessible_project(self, session_client, workspace):
        member = _member(workspace)
        hidden = _project(workspace)  # the member is not a member of this one
        allowed = _project(workspace, members=[member])
        session_client.force_authenticate(user=member)

        blocked = session_client.post(_url(workspace.slug), {**PAYLOAD, "project_id": str(hidden.id)}, format="json")
        assert blocked.status_code == status.HTTP_403_FORBIDDEN

        ok = session_client.post(_url(workspace.slug), {**PAYLOAD, "project_id": str(allowed.id)}, format="json")
        assert ok.status_code == status.HTTP_201_CREATED
        assert ok.data["project"]["id"] == str(allowed.id)

    @pytest.mark.django_db
    def test_project_from_another_workspace_is_rejected(self, session_client, workspace):
        from plane.db.models import Workspace

        foreign_workspace = Workspace.objects.create(name="Other", owner=workspace.owner)
        foreign = _project(foreign_workspace)
        session_client.force_authenticate(user=workspace.owner)

        response = session_client.post(_url(workspace.slug), {**PAYLOAD, "project_id": str(foreign.id)}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "project_id" in response.data


@pytest.mark.contract
class TestRuleValidation:
    @pytest.mark.django_db
    def test_destructive_tool_is_rejected(self, session_client, workspace, create_user):
        response = session_client.post(
            _url(workspace.slug), {**PAYLOAD, "allowed_tools": ["delete_work_item"]}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "allowed_tools" in response.data

    @pytest.mark.django_db
    def test_read_tool_is_rejected(self, session_client, workspace, create_user):
        response = session_client.post(
            _url(workspace.slug), {**PAYLOAD, "allowed_tools": ["search_work_items"]}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_blank_instruction_is_rejected(self, session_client, workspace, create_user):
        response = session_client.post(_url(workspace.slug), {**PAYLOAD, "instruction": "  "}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "instruction" in response.data

    @pytest.mark.django_db
    def test_unknown_event_type_is_rejected(self, session_client, workspace, create_user):
        response = session_client.post(
            _url(workspace.slug),
            {**PAYLOAD, "trigger_type": "event", "trigger_config": {"events": ["nope.happened"]}},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "trigger_config" in response.data

    @pytest.mark.django_db
    def test_event_trigger_is_normalised(self, session_client, workspace, create_user):
        response = session_client.post(
            _url(workspace.slug),
            {
                **PAYLOAD,
                "trigger_type": "event",
                "trigger_config": {"events": ["work_item.created", "work_item.created"]},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["trigger_config"]["events"] == ["work_item.created"]

    @pytest.mark.django_db
    def test_kind_and_owner_cannot_be_changed_on_edit(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        detail = reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})

        response = session_client.patch(detail, {"kind": "workspace", "owner": str(create_user.id)}, format="json")

        assert response.status_code == status.HTTP_200_OK
        rule.refresh_from_db()
        assert rule.kind == CopilotAgentRule.KIND_PERSONAL


@pytest.mark.contract
class TestRulesRunEligibility:
    @pytest.mark.django_db
    def test_rule_without_a_provider_is_blocked_and_paused(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)

        response = session_client.get(_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        row = next(item for item in response.data["rules"] if item["id"] == str(rule.id))
        assert row["can_run"] is False
        assert "provider" in row["run_blocked_reason"].lower()

        # Switching it on does not clear a real no-provider pause.
        detail = reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})
        patched = session_client.patch(detail, {"enabled": True}, format="json")
        assert patched.data["can_run"] is False
        assert patched.data["paused_code"] == CopilotAgentRule.PAUSE_NO_PROVIDER

    @pytest.mark.django_db
    def test_rule_with_a_provider_can_run(self, workspace, create_user):
        _add_provider(create_user)
        rule = _rule(workspace, create_user)

        assert check_rule_can_run(rule) is None

    @pytest.mark.django_db
    def test_disabled_rule_is_blocked(self, workspace, create_user):
        _add_provider(create_user)
        rule = _rule(workspace, create_user, enabled=False)

        block = check_rule_can_run(rule)
        assert block is not None and block.code == CopilotAgentRule.PAUSE_DISABLED

    @pytest.mark.django_db
    def test_owner_daily_budget_blocks_the_rule(self, workspace, create_user):
        _add_provider(create_user)
        workspace.ai_settings = {"user_token_budget": 100}
        workspace.save(update_fields=["ai_settings"])
        CopilotUsage.objects.create(workspace=workspace, user=create_user, date=timezone.localdate(), prompt_tokens=200)
        rule = _rule(workspace, create_user)

        block = check_rule_can_run(rule)
        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_BUDGET
        assert block.skipped_budget is True

    @pytest.mark.django_db
    def test_rule_daily_budget_blocks_the_rule(self, workspace, create_user):
        _add_provider(create_user)
        rule = _rule(workspace, create_user, daily_token_budget=50)
        CopilotAgentRun.objects.create(
            rule=rule, status=CopilotAgentRun.STATUS_DONE, prompt_tokens=30, completion_tokens=30
        )

        block = check_rule_can_run(rule)
        assert block is not None and block.code == CopilotAgentRule.PAUSE_BUDGET

    @pytest.mark.django_db
    def test_hourly_run_limit_blocks_the_rule(self, workspace, create_user):
        _add_provider(create_user)
        rule = _rule(workspace, create_user, max_runs_per_hour=2)
        for _ in range(2):
            CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_DONE)

        block = check_rule_can_run(rule)
        assert block is not None and block.code == CopilotAgentRule.PAUSE_RATE_LIMIT

    @pytest.mark.django_db
    def test_stale_run_outside_the_hour_does_not_count(self, workspace, create_user):
        _add_provider(create_user)
        rule = _rule(workspace, create_user, max_runs_per_hour=1)
        run = CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_DONE)
        CopilotAgentRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(hours=2))

        assert check_rule_can_run(rule) is None


@pytest.mark.contract
class TestRunHistory:
    @pytest.mark.django_db
    def test_run_history_is_scoped_and_paged(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        for _ in range(3):
            CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_DONE, proposals_created=1)
        other = _member(workspace)
        other_rule = _rule(workspace, other)
        CopilotAgentRun.objects.create(rule=other_rule, status=CopilotAgentRun.STATUS_FAILED, error="boom")

        url = reverse("copilot-agent-runs", kwargs={"slug": workspace.slug, "rule_id": rule.id})
        response = session_client.get(url, {"page": 1, "page_size": 2})

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 3
        assert len(response.data["runs"]) == 2
        assert response.data["has_more"] is True
        assert response.data["runs"][0]["rule_name"] == rule.name

        # A member cannot read another owner's run history at all.
        session_client.force_authenticate(user=other)
        assert session_client.get(url).status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.contract
class TestApprovalPolicy:
    @pytest.mark.django_db
    def test_default_is_admins_only(self, session_client, workspace):
        response = session_client.get(reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["agent_approval_policy"] == APPROVAL_ADMINS_ONLY

    @pytest.mark.django_db
    def test_admin_switches_to_admins_and_members(self, session_client, workspace, create_user):
        member = _member(workspace)
        assert can_approve_agent_suggestions(member, workspace) is False

        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agent_approval_policy": APPROVAL_ADMINS_AND_MEMBERS},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings[APPROVAL_POLICY_KEY] == APPROVAL_ADMINS_AND_MEMBERS
        assert can_approve_agent_suggestions(member, workspace) is True
        assert can_approve_agent_suggestions(create_user, workspace) is True

    @pytest.mark.django_db
    def test_member_cannot_change_the_policy(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agent_approval_policy": APPROVAL_ADMINS_AND_MEMBERS},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        workspace.refresh_from_db()
        assert (workspace.ai_settings or {}).get(APPROVAL_POLICY_KEY) is None

    @pytest.mark.django_db
    def test_invalid_policy_is_rejected(self, session_client, workspace):
        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agent_approval_policy": "everyone"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_policy_write_keeps_other_ai_settings(self, session_client, workspace):
        workspace.ai_settings = {"token_budget": 5000, "disabled_tools": ["delete_work_item"]}
        workspace.save(update_fields=["ai_settings"])

        session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agent_approval_policy": APPROVAL_ADMINS_AND_MEMBERS},
            format="json",
        )

        workspace.refresh_from_db()
        assert workspace.ai_settings["token_budget"] == 5000
        assert workspace.ai_settings["disabled_tools"] == ["delete_work_item"]
        assert workspace.ai_settings[APPROVAL_POLICY_KEY] == APPROVAL_ADMINS_AND_MEMBERS


@pytest.mark.contract
class TestAgentKillSwitch:
    @pytest.mark.django_db
    def test_agents_are_on_by_default(self, session_client, workspace):
        response = session_client.get(reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}))

        assert response.data["agents_enabled"] is True

    @pytest.mark.django_db
    def test_admin_switches_agents_off(self, session_client, workspace):
        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agents_enabled": False},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["agents_enabled"] is False
        workspace.refresh_from_db()
        assert workspace.ai_settings["agents_enabled"] is False

    @pytest.mark.django_db
    def test_member_cannot_switch_agents_off(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agents_enabled": False},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_agents_enabled_must_be_boolean(self, session_client, workspace):
        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": workspace.slug}),
            {"agents_enabled": "no"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
class TestNextRunAt:
    @pytest.mark.django_db
    def test_creating_a_schedule_rule_sets_a_due_time(self, session_client, workspace):
        response = session_client.post(_url(workspace.slug), {**PAYLOAD, "kind": "personal"}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["next_run_at"] is not None

    @pytest.mark.django_db
    def test_switching_a_rule_to_event_clears_the_due_time(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        CopilotAgentRule.objects.filter(pk=rule.pk).update(next_run_at=timezone.now())

        response = session_client.patch(
            reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": str(rule.id)}),
            {"trigger_type": "event", "trigger_config": {"events": ["work_item.created"]}},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        rule.refresh_from_db()
        assert rule.next_run_at is None

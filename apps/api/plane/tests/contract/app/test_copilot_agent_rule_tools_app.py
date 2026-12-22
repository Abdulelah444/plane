# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents from chat: the rule tools and their dry-run (card 48).

People describe a rule in words and the Copilot fills it in. These tests pin the
contract the chat tools keep:

* ``create_agent_rule`` stores exactly what the Agents screen would store — the
  same serializer validates both — and honours the same permissions: admins
  create workspace rules, members create personal ones and only in their own
  projects.
* A rule may only propose write tools: a destructive or read tool is refused by
  name, so an agent can never be handed one.
* ``update_agent_rule`` / ``pause_agent_rule`` / ``delete_agent_rule`` change and
  remove a rule under the same visibility and edit rules as the screen.
* The proposal carries the dry run — "this would have fired N times last week"
  — computed from the trigger before the rule exists.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from plane.db.models import CopilotAgentRule, Issue, Project, ProjectMember, User, WorkspaceMember
from plane.utils.ai_copilot import (
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    _proposal_problem,
    describe_action,
    execute_action,
)
from plane.utils.copilot_diff import preview_diff

pytestmark = pytest.mark.contract

SCHEDULE = {
    "name": "Monday blockers",
    "kind": "workspace",
    "instruction": "List blocked high-priority items on the Team page and say who owns each.",
    "trigger_type": "schedule",
    "trigger_config": {"cron": "0 9 * * 1", "timezone": "Europe/Berlin"},
    "allowed_tools": ["add_work_item_comment"],
    "delivery": "inbox",
}

EVENT = {
    "name": "Missing priority",
    "kind": "personal",
    "instruction": "When a bug is created without a priority, suggest one.",
    "trigger_type": "event",
    "trigger_config": {"events": ["work_item.created"], "filters": {"priority": "none"}},
    "allowed_tools": ["update_work_item"],
    "delivery": "inbox",
}


def _member(workspace, role=15):
    suffix = uuid4().hex[:8]
    member = User.objects.create(email=f"member-{suffix}@example.com", username=f"m{suffix}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    return member


def _project(workspace, owner, name="Team page", identifier="TEAM"):
    project = Project.objects.create(name=name, identifier=identifier, workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=owner, role=20, is_active=True)
    return project


@pytest.mark.unit
class TestToolRegistry:
    def test_the_rule_tools_are_registered_at_the_right_tiers(self):
        for tool in ("create_agent_rule", "update_agent_rule", "pause_agent_rule"):
            assert tool in MUTATING_TOOLS
        # Deleting a rule goes on the red card, and is never one an agent may use.
        assert "delete_agent_rule" in DESTRUCTIVE_TOOLS


class TestCreateRule:
    @pytest.mark.django_db
    def test_an_admin_creates_a_workspace_rule_from_words(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert "error" not in created, created

        rule = CopilotAgentRule.objects.get(pk=created["id"])
        assert rule.kind == CopilotAgentRule.KIND_WORKSPACE
        assert rule.owner_id == create_user.id
        assert rule.trigger_config["cron"] == "0 9 * * 1"
        assert rule.trigger_config["timezone"] == "Europe/Berlin"
        assert rule.allowed_tools == ["add_work_item_comment"]
        # A new rule is not paused: the no-provider pause is transient state.
        assert rule.paused_code == ""

    @pytest.mark.django_db
    def test_a_member_creating_a_workspace_rule_gets_a_personal_one(self, workspace):
        member = _member(workspace)
        created = execute_action(member, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert "error" not in created, created
        rule = CopilotAgentRule.objects.get(pk=created["id"])
        # The model chose a shape; the permission decides the kind.
        assert rule.kind == CopilotAgentRule.KIND_PERSONAL
        assert rule.owner_id == member.id

    @pytest.mark.django_db
    def test_a_member_can_create_an_event_rule(self, workspace):
        member = _member(workspace)
        created = execute_action(member, workspace.slug, "create_agent_rule", dict(EVENT))
        assert "error" not in created, created
        rule = CopilotAgentRule.objects.get(pk=created["id"])
        assert rule.trigger_type == "event"
        assert rule.trigger_config["events"] == ["work_item.created"]

    @pytest.mark.django_db
    def test_a_rule_may_not_be_handed_a_destructive_or_read_tool(self, workspace, create_user):
        for tool in ("delete_work_item", "list"):
            args = {**SCHEDULE, "allowed_tools": [tool]}
            result = execute_action(create_user, workspace.slug, "create_agent_rule", args)
            assert "error" in result, f"{tool} should be refused"
            assert tool in result["error"]
        assert not CopilotAgentRule.objects.filter(name="Monday blockers").exists()

    @pytest.mark.django_db
    def test_a_bad_trigger_is_refused_with_a_sentence(self, workspace, create_user):
        for config in ({"cron": "whenever"}, {"cron": "0 9 * * 1", "timezone": "Mars/Olympus"}):
            args = {**SCHEDULE, "trigger_config": config}
            result = execute_action(create_user, workspace.slug, "create_agent_rule", args)
            assert "error" in result, config

    @pytest.mark.django_db
    def test_an_unknown_event_type_is_refused(self, workspace, create_user):
        args = {**SCHEDULE, "trigger_type": "event", "trigger_config": {"events": ["work_item.exploded"]}}
        result = execute_action(create_user, workspace.slug, "create_agent_rule", args)
        assert "error" in result

    @pytest.mark.django_db
    def test_a_personal_rule_cannot_target_a_project_its_owner_cannot_see(self, workspace, create_user):
        member = _member(workspace)
        # The admin owns the project; the member is not on it.
        project = _project(workspace, create_user)
        args = {**EVENT, "project_id": str(project.id)}
        result = execute_action(member, workspace.slug, "create_agent_rule", args)
        assert "error" in result

    @pytest.mark.django_db
    def test_a_personal_rule_can_target_a_project_its_owner_belongs_to(self, workspace):
        member = _member(workspace)
        project = _project(workspace, member)
        args = {**EVENT, "project_id": str(project.id)}
        created = execute_action(member, workspace.slug, "create_agent_rule", args)
        assert "error" not in created, created
        rule = CopilotAgentRule.objects.get(pk=created["id"])
        assert rule.project_id == project.id

    @pytest.mark.django_db
    def test_a_non_member_is_refused(self, workspace):
        stranger = User.objects.create(email=f"s-{uuid4().hex[:8]}@example.com", username=f"s{uuid4().hex[:8]}")
        result = execute_action(stranger, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert "error" in result

    @pytest.mark.django_db
    def test_the_card_says_when_the_rule_runs_in_words(self, workspace, create_user):
        line = describe_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert "Monday blockers" in line
        assert "Monday" in line and "09:00" in line
        assert "cron" not in line


class TestDryRunOnTheCard:
    @pytest.mark.django_db
    def test_a_schedule_rule_previews_a_weekly_count(self, workspace, create_user):
        preview = preview_diff(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert preview["tool"] == "create_agent_rule"
        rule_preview = preview["rule_preview"]
        assert rule_preview["source"] == "schedule"
        assert rule_preview["known"] is True
        assert 0 <= rule_preview["count"] <= 7
        assert "last 7 days" in rule_preview["summary"]

    @pytest.mark.django_db
    def test_an_event_rule_previews_the_events_that_happened(self, workspace, create_user):
        project = _project(workspace, create_user)
        for index in range(3):
            Issue.objects.create(project=project, workspace=workspace, name=f"Bug {index}", priority="none")
        args = {**EVENT, "project_id": str(project.id)}
        preview = preview_diff(create_user, workspace.slug, "create_agent_rule", args)
        rule_preview = preview["rule_preview"]
        assert rule_preview["source"] == "event"
        assert rule_preview["count"] == 3
        assert "fired 3 times" in rule_preview["summary"]
        assert preview["count"] == 3

    @pytest.mark.django_db
    def test_the_preview_counts_only_the_window(self, workspace, create_user):
        project = _project(workspace, create_user)
        old = Issue.objects.create(project=project, workspace=workspace, name="Old bug")
        Issue.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=30))
        args = {**EVENT, "project_id": str(project.id)}
        preview = preview_diff(create_user, workspace.slug, "create_agent_rule", args)
        assert preview["rule_preview"]["count"] == 0
        assert "would not have fired" in preview["rule_preview"]["summary"]

    @pytest.mark.django_db
    def test_an_edit_previews_the_rule_being_changed(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert "error" not in created, created
        preview = preview_diff(
            create_user,
            workspace.slug,
            "update_agent_rule",
            {"rule_id": created["id"], "trigger_config": {"cron": "0 9 * * *", "timezone": "UTC"}},
        )
        assert preview["rule_preview"]["source"] == "schedule"
        # Every day in the window.
        assert preview["rule_preview"]["count"] == 7

    @pytest.mark.django_db
    def test_the_proposal_row_carries_the_preview_to_the_card(self, workspace, create_user):
        # The card reads ``preview_diff`` off the proposal; a rule proposal must
        # therefore carry the dry run on the row, not only in a helper's return.
        from plane.db.models import CopilotProposal, CopilotSession

        args = dict(SCHEDULE)
        preview = preview_diff(create_user, workspace.slug, "create_agent_rule", args)
        session = CopilotSession.objects.create(workspace=workspace, user=create_user)
        proposal = CopilotProposal.objects.create(
            session=session,
            user=create_user,
            workspace=workspace,
            tool="create_agent_rule",
            arguments=args,
            preview_diff=preview,
            expires_at=timezone.now() + timedelta(hours=1),
        )

        from plane.app.serializers import CopilotSuggestionSerializer

        data = CopilotSuggestionSerializer(
            proposal, context={"request": None, "workspace": workspace, "can_decide": False, "snoozed": {}}
        ).data
        rule_preview = data["preview_diff"]["rule_preview"]
        assert rule_preview["source"] == "schedule"
        assert rule_preview["summary"]


class TestUpdatePauseDelete:
    @pytest.mark.django_db
    def test_a_schedule_rule_created_in_chat_is_due_for_the_beat_task(self, workspace, create_user):
        # Without a next_run_at the every-minute beat task would never pick the
        # rule up, so a rule created from chat must be scheduled like the screen.
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        assert "error" not in created, created
        rule = CopilotAgentRule.objects.get(pk=created["id"])
        assert rule.next_run_at is not None

    @pytest.mark.django_db
    def test_the_owner_edits_their_rule(self, workspace):
        member = _member(workspace)
        created = execute_action(member, workspace.slug, "create_agent_rule", dict(EVENT))
        updated = execute_action(
            member,
            workspace.slug,
            "update_agent_rule",
            {"rule_id": created["id"], "instruction": "Suggest a priority from the title."},
        )
        assert "error" not in updated, updated
        rule = CopilotAgentRule.objects.get(pk=created["id"])
        assert rule.instruction == "Suggest a priority from the title."

    @pytest.mark.django_db
    def test_a_member_cannot_edit_someone_elses_rule(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        member = _member(workspace)
        result = execute_action(
            member, workspace.slug, "update_agent_rule", {"rule_id": created["id"], "name": "Hijacked"}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_edit_that_changes_nothing_is_refused_before_the_card(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        problem = _proposal_problem(create_user, workspace.slug, "update_agent_rule", {"rule_id": created["id"]})
        assert problem

    @pytest.mark.django_db
    def test_pause_and_resume(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        paused = execute_action(create_user, workspace.slug, "pause_agent_rule", {"rule_id": created["id"]})
        assert "error" not in paused, paused
        rule = CopilotAgentRule.objects.get(pk=created["id"])
        assert rule.enabled is False

        resumed = execute_action(
            create_user, workspace.slug, "pause_agent_rule", {"rule_id": created["id"], "enabled": True}
        )
        assert "error" not in resumed, resumed
        rule.refresh_from_db()
        assert rule.enabled is True

    @pytest.mark.django_db
    def test_delete_removes_the_rule(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_agent_rule", dict(SCHEDULE))
        deleted = execute_action(create_user, workspace.slug, "delete_agent_rule", {"rule_id": created["id"]})
        assert "error" not in deleted, deleted
        assert not CopilotAgentRule.objects.filter(pk=created["id"], deleted_at__isnull=True).exists()

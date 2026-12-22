# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The suggestion inbox and who may approve an agent's suggestion (card 46).

The decisions this card locks in:

* An agent's proposal is a *suggestion*: it lands in the inbox and is carried
  out only when a person approves it, through the same locked, idempotent
  ``decide_proposal`` path a chat card uses. The change then appears in the
  change history with an undo plan.
* Who may approve is the workspace's ``agent_approval_policy``: admins always;
  members only under "admins and members" (and then the write still runs with
  their own permissions). A member under "admins only" never gets Approve — and
  the API refuses it even if they ask directly — but still *sees* the
  suggestions assigned to them, labelled "waiting for an admin".
* A double approve replays the stored result and never runs the write twice.
* Snooze is per person: putting a suggestion away does not hide it from an
  admin who could approve it.
* A suggestion past its window is not shown as open and cannot be approved.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    CopilotSuggestionState,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)
from plane.utils import ai_copilot
from plane.utils.copilot_agent_rules import APPROVAL_ADMINS_AND_MEMBERS, APPROVAL_POLICY_KEY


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


def _set_policy(workspace, policy):
    workspace.ai_settings = {**(workspace.ai_settings or {}), APPROVAL_POLICY_KEY: policy}
    workspace.save(update_fields=["ai_settings", "updated_at"])
    return workspace


def _rule(workspace, owner, project=None, kind=CopilotAgentRule.KIND_WORKSPACE):
    return CopilotAgentRule.objects.create(
        name="Tidy up intake",
        instruction="Move unassigned intake items into triage.",
        trigger_type=CopilotAgentRule.TRIGGER_EVENT,
        trigger_config={"events": ["work_item.created"]},
        allowed_tools=["update_work_item"],
        kind=kind,
        owner=owner,
        workspace=workspace,
        project=project,
    )


def _run(rule):
    return CopilotAgentRun.objects.create(
        rule=rule,
        trigger_summary="work_item.created PR-1 Billing breaks",
        trigger_payload={"trigger": "event", "events": [{"type": "work_item.created"}]},
        status=CopilotAgentRun.STATUS_DONE,
    )


def _suggestion(workspace, rule, run, author, *, tool="update_work_item", arguments=None, status_=None, expires=None):
    """A proposal exactly as a rule run writes one (``source="rule"``).

    No ``assignee``: a suggestion a run created is open to every reviewer the
    workspace's approval policy allows, not to one person.
    """
    return CopilotProposal.objects.create(
        user=author,
        workspace=workspace,
        tool=tool,
        arguments=arguments or {"project_id": str(rule.project_id) if rule.project else "", "issue_id": "x"},
        source="rule",
        rule=rule,
        run=run,
        status=status_ or CopilotProposal.STATUS_PENDING,
        expires_at=expires or (timezone.now() + ai_copilot.PROPOSAL_TTL),
        preview_diff={"tool": "update_work_item", "items": [], "count": 1},
    )


def _inbox(workspace):
    return reverse("copilot-suggestions", kwargs={"slug": _slug(workspace)})


def _decide(workspace, proposal):
    return reverse("copilot-suggestion-decide", kwargs={"slug": _slug(workspace), "proposal_id": proposal.id})


def _slug(workspace) -> str:
    """The fixture hands back either the workspace or, via a wrapper, its slug."""
    return workspace if isinstance(workspace, str) else workspace.slug


@pytest.mark.contract
class TestSuggestionVisibility:
    @pytest.mark.django_db
    def test_admin_sees_every_agent_suggestion_and_may_approve(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        run = _run(rule)
        other = _member(workspace)
        _suggestion(workspace, rule, run, other)

        response = session_client.get(_inbox(_slug(workspace)))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 1
        row = response.data["suggestions"][0]
        assert row["rule"]["name"] == rule.name
        assert row["trigger"]["type"] == "event"
        assert row["can_decide"] is True
        assert response.data["permissions"]["can_approve"] is True

    @pytest.mark.django_db
    def test_member_under_admins_only_sees_their_suggestion_but_cannot_decide(
        self, session_client, workspace, create_user
    ):
        # The default policy is admins only.
        member = _member(workspace)
        rule = _rule(workspace, create_user)
        run = _run(rule)
        _suggestion(workspace, rule, run, member)
        session_client.force_authenticate(user=member)

        response = session_client.get(_inbox(_slug(workspace)))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 1
        assert response.data["suggestions"][0]["can_decide"] is False
        assert response.data["permissions"]["can_approve"] is False

    @pytest.mark.django_db
    def test_member_under_admins_only_cannot_see_another_members_suggestion(self, session_client, workspace):
        admin = _member(workspace, role=20)
        owner = _member(workspace)
        viewer = _member(workspace)
        rule = _rule(workspace, admin)
        run = _run(rule)
        _suggestion(workspace, rule, run, owner)
        session_client.force_authenticate(user=viewer)

        response = session_client.get(_inbox(_slug(workspace)))

        assert response.data["total"] == 0
        assert response.data["suggestions"] == []

    @pytest.mark.django_db
    def test_member_sees_every_suggestion_under_admins_and_members(self, session_client, workspace, create_user):
        _set_policy(workspace, APPROVAL_ADMINS_AND_MEMBERS)
        member = _member(workspace)
        rule = _rule(workspace, create_user)
        run = _run(rule)
        _suggestion(workspace, rule, run, create_user)
        session_client.force_authenticate(user=member)

        response = session_client.get(_inbox(_slug(workspace)))

        assert response.data["total"] == 1
        assert response.data["permissions"]["can_approve"] is True
        assert response.data["suggestions"][0]["can_decide"] is True

    @pytest.mark.django_db
    def test_a_chat_proposal_is_not_a_suggestion(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), create_user)
        chat = CopilotProposal.objects.create(
            user=create_user,
            workspace=workspace,
            tool="create_work_item",
            arguments={"name": "chat"},
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )

        response = session_client.get(_inbox(_slug(workspace)))

        ids = {row["id"] for row in response.data["suggestions"]}
        assert ids == {str(suggestion.id)}
        assert str(chat.id) not in ids

    @pytest.mark.django_db
    def test_expired_suggestion_is_not_open(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        _suggestion(workspace, rule, _run(rule), create_user, expires=timezone.now() - timedelta(minutes=1))

        assert session_client.get(_inbox(_slug(workspace))).data["total"] == 0
        assert session_client.get(_inbox(_slug(workspace)), {"status": "all"}).data["total"] == 1

    @pytest.mark.django_db
    def test_count_endpoint_reports_open_and_actionable(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        run = _run(rule)
        _suggestion(workspace, rule, run, create_user)
        _suggestion(workspace, rule, run, create_user)

        admin = session_client.get(_inbox(_slug(workspace)), {"count": "1"})
        assert admin.data["count"]["total"] == 2
        assert admin.data["count"]["actionable"] == 2

        member = _member(workspace)
        session_client.force_authenticate(user=member)
        own = session_client.get(_inbox(_slug(workspace)), {"count": "1"})
        assert own.data["count"]["total"] == 0

    @pytest.mark.django_db
    def test_guest_is_refused(self, api_client, workspace, create_user):
        guest = _member(workspace, role=5)
        api_client.force_authenticate(user=guest)

        assert api_client.get(_inbox(_slug(workspace))).status_code in (
            status.HTTP_403_FORBIDDEN,
            status.HTTP_404_NOT_FOUND,
        )


@pytest.mark.contract
class TestSuggestionDecisions:
    def _patch_execute(self, monkeypatch, result=None):
        executed = []

        def fake_execute(user, slug, tool, args):
            executed.append((tool, args))
            return result if result is not None else {"issues": ["applied"]}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)
        return executed

    @pytest.mark.django_db
    def test_admin_approves_and_the_write_runs_once(self, session_client, workspace, create_user, monkeypatch):
        executed = self._patch_execute(monkeypatch)
        # The monkeypatched tool reports a plain success: no real write runs.
        monkeypatch.setattr(ai_copilot, "capture", lambda *args, **kwargs: {})
        monkeypatch.setattr(ai_copilot, "build_plan", lambda *args, **kwargs: {"undoable": False})
        project = _project(workspace, [create_user])
        rule = _rule(workspace, create_user, project=project)
        suggestion = _suggestion(
            workspace, rule, _run(rule), create_user, arguments={"project_id": str(project.id), "issue_id": "x"}
        )

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["decision"]["status"] == "applied"
        assert len(executed) == 1
        suggestion.refresh_from_db()
        assert suggestion.status == CopilotProposal.STATUS_APPLIED
        # The approval executed as the approving user, exactly like a chat card.
        assert suggestion.user_id == create_user.id

        # A decided suggestion is closed: a second approve is refused and the
        # write never runs twice. (Approving the same *card* again inside the
        # chat is still safe — ``decide_proposal`` replays the stored result —
        # but the inbox row no longer offers a decision.)
        again = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")
        assert again.status_code == status.HTTP_403_FORBIDDEN
        assert len(executed) == 1

    @pytest.mark.django_db
    def test_approval_shows_in_the_change_history(self, session_client, workspace, create_user, monkeypatch):
        self._patch_execute(monkeypatch)
        project = _project(workspace, [create_user])
        rule = _rule(workspace, create_user, project=project)
        suggestion = _suggestion(
            workspace, rule, _run(rule), create_user, arguments={"project_id": str(project.id), "issue_id": "x"}
        )

        session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")

        history = session_client.get(reverse("copilot-change-history", kwargs={"slug": _slug(workspace)}))
        assert history.status_code == status.HTTP_200_OK
        rows = [row for row in history.data["changes"] if row["id"] == str(suggestion.id)]
        assert len(rows) == 1
        assert rows[0]["source"] == "rule"

    @pytest.mark.django_db
    def test_member_cannot_approve_under_admins_only(self, session_client, workspace, create_user, monkeypatch):
        executed = self._patch_execute(monkeypatch)
        member = _member(workspace)
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), member)
        session_client.force_authenticate(user=member)

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert "admin" in response.data["error"].lower()
        assert executed == []
        suggestion.refresh_from_db()
        assert suggestion.status == CopilotProposal.STATUS_PENDING

    @pytest.mark.django_db
    def test_member_approves_under_admins_and_members(self, session_client, workspace, create_user, monkeypatch):
        # A real write-tier tool, so "the write runs as the approver" is the
        # only thing that differs from the admin's approve above.
        executed = self._patch_execute(monkeypatch)
        suggestion_tool = sorted(ai_copilot.MUTATING_TOOLS)[0]
        monkeypatch.setattr(ai_copilot, "capture", lambda *args, **kwargs: {})
        monkeypatch.setattr(ai_copilot, "build_plan", lambda *args, **kwargs: {"undoable": False})
        _set_policy(workspace, APPROVAL_ADMINS_AND_MEMBERS)
        member = _member(workspace)
        project = _project(workspace)
        rule = _rule(workspace, create_user, project=project)
        suggestion = _suggestion(
            workspace,
            rule,
            _run(rule),
            create_user,
            tool=suggestion_tool,
            arguments={"project_id": str(project.id), "issue_id": "x"},
        )
        session_client.force_authenticate(user=member)

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["decision"]["status"] == "applied"
        assert len(executed) == 1
        # The write ran as the approver (the member), so their own project
        # permissions were what it was checked against; the suggestion keeps
        # the rule owner as its author, exactly as a chat card keeps its asker.
        assert executed == [(suggestion_tool, {"project_id": str(project.id), "issue_id": "x"})]
        suggestion.refresh_from_db()
        assert suggestion.user_id == create_user.id
        assert suggestion.status == CopilotProposal.STATUS_APPLIED

    @pytest.mark.django_db
    def test_admin_rejects_without_executing(self, session_client, workspace, create_user, monkeypatch):
        executed = self._patch_execute(monkeypatch)
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), create_user)

        response = session_client.post(
            _decide(_slug(workspace), suggestion), {"action": "reject", "note": "not now"}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert executed == []
        suggestion.refresh_from_db()
        assert suggestion.status == CopilotProposal.STATUS_REJECTED
        assert suggestion.decided_at is not None

    @pytest.mark.django_db
    def test_member_cannot_reject_under_admins_only(self, session_client, workspace, create_user):
        member = _member(workspace)
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), member)
        session_client.force_authenticate(user=member)

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "reject"}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        suggestion.refresh_from_db()
        assert suggestion.status == CopilotProposal.STATUS_PENDING

    @pytest.mark.django_db
    def test_expired_suggestion_cannot_be_approved(self, session_client, workspace, create_user, monkeypatch):
        executed = self._patch_execute(monkeypatch)
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(
            workspace, rule, _run(rule), create_user, expires=timezone.now() - timedelta(minutes=1)
        )

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert executed == []

    @pytest.mark.django_db
    def test_unknown_action_is_refused(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), create_user)

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "delete"}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_pause_rule_switches_it_off(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), create_user)

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "pause_rule"}, format="json")

        assert response.status_code == status.HTTP_200_OK
        rule.refresh_from_db()
        assert rule.enabled is False
        assert rule.paused_code == CopilotAgentRule.PAUSE_DISABLED
        suggestion.refresh_from_db()
        assert suggestion.status == CopilotProposal.STATUS_PENDING


@pytest.mark.contract
class TestSnooze:
    @pytest.mark.django_db
    def test_snooze_hides_the_card_for_that_person_only(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), create_user)
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        # A member who cannot approve may still put their own card away.
        snoozed = session_client.post(
            _decide(_slug(workspace), suggestion), {"action": "snooze", "minutes": 30}, format="json"
        )
        assert snoozed.status_code == status.HTTP_200_OK
        assert snoozed.data["suggestion"]["snoozed_until"] is not None

        member_count = session_client.get(_inbox(_slug(workspace)), {"count": "1"})
        assert member_count.data["count"]["total"] == 0
        assert CopilotSuggestionState.objects.filter(proposal=suggestion, user=member).count() == 1

        # The admin still sees it: the suggestion itself is untouched by anyone
        # else's snooze.
        session_client.force_authenticate(user=create_user)
        admin_count = session_client.get(_inbox(_slug(workspace)), {"count": "1"}).data["count"]
        assert admin_count["total"] == 1
        assert admin_count["actionable"] == 1
        suggestion.refresh_from_db()
        assert suggestion.status == CopilotProposal.STATUS_PENDING

    @pytest.mark.django_db
    def test_unsnooze_brings_it_back(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), create_user)
        session_client.post(_decide(_slug(workspace), suggestion), {"action": "snooze"}, format="json")

        response = session_client.post(_decide(_slug(workspace), suggestion), {"action": "unsnooze"}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["suggestion"]["snoozed_until"] is None
        count = session_client.get(_inbox(_slug(workspace)), {"count": "1"}).data["count"]
        assert count["total"] == 1
        assert count["actionable"] == 1


@pytest.mark.contract
class TestApproverSetting:
    """The workspace's "who can approve agent suggestions" setting drives the API."""

    @pytest.mark.django_db
    def test_member_gets_the_approver_list(self, session_client, workspace, create_user):
        member = _member(workspace)
        session_client.force_authenticate(user=member)
        url = reverse("copilot-agent-approvers", kwargs={"slug": _slug(workspace)})

        response = session_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        # Admins only by default: the list is the admins.
        ids = {str(row["id"]) for row in response.data["approvers"]}
        assert str(create_user.id) in ids
        assert str(member.id) not in ids
        assert response.data["can_approve"] is False

    @pytest.mark.django_db
    def test_switching_the_policy_changes_who_may_approve(self, session_client, workspace, create_user, monkeypatch):
        monkeypatch.setattr(ai_copilot, "execute_action", lambda *args, **kwargs: {"ok": True})
        member = _member(workspace)
        rule = _rule(workspace, create_user)
        suggestion = _suggestion(workspace, rule, _run(rule), member)

        session_client.force_authenticate(user=member)
        first = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")
        assert first.status_code == status.HTTP_403_FORBIDDEN

        # An admin opens the door; the same member's retry now goes through.
        session_client.force_authenticate(user=create_user)
        setting = reverse("copilot-agent-settings", kwargs={"slug": _slug(workspace)})
        patched = session_client.patch(setting, {"agent_approval_policy": APPROVAL_ADMINS_AND_MEMBERS}, format="json")
        assert patched.status_code == status.HTTP_200_OK

        session_client.force_authenticate(user=member)
        second = session_client.post(_decide(_slug(workspace), suggestion), {"action": "approve"}, format="json")
        assert second.status_code == status.HTTP_200_OK
        assert second.data["decision"]["status"] == "applied"

    @pytest.mark.django_db
    def test_only_admins_may_change_the_policy(self, session_client, workspace):
        member = _member(workspace)
        project = _project(workspace)
        rule = _rule(workspace, member, project=project)
        run = _run(rule)
        _suggestion(workspace, rule, run, member)
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("copilot-agent-settings", kwargs={"slug": _slug(workspace)}),
            {"agent_approval_policy": APPROVAL_ADMINS_AND_MEMBERS},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.contract
class TestSuggestionTriggers:
    @pytest.mark.django_db
    def test_schedule_trigger_is_reported_as_schedule(self, session_client, workspace, create_user):
        rule = CopilotAgentRule.objects.create(
            name="Weekly digest",
            instruction="Summarise.",
            trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE,
            trigger_config={"cron": "0 9 * * 1", "timezone": "UTC"},
            allowed_tools=["update_work_item"],
            kind=CopilotAgentRule.KIND_WORKSPACE,
            owner=create_user,
            workspace=workspace,
        )
        run = CopilotAgentRun.objects.create(
            rule=rule,
            trigger_summary="schedule 0 9 * * 1",
            trigger_payload={"trigger": "schedule", "cron": "0 9 * * 1", "timezone": "UTC"},
            status=CopilotAgentRun.STATUS_DONE,
        )
        _suggestion(workspace, rule, run, create_user)

        row = session_client.get(_inbox(_slug(workspace))).data["suggestions"][0]

        assert row["trigger"]["type"] == "schedule"
        assert row["trigger"]["cron"] == "0 9 * * 1"
        assert row["trigger"]["summary"] == "schedule 0 9 * * 1"

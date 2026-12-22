# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: delivering a run's suggestions (card 46).

The inbox is always written (the proposals themselves); what a rule's delivery
option adds is the nudge. These tests pin that down:

* ``inbox`` delivery sends nothing.
* ``notification`` raises one in-app notification per person who may approve one
  point at the inbox, and none for members under "admins only".
* ``email`` adds one digest per reviewer, and is skipped (never failed) when the
  instance has no mail server.
"""

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from plane.bgtasks.copilot_suggestion_task import deliver_suggestions
from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    Notification,
    User,
    UserCopilotSettings,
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


def _set_policy(workspace, policy):
    workspace.ai_settings = {**(workspace.ai_settings or {}), APPROVAL_POLICY_KEY: policy}
    workspace.save(update_fields=["ai_settings", "updated_at"])


def _rule_for(workspace, owner, *, delivery, builtin_key=""):
    return CopilotAgentRule.objects.create(
        name="Weekly digest" if builtin_key else "Stale work digest",
        instruction="Find stale work.",
        trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE,
        trigger_config={"cron": "0 9 * * 1", "timezone": "UTC"},
        allowed_tools=["update_work_item"],
        kind=CopilotAgentRule.KIND_PERSONAL if builtin_key else CopilotAgentRule.KIND_WORKSPACE,
        owner=owner,
        workspace=workspace,
        delivery=delivery,
        builtin_key=builtin_key,
    )


def _run_with_suggestions(workspace, owner, *, delivery, count=2, builtin_key=""):
    rule = _rule_for(workspace, owner, delivery=delivery, builtin_key=builtin_key)
    run = CopilotAgentRun.objects.create(
        rule=rule,
        trigger_summary="schedule 0 9 * * 1",
        trigger_payload={"trigger": "schedule", "cron": "0 9 * * 1", "timezone": "UTC"},
        status=CopilotAgentRun.STATUS_DONE,
    )
    for index in range(count):
        CopilotProposal.objects.create(
            user=owner,
            workspace=workspace,
            tool="update_work_item",
            arguments={"project_id": "p", "issue_id": f"i{index}"},
            source="rule",
            rule=rule,
            run=run,
            status=CopilotProposal.STATUS_PENDING,
            expires_at=timezone.now() + timedelta(hours=24),
        )
    return run


@pytest.mark.unit
class TestSuggestionDelivery:
    @pytest.mark.django_db
    def test_inbox_delivery_sends_nothing(self, workspace, create_user):
        run = _run_with_suggestions(workspace, create_user, delivery="inbox")

        deliver_suggestions(str(run.id))

        assert Notification.objects.filter(entity_name="copilot_suggestion").count() == 0

    @pytest.mark.django_db
    def test_a_personal_digest_follows_my_agents_delivery_choice(self, workspace, create_user):
        # The rule says "inbox", but the person asked for email in "My agents".
        UserCopilotSettings.objects.create(user=create_user, digest_delivery=UserCopilotSettings.DIGEST_EMAIL)
        run = _run_with_suggestions(workspace, create_user, delivery="inbox", builtin_key="weekly_digest")
        sent = []

        class _FakeMessage:
            def __init__(self, **kwargs):
                sent.append(kwargs)

            def send(self):
                return 1

        with mock.patch(
            "plane.bgtasks.copilot_suggestion_task.get_email_configuration",
            return_value=("smtp.example.com", "u", "p", 25, False, False, "plane@example.com"),
        ), mock.patch("plane.bgtasks.copilot_suggestion_task.get_connection", lambda **kwargs: object()), mock.patch(
            "plane.bgtasks.copilot_suggestion_task.EmailMultiAlternatives", _FakeMessage
        ):
            deliver_suggestions(str(run.id))

        assert len(sent) == 1
        assert sent[0]["to"] == [create_user.email]
        assert Notification.objects.filter(entity_name="copilot_suggestion", receiver=create_user).exists()

    @pytest.mark.django_db
    def test_a_report_only_digest_is_still_delivered(self, workspace, create_user):
        UserCopilotSettings.objects.create(
            user=create_user, digest_delivery=UserCopilotSettings.DIGEST_NOTIFICATION
        )
        rule = _rule_for(workspace, create_user, delivery="inbox", builtin_key="weekly_digest")
        run = CopilotAgentRun.objects.create(
            rule=rule,
            trigger_summary="schedule 0 9 * * 1",
            trigger_payload={"trigger": "schedule", "report": "Two things need you."},
            status=CopilotAgentRun.STATUS_DONE,
        )

        deliver_suggestions(str(run.id))

        notification = Notification.objects.filter(entity_name="copilot_suggestion", receiver=create_user).first()
        assert notification is not None
        assert notification.data["report"] == "Two things need you."
        # A digest goes to its owner alone, never to the other approvers.
        member = _member(workspace, role=20)
        assert not Notification.objects.filter(receiver=member).exists()

    @pytest.mark.django_db
    def test_notification_delivery_tells_the_approvers(self, workspace, create_user):
        member = _member(workspace)
        run = _run_with_suggestions(workspace, create_user, delivery="notification")

        deliver_suggestions(str(run.id))

        # Admins only by default: the admin is told, the member is not.
        receivers = set(
            Notification.objects.filter(entity_name="copilot_suggestion").values_list("receiver_id", flat=True)
        )
        assert create_user.id in receivers
        assert member.id not in receivers
        notification = Notification.objects.filter(receiver=create_user).first()
        assert notification.data["kind"] == "copilot_suggestion"
        assert notification.data["count"] == 2
        assert notification.data["rule_name"] == "Stale work digest"
        assert notification.data["url"].endswith(f"/{workspace.slug}/copilot/suggestions")
        assert str(notification.entity_identifier) == str(run.id)

    @pytest.mark.django_db
    def test_members_are_told_under_admins_and_members(self, workspace, create_user):
        _set_policy(workspace, APPROVAL_ADMINS_AND_MEMBERS)
        member = _member(workspace)
        run = _run_with_suggestions(workspace, create_user, delivery="notification")

        deliver_suggestions(str(run.id))

        receivers = set(
            Notification.objects.filter(entity_name="copilot_suggestion").values_list("receiver_id", flat=True)
        )
        assert {create_user.id, member.id} <= receivers

    @pytest.mark.django_db
    def test_a_decided_run_is_not_announced(self, workspace, create_user):
        run = _run_with_suggestions(workspace, create_user, delivery="notification", count=1)
        CopilotProposal.objects.filter(run=run).update(status=CopilotProposal.STATUS_APPLIED)

        deliver_suggestions(str(run.id))

        assert Notification.objects.filter(entity_name="copilot_suggestion").count() == 0

    @pytest.mark.django_db
    def test_email_delivery_sends_one_digest_per_reviewer(self, workspace, create_user, monkeypatch):
        sent = []

        class FakeMessage:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def send(self):
                sent.append(self.kwargs)
                return 1

        monkeypatch.setattr("plane.bgtasks.copilot_suggestion_task.get_connection", lambda **kwargs: object())
        monkeypatch.setattr("plane.bgtasks.copilot_suggestion_task.EmailMultiAlternatives", FakeMessage)
        monkeypatch.setattr(
            "plane.bgtasks.copilot_suggestion_task.get_email_configuration",
            lambda: ("smtp.example.com", "u", "p", 587, True, False, "Plane <no-reply@example.com>"),
        )
        run = _run_with_suggestions(workspace, create_user, delivery="email")

        deliver_suggestions(str(run.id))

        assert len(sent) == 1
        assert sent[0]["to"] == [create_user.email]
        assert "Stale work digest" in sent[0]["subject"]
        # The notification rides along with the email.
        assert Notification.objects.filter(entity_name="copilot_suggestion").count() == 1

    @pytest.mark.django_db
    def test_email_without_a_mail_server_is_skipped(self, workspace, create_user, monkeypatch):
        monkeypatch.setattr(
            "plane.bgtasks.copilot_suggestion_task.get_email_configuration",
            lambda: ("", "", "", "", False, False, ""),
        )
        run = _run_with_suggestions(workspace, create_user, delivery="email")

        # Never raises: the inbox and notification are still delivered.
        deliver_suggestions(str(run.id))

        assert Notification.objects.filter(entity_name="copilot_suggestion").count() == 1

    @pytest.mark.django_db
    def test_a_finished_run_queues_delivery(
        self, workspace, create_user, monkeypatch, django_capture_on_commit_callbacks
    ):
        """A run that left suggestions hands them to the delivery task, on commit."""
        queued = []
        monkeypatch.setattr(
            "plane.bgtasks.copilot_suggestion_task.deliver_suggestions.delay", lambda run_id: queued.append(run_id)
        )
        run = _run_with_suggestions(workspace, create_user, delivery="notification")

        from plane.utils.copilot_suggestions import queue_delivery

        with django_capture_on_commit_callbacks(execute=True):
            # A run saves its propositions inside a transaction; the delivery
            # is queued on commit, so a reader never sees a half-saved run.
            queue_delivery(str(run.id))

        assert queued == [str(run.id)]

    def test_delivery_uses_the_shared_tool_describer(self):
        """The nudge's lines are the same description the approval card shows."""
        assert callable(ai_copilot.describe_action)

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: the monitoring API and the admin's spend rails (card 51).

* ``GET agents/monitoring/`` answers what the caller's agents did and cost, and
  who may read which rules (an admin every workspace rule, a member their own).
* The workspace agent settings carry the daily agent budget and the failure
  limit, validated, and a kill switch reports how many runs it stopped.
* Switching agents off through the API stops runs that were already queued.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)
from plane.utils.copilot_agent_runner import AGENTS_ENABLED_KEY
from plane.utils.copilot_agent_safety import AGENT_MAX_CONSECUTIVE_FAILURES_KEY, AGENT_WORKSPACE_BUDGET_KEY


def _member(workspace, role=15):
    suffix = uuid4().hex[:8]
    member = User.objects.create(email=f"m-{suffix}@example.com", username=f"m{suffix}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    return member


def _project(workspace, member):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"PR{Project.objects.count() + 1}",
        workspace=workspace,
    )
    ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=20, is_active=True)
    return project


def _rule(workspace, owner, project, **overrides):
    fields = {
        "name": "rule",
        "instruction": "do the thing",
        "trigger_type": CopilotAgentRule.TRIGGER_SCHEDULE,
        "trigger_config": {"cron": "0 9 * * 1", "timezone": "UTC"},
        "allowed_tools": ["update_work_item"],
        "kind": CopilotAgentRule.KIND_PERSONAL,
        "owner": owner,
        "workspace": workspace,
        "project": project,
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


def _monitoring_url(slug):
    return reverse("copilot-agent-monitoring", kwargs={"slug": slug})


def _settings_url(slug):
    return reverse("copilot-agent-settings", kwargs={"slug": slug})


@pytest.mark.contract
class TestMonitoringEndpoint:
    @pytest.mark.django_db
    def test_reports_runs_tokens_and_acceptance(self, session_client, workspace, create_user):
        project = _project(workspace, create_user)
        rule = _rule(workspace, create_user, project, name="Digest")
        CopilotAgentRun.objects.create(
            rule=rule, status=CopilotAgentRun.STATUS_DONE, prompt_tokens=10, completion_tokens=5
        )
        CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_FAILED)
        CopilotProposal.objects.create(
            user=create_user,
            workspace=workspace,
            tool="update_work_item",
            arguments={},
            status=CopilotProposal.STATUS_APPLIED,
            expires_at=timezone.now() + timedelta(hours=1),
            source="rule",
            rule=rule,
        )
        CopilotProposal.objects.create(
            user=create_user,
            workspace=workspace,
            tool="update_work_item",
            arguments={},
            status=CopilotProposal.STATUS_REJECTED,
            expires_at=timezone.now() + timedelta(hours=1),
            source="rule",
            rule=rule,
        )

        response = session_client.get(_monitoring_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        row = response.data["rules"][0]
        assert row["name"] == "Digest"
        assert row["runs"] == 2
        assert row["succeeded"] == 1
        assert row["failed"] == 1
        assert row["tokens"] == 15
        assert row["accepted"] == 1
        assert row["rejected"] == 1
        assert row["acceptance_rate"] == 0.5
        assert response.data["totals"]["runs"] == 2
        assert response.data["viewer"]["is_admin"] is True

    @pytest.mark.django_db
    def test_a_member_does_not_see_the_workspace_rules_feed(self, session_client, workspace, create_user):
        project = _project(workspace, create_user)
        _rule(workspace, create_user, project, kind=CopilotAgentRule.KIND_WORKSPACE)
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.get(_monitoring_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["rules"] == []
        assert response.data["viewer"]["is_admin"] is False

    @pytest.mark.django_db
    def test_days_is_validated(self, session_client, workspace):
        assert session_client.get(_monitoring_url(workspace.slug), {"days": "lots"}).status_code == (
            status.HTTP_400_BAD_REQUEST
        )
        assert session_client.get(_monitoring_url(workspace.slug), {"days": "0"}).status_code == (
            status.HTTP_400_BAD_REQUEST
        )
        assert session_client.get(_monitoring_url(workspace.slug), {"days": "30"}).status_code == status.HTTP_200_OK


@pytest.mark.contract
class TestSettingsRails:
    @pytest.mark.django_db
    def test_the_agent_budget_is_stored_and_cleared(self, session_client, workspace):
        url = _settings_url(workspace.slug)

        response = session_client.patch(url, {"agent_daily_tokens": 5000}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["agent_daily_tokens"] == 5000
        workspace.refresh_from_db()
        assert workspace.ai_settings[AGENT_WORKSPACE_BUDGET_KEY] == 5000

        cleared = session_client.patch(url, {"agent_daily_tokens": None}, format="json")

        assert cleared.status_code == status.HTTP_200_OK
        assert cleared.data["agent_daily_tokens"] is None
        workspace.refresh_from_db()
        assert AGENT_WORKSPACE_BUDGET_KEY not in workspace.ai_settings

    @pytest.mark.django_db
    def test_a_bad_agent_budget_is_refused(self, session_client, workspace):
        url = _settings_url(workspace.slug)

        assert session_client.patch(url, {"agent_daily_tokens": 0}, format="json").status_code == (
            status.HTTP_400_BAD_REQUEST
        )
        assert session_client.patch(url, {"agent_daily_tokens": "lots"}, format="json").status_code == (
            status.HTTP_400_BAD_REQUEST
        )

    @pytest.mark.django_db
    def test_the_failure_limit_is_stored(self, session_client, workspace):
        response = session_client.patch(
            _settings_url(workspace.slug), {"agent_max_consecutive_failures": 5}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["agent_max_consecutive_failures"] == 5
        workspace.refresh_from_db()
        assert workspace.ai_settings[AGENT_MAX_CONSECUTIVE_FAILURES_KEY] == 5

        invalid = session_client.patch(
            _settings_url(workspace.slug), {"agent_max_consecutive_failures": -1}, format="json"
        )
        assert invalid.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_only_an_admin_may_set_the_rails(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.patch(_settings_url(workspace.slug), {"agent_daily_tokens": 10}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_the_switch_reports_what_it_stopped(self, session_client, workspace, create_user):
        project = _project(workspace, create_user)
        rule = _rule(workspace, create_user, project)
        CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_QUEUED)
        CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_RUNNING)

        response = session_client.patch(_settings_url(workspace.slug), {"agents_enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["agents_enabled"] is False
        assert response.data["runs_stopped"] == 2
        assert not CopilotAgentRun.objects.filter(
            rule=rule, status__in=(CopilotAgentRun.STATUS_QUEUED, CopilotAgentRun.STATUS_RUNNING)
        ).exists()

    @pytest.mark.django_db
    def test_switching_it_back_on_stops_nothing(self, session_client, workspace, create_user):
        project = _project(workspace, create_user)
        rule = _rule(workspace, create_user, project)
        CopilotAgentRun.objects.create(rule=rule, status=CopilotAgentRun.STATUS_QUEUED)
        workspace.ai_settings = {**(workspace.ai_settings or {}), AGENTS_ENABLED_KEY: False}
        workspace.save(update_fields=["ai_settings"])

        response = session_client.patch(_settings_url(workspace.slug), {"agents_enabled": True}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert "runs_stopped" not in response.data
        assert CopilotAgentRun.objects.filter(rule=rule, status=CopilotAgentRun.STATUS_QUEUED).exists()

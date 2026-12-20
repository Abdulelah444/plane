# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the workspace "Resume" endpoint.

``WorkspaceResumeEndpoint`` surfaces the signed-in user's recently-visited,
still-open work: open issues (state group not completed/cancelled), in-progress/
planned modules (status not completed/cancelled) and current/upcoming cycles
(end date not passed). Pages and vault documents have no well-defined "finished"
state and are deliberately excluded.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    Cycle,
    Issue,
    Module,
    Project,
    ProjectMember,
    State,
    UserRecentVisit,
)

RESUME_URL = "/api/workspaces/{slug}/resume/"


def _visit(workspace, project, user, entity_name, entity_identifier, *, visited_at=None):
    return UserRecentVisit.objects.create(
        workspace=workspace,
        project=project,
        user=user,
        entity_name=entity_name,
        entity_identifier=entity_identifier,
        visited_at=visited_at or timezone.now(),
    )


@pytest.mark.contract
class TestWorkspaceResumeEndpoint:
    @pytest.fixture
    def project(self, db, workspace, create_user):
        project = Project.objects.create(
            name="Resume Project",
            identifier="RSM",
            workspace=workspace,
            created_by=create_user,
        )
        ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
        return project

    @pytest.mark.django_db
    def test_returns_only_open_issue_module_cycle(self, workspace, project, create_user, session_client):
        open_state = State.objects.create(
            name="In Progress", group="started", project=project, workspace=workspace, default=True
        )
        done_state = State.objects.create(name="Done", group="completed", project=project, workspace=workspace)
        cancelled_state = State.objects.create(
            name="Cancelled", group="cancelled", project=project, workspace=workspace
        )

        open_issue = Issue.objects.create(name="Open issue", project=project, workspace=workspace, state=open_state)
        done_issue = Issue.objects.create(name="Done issue", project=project, workspace=workspace, state=done_state)
        cancelled_issue = Issue.objects.create(
            name="Cancelled issue", project=project, workspace=workspace, state=cancelled_state
        )

        open_module = Module.objects.create(
            name="Open module", project=project, workspace=workspace, status="in-progress"
        )
        done_module = Module.objects.create(
            name="Done module", project=project, workspace=workspace, status="completed"
        )
        cancelled_module = Module.objects.create(
            name="Cancelled module", project=project, workspace=workspace, status="cancelled"
        )

        future_cycle = Cycle.objects.create(
            name="Open cycle",
            project=project,
            workspace=workspace,
            owned_by=create_user,
            end_date=timezone.now() + timedelta(days=1),
        )
        past_cycle = Cycle.objects.create(
            name="Done cycle",
            project=project,
            workspace=workspace,
            owned_by=create_user,
            end_date=timezone.now() - timedelta(days=1),
        )

        for entity_name, entity in (
            ("issue", open_issue),
            ("issue", done_issue),
            ("issue", cancelled_issue),
            ("module", open_module),
            ("module", done_module),
            ("module", cancelled_module),
            ("cycle", future_cycle),
            ("cycle", past_cycle),
        ):
            _visit(workspace, project, create_user, entity_name, entity.id)

        response = session_client.get(RESUME_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data

        names = {row["entity_data"]["name"] for row in response.data}
        assert names == {"Open issue", "Open module", "Open cycle"}, response.data

    @pytest.mark.django_db
    def test_upcoming_and_draft_cycles_are_resumable(self, workspace, project, create_user, session_client):
        """A cycle with no end date (draft/planned) is still open, as is an upcoming one."""
        draft_cycle = Cycle.objects.create(
            name="Draft cycle", project=project, workspace=workspace, owned_by=create_user
        )
        _visit(workspace, project, create_user, "cycle", draft_cycle.id)

        response = session_client.get(RESUME_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data
        assert [row["entity_data"]["name"] for row in response.data] == ["Draft cycle"], response.data

    @pytest.mark.django_db
    def test_pages_and_unknown_entities_are_excluded(self, workspace, project, create_user, session_client):
        open_state = State.objects.create(
            name="In Progress", group="started", project=project, workspace=workspace, default=True
        )
        open_issue = Issue.objects.create(name="Open issue", project=project, workspace=workspace, state=open_state)

        _visit(workspace, project, create_user, "issue", open_issue.id)
        _visit(workspace, project, create_user, "page", uuid4())
        _visit(workspace, project, create_user, "vault", uuid4())

        response = session_client.get(RESUME_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data
        names = {row["entity_data"]["name"] for row in response.data}
        assert names == {"Open issue"}, response.data

    @pytest.mark.django_db
    def test_scope_follows_project_membership(self, workspace, project, create_user, session_client):
        open_state = State.objects.create(
            name="In Progress", group="started", project=project, workspace=workspace, default=True
        )
        issue = Issue.objects.create(name="Open issue", project=project, workspace=workspace, state=open_state)
        _visit(workspace, project, create_user, "issue", issue.id)

        response = session_client.get(RESUME_URL.format(slug=workspace.slug))
        assert [row["entity_data"]["name"] for row in response.data] == ["Open issue"], response.data

        ProjectMember.objects.filter(project=project, member=create_user).update(is_active=False)

        response = session_client.get(RESUME_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data
        assert response.data == [], response.data

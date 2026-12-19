# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the workspace overview-stats endpoint.

``WorkspaceOverviewStatsEndpoint`` reports the signed-in user's workspace-wide
counts (assigned, completed, created, pending) and is scoped to issues in
projects the requester is an active member of.
"""

from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Issue,
    IssueAssignee,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)

OVERVIEW_URL = "/api/workspaces/{slug}/overview-stats/"


def _make_user(prefix):
    unique_id = uuid4().hex[:8]
    user = User.objects.create(
        email=f"{prefix}-{unique_id}@plane.so",
        username=f"{prefix}_{unique_id}",
        first_name=prefix.title(),
        last_name="User",
    )
    user.set_password("test-password")
    user.save()
    return user


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _make_issue(name, project, workspace, author):
    """Create an issue with a deterministic ``created_by``."""
    issue = Issue(name=name, project=project, workspace=workspace)
    issue.save(created_by_id=author.id)
    return issue


@pytest.mark.contract
class TestWorkspaceOverviewStatsEndpoint:
    @pytest.fixture
    def project(self, db, workspace, create_user):
        """A project where ``create_user`` is an admin (role=20)."""
        project = Project.objects.create(
            name="Overview Project",
            identifier="OVW",
            workspace=workspace,
            created_by=create_user,
        )
        ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
        return project

    @pytest.mark.django_db
    def test_returns_per_user_counts(self, workspace, project, create_user, session_client):
        started = State.objects.create(name="In Progress", group="started", project=project, workspace=workspace)
        done = State.objects.create(name="Done", group="completed", project=project, workspace=workspace)

        # Assigned and completed (also created by the user).
        assigned_done = _make_issue("Assigned done", project, workspace, create_user)
        IssueAssignee.objects.create(issue=assigned_done, assignee=create_user, project=project, workspace=workspace)
        Issue.objects.filter(id=assigned_done.id).update(state=done)

        # Assigned and pending (also created by the user).
        assigned_pending = _make_issue("Assigned pending", project, workspace, create_user)
        IssueAssignee.objects.create(issue=assigned_pending, assignee=create_user, project=project, workspace=workspace)
        Issue.objects.filter(id=assigned_pending.id).update(state=started)

        # Created by the user but not assigned to them.
        created_only = _make_issue("Created only", project, workspace, create_user)
        Issue.objects.filter(id=created_only.id).update(state=started)

        response = session_client.get(OVERVIEW_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data
        assert response.data == {
            "assigned_issues_count": 2,
            "completed_issues_count": 1,
            "created_issues_count": 3,
            "pending_issues_count": 1,
        }

    @pytest.mark.django_db
    def test_non_workspace_member_is_forbidden(self, workspace):
        outsider = _make_user("outsider")
        response = _client(outsider).get(OVERVIEW_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_restricted_guest_counts_cover_only_own_issues(self, workspace, project, create_user):
        """A restricted project guest sees only issues they created for the assigned/pending/created counts."""
        guest = _make_user("guest")
        WorkspaceMember.objects.create(workspace=workspace, member=guest, role=5)
        ProjectMember.objects.create(project=project, member=guest, workspace=workspace, role=5)

        started = State.objects.create(name="Started", group="started", project=project, workspace=workspace)

        foreign = _make_issue("Foreign issue", project, workspace, create_user)
        IssueAssignee.objects.create(issue=foreign, assignee=create_user, project=project, workspace=workspace)
        Issue.objects.filter(id=foreign.id).update(state=started)

        own = _make_issue("Guest's own issue", project, workspace, guest)
        IssueAssignee.objects.create(issue=own, assignee=guest, project=project, workspace=workspace)
        Issue.objects.filter(id=own.id).update(state=started)

        response = _client(guest).get(OVERVIEW_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data
        # The guest sees only their own created issue across all counts.
        assert response.data == {
            "assigned_issues_count": 1,
            "completed_issues_count": 0,
            "created_issues_count": 1,
            "pending_issues_count": 1,
        }
# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the workspace issues-distribution endpoint.

``WorkspaceIssuesDistributionEndpoint`` reports the signed-in user's assigned
issue counts grouped by state group and by priority, scoped to issues in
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
)

DISTRIBUTION_URL = "/api/workspaces/{slug}/issues-distribution/"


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


def _assign(issue, assignee, project, workspace):
    IssueAssignee.objects.create(issue=issue, assignee=assignee, project=project, workspace=workspace)


@pytest.mark.contract
class TestWorkspaceIssuesDistributionEndpoint:
    @pytest.fixture
    def project(self, db, workspace, create_user):
        project = Project.objects.create(
            name="Distribution Project",
            identifier="DST",
            workspace=workspace,
            created_by=create_user,
        )
        ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
        return project

    @pytest.mark.django_db
    def test_returns_grouped_counts_for_assigned_issues(self, workspace, project, create_user, session_client):
        backlog = State.objects.create(name="Backlog", group="backlog", project=project, workspace=workspace)
        started = State.objects.create(name="In Progress", group="started", project=project, workspace=workspace)
        done = State.objects.create(name="Done", group="completed", project=project, workspace=workspace)

        # Two started/urgent issues assigned to the user.
        for index in range(2):
            issue = _make_issue(f"Assigned started {index}", project, workspace, create_user)
            _assign(issue, create_user, project, workspace)
            Issue.objects.filter(id=issue.id).update(state=started, priority="urgent")

        # One completed/low issue assigned to the user.
        completed = _make_issue("Assigned completed", project, workspace, create_user)
        _assign(completed, create_user, project, workspace)
        Issue.objects.filter(id=completed.id).update(state=done, priority="low")

        # Created by the user but not assigned to them — must not be counted.
        created_only = _make_issue("Created only", project, workspace, create_user)
        Issue.objects.filter(id=created_only.id).update(state=backlog, priority="high")

        response = session_client.get(DISTRIBUTION_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_200_OK, response.data
        # Non-zero groups come back ordered by label / priority rank; the
        # frontend fills the missing buckets with zeroes.
        assert response.data["state_groups"] == [
            {"state": "completed", "count": 1},
            {"state": "started", "count": 2},
        ]
        assert response.data["priorities"] == [
            {"priority": "urgent", "count": 2},
            {"priority": "low", "count": 1},
        ]

    @pytest.mark.django_db
    def test_non_workspace_member_is_forbidden(self, workspace):
        outsider = _make_user("outsider")
        response = _client(outsider).get(DISTRIBUTION_URL.format(slug=workspace.slug))
        assert response.status_code == status.HTTP_403_FORBIDDEN
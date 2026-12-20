# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The project "what's new" feed folds module, page, vault and work-item
activity into one newest-first stream, filterable by entity type."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    Issue,
    IssueActivity,
    Module,
    Page,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectVaultActivity,
)


@pytest.fixture
def activity_project(db, workspace, create_user):
    """A project with one of each entity type so the feed has every signal."""
    project = Project.objects.create(name="Activity Project", identifier="AP", workspace=workspace)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=15)

    now = timezone.now()
    module = Module.objects.create(name="Alpha", project=project, workspace=workspace)
    Module.objects.filter(pk=module.pk).update(updated_by_id=create_user.id, updated_at=now + timedelta(seconds=2))

    page = Page.objects.create(name="Notes", workspace=workspace, owned_by=create_user)
    ProjectPage.objects.create(project=project, page=page, workspace=workspace)
    Page.objects.filter(pk=page.pk).update(updated_by_id=create_user.id, updated_at=now + timedelta(seconds=4))

    issue = Issue.objects.create(name="Bug", project=project, workspace=workspace)
    activity = IssueActivity.objects.create(
        issue=issue,
        project=project,
        workspace=workspace,
        actor=create_user,
        verb="created",
        comment="created the issue",
    )
    IssueActivity.objects.filter(pk=activity.pk).update(created_at=now + timedelta(seconds=6))

    ProjectVaultActivity.objects.create(
        project=project,
        workspace=workspace,
        verb="created",
        item_type="file",
        item_name="doc.pdf",
    )

    return project


def _url(workspace, project):
    return f"/api/workspaces/{workspace.slug}/projects/{project.id}/activity/"


@pytest.mark.contract
@pytest.mark.django_db
class TestProjectActivityFeed:
    def test_feed_aggregates_all_entity_types(self, session_client, workspace, activity_project):
        response = session_client.get(_url(workspace, activity_project))
        assert response.status_code == status.HTTP_200_OK

        entity_types = {row["entity_type"] for row in response.data}
        assert entity_types == {"module", "page", "vault", "issue"}

    def test_feed_is_newest_first(self, session_client, workspace, activity_project):
        response = session_client.get(_url(workspace, activity_project))
        assert response.status_code == status.HTTP_200_OK

        occurred = [row["occurred_at"] for row in response.data]
        assert occurred == sorted(occurred, reverse=True)

    def test_entity_type_filter(self, session_client, workspace, activity_project):
        response = session_client.get(_url(workspace, activity_project), {"entity_type": "module"})
        assert response.status_code == status.HTTP_200_OK
        assert response.data != []
        assert {row["entity_type"] for row in response.data} == {"module"}

    def test_issue_event_carries_identifier_for_click_through(
        self, session_client, workspace, create_user, activity_project
    ):
        issue = Issue.objects.filter(project=activity_project).first()
        response = session_client.get(_url(workspace, activity_project), {"entity_type": "issue"})
        assert response.status_code == status.HTTP_200_OK

        issue_event = next(row for row in response.data if row["entity_type"] == "issue")
        assert issue_event["identifier"] == f"{activity_project.identifier}-{issue.sequence_id}"
        assert issue_event["project_id"] == str(activity_project.id)
        assert issue_event["summary"] == "created the issue"

    def test_derives_module_and_page_events_from_timestamps(self, session_client, workspace, activity_project):
        response = session_client.get(_url(workspace, activity_project))
        assert response.status_code == status.HTTP_200_OK

        module_rows = [row for row in response.data if row["entity_type"] == "module"]
        page_rows = [row for row in response.data if row["entity_type"] == "page"]
        # A created + updated event for each of the two derived types.
        assert {row["type"] for row in module_rows} == {"created", "updated"}
        assert {row["type"] for row in page_rows} == {"created", "updated"}

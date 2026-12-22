# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The intake-triage and duplicate-guard thresholds, through the project route (card 50).

A project tunes how eager its duplicate guard is and which fields intake triage
suggests. The route that already holds a project's agent switches carries them, so
a project admin manages agents and thresholds in one place, and the same values
the run reads are the ones the screen shows.
"""

import pytest
from rest_framework import status

from plane.db.models import Project, ProjectMember, User, WorkspaceMember
from plane.utils.copilot_agent_triage import DEFAULT_SIMILARITY_CUTOFF, DEFAULT_TRIAGE_FIELDS


def _project(workspace, admins=()):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"PT{Project.objects.count() + 1}",
        workspace=workspace,
    )
    for admin in admins:
        ProjectMember.objects.create(workspace=workspace, project=project, member=admin, role=20, is_active=True)
    return project


def _url(workspace, project):
    return f"/api/workspaces/{workspace.slug}/projects/{project.id}/ai/agents/"


@pytest.mark.contract
@pytest.mark.django_db
class TestProjectThresholds:
    def test_defaults_are_reported_to_a_member(self, workspace, create_user, session_client):
        project = _project(workspace, admins=[create_user])
        member = User.objects.create(email="reader@example.com", username="reader")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=15, is_active=True)
        session_client.force_authenticate(user=member)

        response = session_client.get(_url(workspace, project))

        assert response.status_code == status.HTTP_200_OK, response.data
        thresholds = response.data["thresholds"]
        assert thresholds["similarity_cutoff"] == DEFAULT_SIMILARITY_CUTOFF
        assert thresholds["triage_fields"] == list(DEFAULT_TRIAGE_FIELDS)

    def test_a_project_admin_sets_the_cutoff_and_fields(self, workspace, create_user, session_client):
        project = _project(workspace, admins=[create_user])
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            _url(workspace, project),
            {"similarity_cutoff": 0.9, "triage_fields": ["priority", "duplicate"]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, response.data
        project.refresh_from_db()
        assert project.ai_settings["agents"]["similarity_cutoff"] == 0.9
        assert project.ai_settings["agents"]["triage_fields"] == ["duplicate", "priority"]
        assert response.data["thresholds"]["similarity_cutoff"] == 0.9

    @pytest.mark.parametrize("raw", [1.5, -0.1, "high", True])
    def test_a_bad_cutoff_is_rejected(self, workspace, create_user, session_client, raw):
        project = _project(workspace, admins=[create_user])
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_url(workspace, project), {"similarity_cutoff": raw}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.data

    def test_an_unknown_triage_field_is_rejected(self, workspace, create_user, session_client):
        project = _project(workspace, admins=[create_user])
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            _url(workspace, project), {"triage_fields": ["priority", "made_up"]}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.data

    def test_a_member_cannot_set_the_thresholds(self, workspace, session_client):
        project = _project(workspace)
        member = User.objects.create(email="mem@example.com", username="memp")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=15, is_active=True)
        session_client.force_authenticate(user=member)

        response = session_client.patch(_url(workspace, project), {"similarity_cutoff": 0.4}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.data

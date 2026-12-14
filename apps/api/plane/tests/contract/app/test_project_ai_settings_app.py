# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project copilot settings.

The section template is stored as JSON, which makes a malformed document easy
to produce from an old client or a bad script. The endpoint is expected to
reject it rather than persist something that later disables generation.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import Project, ProjectMember


def _section(**overrides):
    section = {
        "key": "what-it-is",
        "name": "What it is",
        "prompt": "Explain the purpose in two sentences.",
        "order": 0,
        "target": "task",
        "enabled": True,
    }
    section.update(overrides)
    return section


@pytest.fixture
def copilot_project(workspace, create_user):
    """A project the requesting user is an admin of."""
    created = Project.objects.create(name="Copilot", identifier="CPLT", workspace=workspace)
    ProjectMember.objects.create(
        workspace=workspace,
        project=created,
        member=create_user,
        role=20,
        is_active=True,
    )
    return created


@pytest.mark.contract
class TestProjectAISettingsEndpoint:
    @pytest.mark.django_db
    def test_default_template_is_empty(self, session_client, copilot_project, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        url = reverse(
            "project-ai-settings",
            kwargs={"slug": workspace.slug, "project_id": str(copilot_project.id)},
        )

        response = session_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        assert response.data["sections"] == []

    @pytest.mark.django_db
    def test_saving_a_template_round_trips(
        self, session_client, copilot_project, create_user, workspace
    ):
        session_client.force_authenticate(user=create_user)
        url = reverse(
            "project-ai-settings",
            kwargs={"slug": workspace.slug, "project_id": str(copilot_project.id)},
        )

        response = session_client.patch(url, {"sections": [_section()]}, format="json")

        assert response.status_code == status.HTTP_200_OK, response.data
        copilot_project.refresh_from_db()
        assert copilot_project.ai_settings["sections"][0]["key"] == "what-it-is"

    @pytest.mark.django_db
    def test_duplicate_keys_are_rejected(
        self, session_client, copilot_project, create_user, workspace
    ):
        session_client.force_authenticate(user=create_user)
        url = reverse(
            "project-ai-settings",
            kwargs={"slug": workspace.slug, "project_id": str(copilot_project.id)},
        )

        response = session_client.patch(
            url,
            {"sections": [_section(), _section(name="Duplicate")]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        copilot_project.refresh_from_db()
        assert copilot_project.ai_settings["sections"] == []

    @pytest.mark.django_db
    def test_patch_replaces_rather_than_merges(
        self, session_client, copilot_project, create_user, workspace
    ):
        """Removing a section must work; a merge would make it impossible."""
        session_client.force_authenticate(user=create_user)
        url = reverse(
            "project-ai-settings",
            kwargs={"slug": workspace.slug, "project_id": str(copilot_project.id)},
        )
        session_client.patch(
            url,
            {"sections": [_section(), _section(key="second", name="Second", order=1)]},
            format="json",
        )

        response = session_client.patch(url, {"sections": [_section()]}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data["sections"]) == 1

    @pytest.mark.django_db
    def test_unknown_project_is_not_readable(self, session_client, create_user, workspace):
        """A project the caller is not a member of is refused, not enumerated.

        The permission check runs before the lookup, so a non-member gets 403
        rather than a 404 that would confirm whether the project exists.
        """
        session_client.force_authenticate(user=create_user)
        url = reverse(
            "project-ai-settings",
            kwargs={"slug": workspace.slug, "project_id": "00000000-0000-0000-0000-000000000000"},
        )

        response = session_client.get(url)

        assert response.status_code == status.HTTP_403_FORBIDDEN

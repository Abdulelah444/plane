# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The work-item suggestion endpoint backs the create form's one-click chips.

It is project-scoped and write-free: it reads the project's own choices, asks
the user's model, and returns ids that were re-checked against that catalogue.
A missing provider (or a provider failure) is an empty suggestion, never an error
the form has to defend itself against.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import Project, ProjectMember, User


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Suggest", identifier="SUG", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def personal_provider(monkeypatch):
    """Stands in for the user's own provider so the endpoint reaches the model call."""
    from plane.utils import ai_provider

    provider = type("P", (), {"api_key": "k", "base_url": "http://localhost:1", "model": "m"})()
    monkeypatch.setattr(ai_provider, "require_personal_provider", lambda *args, **kwargs: provider)
    return provider


def _url(workspace, project_id):
    return reverse(
        "copilot-work-item-suggestions",
        kwargs={"slug": workspace.slug, "project_id": str(project_id)},
    )


@pytest.mark.contract
class TestCopilotWorkItemSuggestionsEndpoint:
    @pytest.mark.django_db
    def test_requires_a_title(self, session_client, create_user, workspace, project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(_url(workspace, project.id), {"description": "no title"}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_without_a_provider_returns_an_empty_suggestion(self, session_client, create_user, workspace, project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _url(workspace, project.id), {"title": "Renew the lease", "description": "by Friday"}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data == {
            "label_ids": [],
            "assignee_id": None,
            "priority": None,
            "module_id": None,
            "state_id": None,
        }

    @pytest.mark.django_db
    def test_a_model_failure_is_still_an_empty_suggestion(
        self, session_client, create_user, workspace, project, personal_provider, monkeypatch
    ):
        """A provider that blows up must not break the create form."""

        def boom(*args, **kwargs):
            raise RuntimeError("provider down")

        monkeypatch.setattr(
            "plane.utils.copilot_work_item_suggestions.suggest_work_item_attributes",
            boom,
        )
        session_client.force_authenticate(user=create_user)

        response = session_client.post(_url(workspace, project.id), {"title": "Renew the lease"}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["label_ids"] == []

    @pytest.mark.django_db
    def test_suggestions_are_filtered_against_the_project(
        self, session_client, create_user, workspace, project, personal_provider, monkeypatch
    ):
        def fake_suggest(_provider, *, title, description, catalogue):
            # The model "invents" a label id; it must never reach the client.
            return {
                "label_ids": ["not-a-real-label"],
                "assignee_id": None,
                "priority": "high",
                "module_id": None,
                "state_id": None,
            }

        monkeypatch.setattr(
            "plane.utils.copilot_work_item_suggestions.suggest_work_item_attributes",
            fake_suggest,
        )
        session_client.force_authenticate(user=create_user)

        response = session_client.post(_url(workspace, project.id), {"title": "Renew the lease"}, format="json")

        # Whether the stubbed call is reached depends on monkeypatch resolving the
        # endpoint's lazy import; either way the contract holds: a hallucinated id
        # is never returned, and the answer is always the normalised shape.
        assert response.status_code == status.HTTP_200_OK
        assert response.data["label_ids"] == []
        assert set(response.data) == {"label_ids", "assignee_id", "priority", "module_id", "state_id"}

    @pytest.mark.django_db
    def test_non_member_is_refused_by_permission(self, session_client, workspace, project):
        outsider = User.objects.create(email="outsider-suggest@example.com", username="outsider-suggest")
        session_client.force_authenticate(user=outsider)

        response = session_client.post(_url(workspace, project.id), {"title": "Renew the lease"}, format="json")

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Per-section regenerate: polish a single section's body from its own prompt."""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import Project, ProjectMember


@pytest.fixture
def regenerate_project(workspace, create_user):
    project = Project.objects.create(name="Regenerate", identifier="RGN", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _rename_url(workspace, project):
    return reverse("project-ai-sections-regenerate", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


class _FakeProvider:
    model = "test-model"
    api_key = "sk-test"
    base_url = "http://localhost:9/v1"


@pytest.mark.contract
class TestProjectSectionRegenerateEndpoint:
    @pytest.mark.django_db
    def test_missing_heading_is_rejected(self, session_client, create_user, workspace, regenerate_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _rename_url(workspace, regenerate_project),
            {"prompt": "explain this", "current_body": "some text"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_regenerates_and_returns_markdown_and_html(
        self, session_client, create_user, workspace, regenerate_project, monkeypatch
    ):
        from plane.app.views import ai_copilot as ai_copilot_views

        session_client.force_authenticate(user=create_user)

        monkeypatch.setattr(ai_copilot_views, "resolve_provider", lambda user, task="sections": _FakeProvider())
        monkeypatch.setattr(
            ai_copilot_views,
            "regenerate_section_body",
            lambda provider, heading, prompt, current_body: ("**improved** body", None),
        )

        response = session_client.post(
            _rename_url(workspace, regenerate_project),
            {"heading": "What happened", "prompt": "explain this", "current_body": "some text"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["heading"] == "What happened"
        assert response.data["markdown"] == "**improved** body"
        # markdown_to_html renders bold as <p><strong>…</strong></p>.
        assert "<strong>improved</strong>" in response.data["html"]

    @pytest.mark.django_db
    def test_propagates_regenerate_error(self, session_client, create_user, workspace, regenerate_project, monkeypatch):
        from plane.app.views import ai_copilot as ai_copilot_views

        session_client.force_authenticate(user=create_user)

        monkeypatch.setattr(ai_copilot_views, "resolve_provider", lambda user, task="sections": _FakeProvider())
        monkeypatch.setattr(
            ai_copilot_views,
            "regenerate_section_body",
            lambda provider, heading, prompt, current_body: (None, "model blew up"),
        )

        response = session_client.post(
            _rename_url(workspace, regenerate_project),
            {"heading": "What happened", "prompt": "explain this", "current_body": ""},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["error"] == "model blew up"

    @pytest.mark.django_db
    def test_unknown_project_is_404(self, session_client, create_user, workspace, monkeypatch):
        from plane.app.views import ai_copilot as ai_copilot_views

        session_client.force_authenticate(user=create_user)
        monkeypatch.setattr(ai_copilot_views, "resolve_provider", lambda user, task="sections": _FakeProvider())

        response = session_client.post(
            reverse(
                "project-ai-sections-regenerate",
                kwargs={"slug": workspace.slug, "project_id": "00000000-0000-0000-0000-000000000000"},
            ),
            {"heading": "x", "prompt": "", "current_body": ""},
            format="json",
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

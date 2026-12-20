# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the workspace AI day-summary endpoint.

``WorkspaceAISummaryEndpoint`` is the widget's stateless "summarize my day"
action: it resolves the AI provider (per-user -> user default -> instance key),
gathers the user's recent activity, and returns a plain-text summary.
"""

from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import User

SUMMARY_URL = "/api/workspaces/{slug}/ai-summary/"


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


class _FakeProvider:
    model = "test-model"
    api_key = "sk-test"
    base_url = "http://localhost:9/v1"


@pytest.mark.contract
class TestWorkspaceAISummaryEndpoint:
    @pytest.mark.django_db
    def test_returns_summary_when_configured(self, session_client, workspace, monkeypatch):
        from plane.app.views.workspace import ai_summary as view_module

        monkeypatch.setattr(view_module, "resolve_provider", lambda user, task="chat": _FakeProvider())
        monkeypatch.setattr(
            view_module,
            "generate_day_summary",
            lambda provider, user, ws: "- You made steady progress across projects.",
        )

        response = session_client.post(SUMMARY_URL.format(slug=workspace.slug))

        assert response.status_code == status.HTTP_200_OK, response.data
        assert "steady progress" in response.data["summary"]

    @pytest.mark.django_db
    def test_not_configured_returns_the_specific_code(self, session_client, workspace, monkeypatch):
        from plane.app.views.workspace import ai_summary as view_module
        from plane.utils.ai_provider import AIProviderError

        def _raise(user, task="chat"):
            raise AIProviderError("No AI provider is configured.", code="not_configured")

        monkeypatch.setattr(view_module, "resolve_provider", _raise)

        response = session_client.post(SUMMARY_URL.format(slug=workspace.slug))

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["code"] == "not_configured"

    @pytest.mark.django_db
    def test_non_workspace_member_is_forbidden(self, workspace):
        outsider = _make_user("outsider")
        client = APIClient()
        client.force_authenticate(user=outsider)

        response = client.post(SUMMARY_URL.format(slug=workspace.slug))

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_generation_failure_returns_500(self, session_client, workspace, monkeypatch):
        from plane.app.views.workspace import ai_summary as view_module

        monkeypatch.setattr(view_module, "resolve_provider", lambda user, task="chat": _FakeProvider())
        monkeypatch.setattr(
            view_module, "generate_day_summary", lambda provider, user, ws: (_ for _ in ()).throw(RuntimeError("boom"))
        )

        response = session_client.post(SUMMARY_URL.format(slug=workspace.slug))

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert response.data["code"] == "generation_failed"

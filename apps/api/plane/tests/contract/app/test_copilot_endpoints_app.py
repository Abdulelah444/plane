# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot endpoints must be workspace-scoped, not project-scoped.

Every copilot route takes only ``slug`` on the path. They once used
``allow_permission`` at its default PROJECT level, so the decorator looked up
``kwargs["project_id"]`` and raised KeyError — surfaced to the user as the
mystifying "The required key does not exist." even when their model was fine.

These tests pin that both the streaming and the execute path pass permission
and reach their own validation, never the KeyError fallback.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.app.views.ai_copilot import _sanitize_read_memory


@pytest.mark.unit
class TestSanitizeReadMemory:
    def test_a_document_result_is_compacted(self):
        raw = [
            {
                "tool": "read_work_item",
                "result": {
                    "identifier": "OWNIT-8",
                    "outline": [{"id": "h1", "name": "Tasks", "size": 5, "empty": False}],
                    "description_text": "Do it.",
                },
            }
        ]
        memory = _sanitize_read_memory(raw)
        assert [record["identifier"] for record in memory] == ["OWNIT-8"]

    def test_non_documents_and_garbage_are_dropped(self):
        raw = [
            {"tool": "list_projects", "result": {"projects": [{"id": "x"}]}},
            "garbage",
            None,
            {"tool": "read_work_item", "result": "not-a-dict"},
        ]
        assert _sanitize_read_memory(raw) == []

    def test_a_non_list_is_empty(self):
        assert _sanitize_read_memory(None) == []
        assert _sanitize_read_memory({"a": 1}) == []


@pytest.mark.contract
class TestCopilotEndpointsAreWorkspaceScoped:
    @pytest.mark.django_db
    def test_stream_endpoint_reaches_provider_resolution_not_keyerror(
        self, session_client, create_user, workspace
    ):
        """Without a configured provider the reply names the provider, not a KeyError."""
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-stream", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hello"}]},
            format="json",
        )

        # The request got past allow_permission (no project_id KeyError) and
        # into provider resolution.
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "provider" in response.data.get("error", "").lower()
        assert response.data.get("error") != "The required key does not exist."

    @pytest.mark.django_db
    def test_stream_endpoint_validates_messages(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        # Passes permission, then fails its own payload validation.
        response = session_client.post(
            reverse("copilot-stream", kwargs={"slug": workspace.slug}),
            {"messages": []},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "required" in response.data.get("error", "").lower()

    @pytest.mark.django_db
    def test_execute_endpoint_validates_payload(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-execute", kwargs={"slug": workspace.slug}),
            {},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data.get("error") == "tool and arguments are required"

    @pytest.mark.django_db
    def test_non_member_is_refused_by_permission_not_keyerror(self, session_client):
        from plane.db.models import User

        outsider = User.objects.create(email="outsider@example.com", username="outsider")
        session_client.force_authenticate(user=outsider)

        response = session_client.post(
            reverse("copilot-stream", kwargs={"slug": "some-workspace"}),
            {"messages": [{"role": "user", "content": "hi"}]},
            format="json",
        )

        # Not a member of anything: a clean 403 from the permission layer, not
        # a KeyError turned into an HTTP 400.
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.data.get("error") != "The required key does not exist."

    @pytest.mark.django_db
    def test_resume_endpoint_validates_payload(self, session_client, create_user, workspace):
        """The new resume endpoint is workspace-scoped and validates its own payload."""
        session_client.force_authenticate(user=create_user)

        # Missing turn/decision reaches its own validation, not a KeyError.
        response = session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hi"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "turn and decision are required" in response.data.get("error", "")

    @pytest.mark.django_db
    def test_resume_endpoint_rejects_invalid_decision(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hi"}], "turn": {}, "decision": {"outcomes": "not-a-list"}},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "outcomes" in response.data.get("error", "")

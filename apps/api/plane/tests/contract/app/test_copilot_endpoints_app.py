# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot endpoints must be workspace-scoped, not project-scoped.

Every copilot route takes only ``slug`` on the path. They once used
``allow_permission`` at its default PROJECT level, so the decorator looked up
``kwargs["project_id"]`` and raised KeyError — surfaced to the user as the
mystifying "The required key does not exist." even when their model was fine.

These tests pin that the streaming path passes permission and reaches its own
validation, never the KeyError fallback.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.app.views.ai_copilot import _message_fits, _sanitize_messages, _sanitize_read_memory


@pytest.mark.unit
class TestMessageFits:
    def test_a_small_message_fits(self):
        from types import SimpleNamespace

        provider = SimpleNamespace(context_window=128_000, model="gpt-4o")
        assert _message_fits("hello", provider) is True

    def test_a_message_larger_than_the_budget_does_not_fit(self):
        from types import SimpleNamespace

        # A tiny context window: 12,000 characters (~3,000 tokens) cannot fit.
        provider = SimpleNamespace(context_window=1_000, model="gpt-4o")
        assert _message_fits("x" * 12_000, provider) is False

    def test_two_models_get_different_budgets(self):
        from types import SimpleNamespace

        small = SimpleNamespace(context_window=4_096, model="gpt-4")
        large = SimpleNamespace(context_window=200_000, model="claude")
        # A message that fits the large model's budget but not the small one's.
        content = "x" * 20_000  # ~5,000 tokens
        assert _message_fits(content, small) is False
        assert _message_fits(content, large) is True


@pytest.mark.unit
class TestSanitizeMessages:
    def test_a_long_message_is_never_cut(self):
        content = "x" * 20_000
        messages, error = _sanitize_messages([{"role": "user", "content": content}])
        assert error is None
        assert messages[0]["content"] == content

    def test_only_user_and_assistant_are_accepted(self):
        messages, error = _sanitize_messages([{"role": "system", "content": "nope"}])
        assert error == "Invalid message"

    def test_a_non_string_content_is_rejected(self):
        messages, error = _sanitize_messages([{"role": "user", "content": {"a": 1}}])
        assert error == "Invalid message"

    def test_an_empty_list_is_required(self):
        messages, error = _sanitize_messages([])
        assert error == "messages is required"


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
    def test_legacy_execute_endpoint_is_gone(self, session_client, workspace):
        """The unguarded `execute/` route was removed: writes only run via resume."""
        from django.urls import NoReverseMatch

        with pytest.raises(NoReverseMatch):
            reverse("copilot-execute", kwargs={"slug": workspace.slug})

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

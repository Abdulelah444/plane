# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot conversation persistence.

The client owns the transcript and saves a snapshot; this pins the store's
behaviour: per (user, workspace), snapshots replace, invalid payloads are
rejected, and one user cannot read another's conversation.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import CopilotMessage, CopilotSession


@pytest.fixture
def session_url(workspace):
    return reverse("copilot-session", kwargs={"slug": workspace.slug})


@pytest.mark.contract
class TestCopilotSessionEndpoint:
    @pytest.mark.django_db
    def test_cards_and_tool_results_round_trip(self, session_client, create_user, workspace, session_url):
        """An assistant turn's cards survive a save/read round trip with their state."""
        session_client.force_authenticate(user=create_user)
        card = {
            "id": "call_1",
            "tool": "create_module",
            "arguments": {"name": "Test Module", "items": []},
            "description": "Create module Test Module",
            "status": "approved",
            "result": {"id": "mod-1", "name": "Test Module", "created_items": []},
        }
        messages = [
            {"role": "user", "content": "create a module"},
            {
                "role": "assistant",
                "content": "Card to approve:",
                "cards": [card],
                "tool_results": [
                    {"id": "call_0", "tool": "get_project_context", "result": {"project": {"name": "QA"}}}
                ],
            },
        ]

        saved = session_client.put(session_url, {"messages": messages}, format="json")
        assert saved.status_code == status.HTTP_200_OK
        assert saved.data["messages"][1]["cards"] == [card]

        read = session_client.get(session_url)
        assert read.data["messages"][1]["cards"] == [card]
        assert read.data["messages"][1]["tool_results"][0]["tool"] == "get_project_context"

    @pytest.mark.django_db
    def test_cards_round_trip_ignores_unknown_status(self, session_client, create_user, workspace, session_url):
        """A stale status from an old client is clamped to 'pending'."""
        session_client.force_authenticate(user=create_user)
        messages = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "card", "cards": [{"id": "c1", "tool": "x", "status": "banana"}]},
        ]
        session_client.put(session_url, {"messages": messages}, format="json")
        read = session_client.get(session_url)
        assert read.data["messages"][1]["cards"][0]["status"] == "pending"

    @pytest.mark.django_db
    def test_card_proposed_at_round_trips(self, session_client, create_user, workspace, session_url):
        """A card's proposal timestamp survives a save/read round trip, so the expiry clock is not reset."""
        session_client.force_authenticate(user=create_user)
        proposed_at = "2026-12-17T10:00:00.000Z"
        messages = [
            {"role": "user", "content": "create a module"},
            {
                "role": "assistant",
                "content": "Card:",
                "cards": [
                    {
                        "id": "call_1",
                        "tool": "create_module",
                        "arguments": {"name": "X"},
                        "description": "Create module X",
                        "status": "waiting",
                        "proposed_at": proposed_at,
                    }
                ],
            },
        ]
        session_client.put(session_url, {"messages": messages}, format="json")
        read = session_client.get(session_url)
        assert read.data["messages"][1]["cards"][0]["proposed_at"] == proposed_at

    @pytest.mark.django_db
    def test_card_proposed_at_ignores_non_string(self, session_client, create_user, workspace, session_url):
        """A malformed proposal timestamp is dropped rather than persisted."""
        session_client.force_authenticate(user=create_user)
        messages = [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "card",
                "cards": [{"id": "c1", "tool": "x", "status": "waiting", "proposed_at": 12345}],
            },
        ]
        session_client.put(session_url, {"messages": messages}, format="json")
        read = session_client.get(session_url)
        assert "proposed_at" not in read.data["messages"][1]["cards"][0]

    @pytest.mark.django_db
    def test_error_round_trips_and_is_omitted_when_empty(self, session_client, create_user, workspace, session_url):
        """A failed turn's error survives a save/read round trip; an unerrored turn carries no ``error`` key."""
        session_client.force_authenticate(user=create_user)
        messages = [
            {"role": "user", "content": "do it"},
            {"role": "assistant", "content": "Sure:", "error": "The copilot could not respond."},
        ]

        saved = session_client.put(session_url, {"messages": messages}, format="json")
        assert saved.status_code == status.HTTP_200_OK
        assert saved.data["messages"][1]["error"] == "The copilot could not respond."
        assert "error" not in saved.data["messages"][0]

        read = session_client.get(session_url)
        assert read.data["messages"][1]["error"] == "The copilot could not respond."
        assert "error" not in read.data["messages"][0]

    @pytest.mark.django_db
    def test_empty_session_returns_no_messages(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(session_url)

        assert response.status_code == status.HTTP_200_OK
        assert response.data["session_id"] is None
        assert response.data["messages"] == []

    @pytest.mark.django_db
    def test_save_then_read_round_trips(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        messages = [
            {"role": "user", "content": "What work do we have?"},
            {"role": "assistant", "content": "You have one project, Ownit."},
        ]

        saved = session_client.put(session_url, {"messages": messages}, format="json")
        assert saved.status_code == status.HTTP_200_OK
        assert saved.data["messages"] == messages
        assert saved.data["title"] == "What work do we have?"

        read = session_client.get(session_url)
        assert read.data["session_id"] == saved.data["session_id"]
        assert read.data["messages"] == messages

    @pytest.mark.django_db
    def test_save_replaces_previous_messages(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "one"}]}, format="json")

        session_client.put(session_url, {"messages": [{"role": "user", "content": "two"}]}, format="json")

        read = session_client.get(session_url)
        assert read.data["messages"] == [{"role": "user", "content": "two"}]
        assert CopilotMessage.objects.filter(session__user=create_user).count() == 1

    @pytest.mark.django_db
    def test_invalid_role_is_rejected(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)

        response = session_client.put(session_url, {"messages": [{"role": "system", "content": "hi"}]}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_invalid_payload_is_rejected(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)

        response = session_client.put(session_url, {"messages": "not-a-list"}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_create_then_clear(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "hello"}]}, format="json")

        cleared = session_client.delete(session_url)

        assert cleared.status_code == status.HTTP_204_NO_CONTENT
        assert CopilotSession.objects.filter(user=create_user).exists() is False

    @pytest.mark.django_db
    def test_one_session_per_user_per_workspace(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "a"}]}, format="json")
        session_client.put(session_url, {"messages": [{"role": "user", "content": "b"}]}, format="json")

        assert CopilotSession.objects.filter(user=create_user, workspace=workspace).count() == 1

    @pytest.mark.django_db
    def test_users_do_not_share_conversations(self, session_client, create_user, workspace):
        from plane.db.models import User, WorkspaceMember

        other = User.objects.create(email="copilot-other@example.com", username="copilotother")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=20, is_active=True)

        session_client.force_authenticate(user=create_user)
        session_client.put(
            reverse("copilot-session", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "private"}]},
            format="json",
        )

        session_client.force_authenticate(user=other)
        read = session_client.get(reverse("copilot-session", kwargs={"slug": workspace.slug}))

        assert read.data["messages"] == []

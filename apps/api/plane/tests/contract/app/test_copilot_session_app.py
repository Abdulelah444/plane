# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot conversation persistence.

The client owns the transcript and saves a snapshot; this pins the store's
behaviour: per (user, workspace) there is one *active* session and any number of
archived past chats. Snapshots replace with optimistic concurrency (a stale
version is rejected), invalid payloads are rejected, and one user cannot read
another's conversation.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import CopilotMessage, CopilotSession


@pytest.fixture
def session_url(workspace):
    return reverse("copilot-session", kwargs={"slug": workspace.slug})


@pytest.fixture
def sessions_url(workspace):
    return reverse("copilot-sessions", kwargs={"slug": workspace.slug})


def detail_url(workspace, session_id):
    return reverse("copilot-session-detail", kwargs={"slug": workspace.slug, "session_id": session_id})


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
        assert response.data["version"] == 0
        assert response.data["is_archived"] is False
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
        assert saved.data["version"] == 1

        read = session_client.get(session_url)
        assert read.data["session_id"] == saved.data["session_id"]
        assert read.data["version"] == 1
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


@pytest.mark.contract
class TestOptimisticConcurrency:
    @pytest.mark.django_db
    def test_stale_version_is_rejected(self, session_client, create_user, workspace, session_url):
        """A save carrying an out-of-date version is rejected; the version tracks each write."""
        session_client.force_authenticate(user=create_user)
        first = session_client.put(session_url, {"messages": [{"role": "user", "content": "one"}]}, format="json")
        assert first.data["version"] == 1

        stale = session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "two"}], "version": 0},
            format="json",
        )
        assert stale.status_code == status.HTTP_409_CONFLICT
        assert stale.data["code"] == "version_conflict"
        # The stored transcript is untouched by the stale save.
        assert session_client.get(session_url).data["messages"] == [{"role": "user", "content": "one"}]

        current = session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "two"}], "version": 1},
            format="json",
        )
        assert current.status_code == status.HTTP_200_OK
        assert current.data["version"] == 2

    @pytest.mark.django_db
    def test_conflict_reports_current_state(self, session_client, create_user, workspace, session_url):
        """The 409 body carries the current transcript so a stale client can adopt it."""
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "one"}]}, format="json")
        session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "two"}], "version": 1},
            format="json",
        )

        stale = session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "three"}], "version": 1},
            format="json",
        )
        assert stale.data["version"] == 2
        assert stale.data["messages"] == [{"role": "user", "content": "two"}]

    @pytest.mark.django_db
    def test_save_without_version_is_accepted(self, session_client, create_user, workspace, session_url):
        """A legacy client (no version) still replaces the snapshot unconditionally."""
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "one"}]}, format="json")
        second = session_client.put(session_url, {"messages": [{"role": "user", "content": "two"}]}, format="json")
        assert second.status_code == status.HTTP_200_OK
        assert second.data["version"] == 2

    @pytest.mark.django_db
    def test_invalid_version_is_rejected(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        response = session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "one"}], "version": "latest"},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
class TestCopilotSessionHistory:
    @pytest.mark.django_db
    def test_new_chat_archives_not_deletes(self, session_client, create_user, workspace, session_url, sessions_url):
        """Starting a new chat keeps the old one as an archived past chat."""
        session_client.force_authenticate(user=create_user)
        session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "first chat"}]},
            format="json",
        )
        first_id = session_client.get(session_url).data["session_id"]

        created = session_client.post(sessions_url, format="json")
        assert created.status_code == status.HTTP_201_CREATED
        assert created.data["version"] == 0
        assert created.data["messages"] == []

        # The first session still exists, now archived.
        archived = CopilotSession.objects.get(pk=first_id)
        assert archived.is_archived is True
        assert archived.messages.count() == 1
        # The new session is the active one.
        active = session_client.get(session_url).data
        assert active["session_id"] == created.data["session_id"]
        assert active["messages"] == []

    @pytest.mark.django_db
    def test_new_chat_drops_an_empty_active_session(self, session_client, create_user, workspace, sessions_url):
        """An empty active chat has no history value, so it is dropped rather than archived."""
        session_client.force_authenticate(user=create_user)
        first = session_client.post(sessions_url, format="json").data["session_id"]

        second = session_client.post(sessions_url, format="json").data["session_id"]

        assert second != first
        assert CopilotSession.objects.filter(pk=first).exists() is False
        assert CopilotSession.objects.filter(user=create_user, workspace=workspace, is_archived=False).count() == 1

    @pytest.mark.django_db
    def test_list_returns_metadata_and_preview(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        session_client.put(
            session_url,
            {
                "messages": [
                    {"role": "user", "content": "What work do we have?"},
                    {"role": "assistant", "content": "One project."},
                ]
            },
            format="json",
        )
        archived_id = session_client.get(session_url).data["session_id"]
        session_client.post(sessions_url, format="json")
        session_client.put(session_url, {"messages": [{"role": "user", "content": "second"}]}, format="json")

        listed = session_client.get(sessions_url)
        assert listed.status_code == status.HTTP_200_OK

        by_id = {item["id"]: item for item in listed.data["sessions"]}
        assert set(by_id) == {archived_id, session_client.get(session_url).data["session_id"]}

        archived = by_id[archived_id]
        assert archived["is_archived"] is True
        assert archived["title"] == "What work do we have?"
        assert archived["preview"] == "What work do we have?"
        assert archived["message_count"] == 2

    @pytest.mark.django_db
    def test_switch_reopens_an_archived_session(
        self, session_client, create_user, workspace, session_url, sessions_url
    ):
        """Activating a past chat archives the current one and restores the past transcript."""
        session_client.force_authenticate(user=create_user)
        session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "first chat"}]},
            format="json",
        )
        first_id = session_client.get(session_url).data["session_id"]
        session_client.post(sessions_url, format="json")
        session_client.put(session_url, {"messages": [{"role": "user", "content": "second chat"}]}, format="json")
        second_id = session_client.get(session_url).data["session_id"]

        reopened = session_client.patch(detail_url(workspace, first_id), {"is_archived": False}, format="json")
        assert reopened.status_code == status.HTTP_200_OK
        assert reopened.data["session_id"] == first_id
        assert reopened.data["messages"] == [{"role": "user", "content": "first chat"}]

        # The previous active chat became a past chat.
        assert CopilotSession.objects.get(pk=second_id).is_archived is True
        # The reopened chat is now the active one.
        assert session_client.get(session_url).data["session_id"] == first_id

    @pytest.mark.django_db
    def test_archive_via_patch_and_delete(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "hello"}]}, format="json")
        session_id = session_client.get(session_url).data["session_id"]

        archived = session_client.patch(detail_url(workspace, session_id), {"is_archived": True}, format="json")
        assert archived.status_code == status.HTTP_200_OK
        assert archived.data["is_archived"] is True
        # Messages survive archiving (non-destructive).
        assert archived.data["messages"] == [{"role": "user", "content": "hello"}]

        # Reopen, then archive again through DELETE on the detail route.
        session_client.patch(detail_url(workspace, session_id), {"is_archived": False}, format="json")
        removed = session_client.delete(detail_url(workspace, session_id))
        assert removed.status_code == status.HTTP_204_NO_CONTENT
        assert CopilotSession.objects.get(pk=session_id).is_archived is True

    @pytest.mark.django_db
    def test_detail_unknown_session_is_not_found(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        unknown = "00000000-0000-0000-0000-000000000000"
        response = session_client.get(detail_url(workspace, unknown))
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_user_cannot_read_another_users_session(self, session_client, create_user, workspace, session_url):
        from plane.db.models import User, WorkspaceMember

        other = User.objects.create(email="copilot-other2@example.com", username="copilotother2")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=20, is_active=True)

        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "private"}]}, format="json")
        session_id = session_client.get(session_url).data["session_id"]

        session_client.force_authenticate(user=other)
        response = session_client.get(detail_url(workspace, session_id))
        assert response.status_code == status.HTTP_404_NOT_FOUND
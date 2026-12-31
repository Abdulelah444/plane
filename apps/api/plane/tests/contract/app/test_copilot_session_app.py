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

import time

import pytest
from django.urls import reverse
from django.utils import timezone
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
    def test_turn_meta_model_and_provider_are_serialized(self, session_client, create_user, workspace, session_url):
        """The model a turn ran on (and its provider id, stored on the message's
        turn_meta) is returned so a reload can draw the 'Switched to' line."""
        session_client.force_authenticate(user=create_user)
        session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "hi"}]},
            format="json",
        )
        from plane.db.models import CopilotMessage, CopilotSession

        session = CopilotSession.objects.filter(user=create_user, workspace=workspace, is_archived=False).first()
        assert session is not None
        CopilotMessage.objects.create(
            session=session,
            role=CopilotMessage.ROLE_ASSISTANT,
            content="hello",
            sequence=1,
            turn_meta={"model": "gpt-4o", "provider_id": "p-123"},
        )
        read = session_client.get(session_url)
        assistant = [m for m in read.data["messages"] if m["role"] == "assistant"][0]
        assert assistant["model"] == "gpt-4o"
        assert assistant["provider_id"] == "p-123"

    @pytest.mark.django_db
    def test_snapshot_save_keeps_the_model_and_provider(self, session_client, create_user, workspace, session_url):
        """A worker-saved message's model/provider survives the client's snapshot
        save (which deletes and recreates every message row)."""
        session_client.force_authenticate(user=create_user)
        from plane.db.models import CopilotMessage, CopilotSession

        session = CopilotSession.objects.filter(user=create_user, workspace=workspace, is_archived=False).first()
        if session is None:
            session_client.put(session_url, {"messages": [{"role": "user", "content": "hi"}]}, format="json")
            session = CopilotSession.objects.filter(user=create_user, workspace=workspace, is_archived=False).first()
        CopilotMessage.objects.create(
            session=session,
            role=CopilotMessage.ROLE_ASSISTANT,
            content="hello",
            sequence=1,
            turn_meta={"model": "gpt-4o", "provider_id": "p-123"},
        )

        # The client re-sends the transcript (with the model/provider it read back).
        saved = session_client.put(
            session_url,
            {
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "hello", "model": "gpt-4o", "provider_id": "p-123"},
                ]
            },
            format="json",
        )
        assert saved.status_code == status.HTTP_200_OK

        read = session_client.get(session_url)
        assistant = [m for m in read.data["messages"] if m["role"] == "assistant"][0]
        assert assistant["model"] == "gpt-4o"
        assert assistant["provider_id"] == "p-123"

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
    def test_a_reloaded_answer_knows_which_fences_are_visuals(
        self, session_client, create_user, workspace, session_url
    ):
        """A reload draws the same diagram the stream did.

        The fence layout is derived from the answer's own content, so nothing is
        stored twice and a plain answer round-trips exactly (the previous test).
        Only an assistant message carries it; a user's pasted code never does.
        """
        session_client.force_authenticate(user=create_user)
        answer = "Here is the flow.\n\n**The happy path**\n\n```mermaid\nflowchart TD\n  a --> b\n```"
        messages = [
            {"role": "user", "content": "```html\n<p>pasted</p>\n```"},
            {"role": "assistant", "content": answer},
        ]
        saved = session_client.put(session_url, {"messages": messages}, format="json")
        assert saved.status_code == status.HTTP_200_OK
        user_message, assistant_message = saved.data["messages"]
        assert "visuals" not in user_message
        assert assistant_message["content"] == answer
        assert assistant_message["visuals"] == [{"kind": "mermaid", "index": 0, "caption": "The happy path"}]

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
    def test_archive_via_patch_then_delete_removes_it(self, session_client, create_user, workspace, session_url):
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "hello"}]}, format="json")
        session_id = session_client.get(session_url).data["session_id"]

        archived = session_client.patch(detail_url(workspace, session_id), {"is_archived": True}, format="json")
        assert archived.status_code == status.HTTP_200_OK
        assert archived.data["is_archived"] is True
        # Messages survive archiving (non-destructive).
        assert archived.data["messages"] == [{"role": "user", "content": "hello"}]

        # Reopen (the only way to switch back), then DELETE removes it for good.
        reopened = session_client.patch(detail_url(workspace, session_id), {"is_archived": False}, format="json")
        assert reopened.data["is_archived"] is False
        removed = session_client.delete(detail_url(workspace, session_id))
        assert removed.status_code == status.HTTP_204_NO_CONTENT
        assert CopilotSession.objects.filter(pk=session_id).exists() is False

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


def _chat_rows(workspace, user, count):
    """Create ``count`` archived chats, each a moment after the last.

    ``updated_at`` is ``auto_now`` (it ignores whatever the object carries), so
    the rows get distinct timestamps by saving them one at a time.
    """
    rows = []
    for index in range(count):
        session = CopilotSession.objects.create(workspace=workspace, user=user, title=f"chat {index}", is_archived=True)
        # One message each: an empty chat is left out of the history list.
        CopilotMessage.objects.create(session=session, role=CopilotMessage.ROLE_USER, content=f"message {index}")
        rows.append(session)
        time.sleep(0.01)
    return rows


def _archive_chat(client, workspace, session_url, sessions_url, content):
    """Save one chat, then archive it as a past chat; returns its id."""
    client.put(session_url, {"messages": [{"role": "user", "content": content}]}, format="json")
    session_id = client.get(session_url).data["session_id"]
    client.post(sessions_url, format="json")
    return session_id


@pytest.mark.contract
class TestCopilotChatSearch:
    """Search matches a chat's title or anything said in it, case-insensitively."""

    @pytest.mark.django_db
    def test_search_matches_message_content(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        deployment = _archive_chat(
            session_client, workspace, session_url, sessions_url, "How is the OWNIT deployment going?"
        )
        _archive_chat(session_client, workspace, session_url, sessions_url, "Draft the Q1 retro")

        response = session_client.get(sessions_url, {"search": "deployment"})

        assert response.status_code == status.HTTP_200_OK
        assert [item["id"] for item in response.data["sessions"]] == [deployment]

    @pytest.mark.django_db
    def test_search_is_case_insensitive_and_finds_assistant_text(
        self, session_client, create_user, workspace, session_url, sessions_url
    ):
        session_client.force_authenticate(user=create_user)
        session_client.put(
            session_url,
            {
                "messages": [
                    {"role": "user", "content": "What is blocking us?"},
                    {"role": "assistant", "content": "Two DEPLOYMENTS are blocked on QA sign-off."},
                ]
            },
            format="json",
        )
        _archive_chat(session_client, workspace, session_url, sessions_url, "Unrelated chat")

        response = session_client.get(sessions_url, {"search": "deployments"})

        assert [item["title"] for item in response.data["sessions"]] == ["What is blocking us?"]

    @pytest.mark.django_db
    def test_search_matches_a_renamed_title(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        session_id = _archive_chat(session_client, workspace, session_url, sessions_url, "hello there")
        session_client.patch(detail_url(workspace, session_id), {"title": "Release train"}, format="json")

        response = session_client.get(sessions_url, {"search": "release train"})

        assert [item["id"] for item in response.data["sessions"]] == [session_id]

    @pytest.mark.django_db
    def test_search_without_matches_is_empty(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        _archive_chat(session_client, workspace, session_url, sessions_url, "first chat")

        response = session_client.get(sessions_url, {"search": "nothing-like-this"})

        assert response.data["sessions"] == []
        assert response.data["total"] == 0

    @pytest.mark.django_db
    def test_search_ignores_another_users_chats(
        self, session_client, create_user, workspace, session_url, sessions_url
    ):
        from plane.db.models import User, WorkspaceMember

        other = User.objects.create(email="copilot-search@example.com", username="copilotsearch")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=20, is_active=True)

        session_client.force_authenticate(user=other)
        _archive_chat(session_client, workspace, session_url, sessions_url, "secret zebra plan")

        session_client.force_authenticate(user=create_user)
        response = session_client.get(sessions_url, {"search": "zebra"})

        assert response.data["sessions"] == []


@pytest.mark.contract
class TestCopilotChatPaging:
    """The history list pages with ``limit``/``offset`` and never duplicates a row."""

    @pytest.mark.django_db
    def test_limit_and_offset_page_without_overlap(self, session_client, create_user, workspace, sessions_url):
        session_client.force_authenticate(user=create_user)
        _chat_rows(workspace, create_user, 5)

        first = session_client.get(sessions_url, {"limit": 2, "offset": 0})
        second = session_client.get(sessions_url, {"limit": 2, "offset": 2})
        last = session_client.get(sessions_url, {"limit": 2, "offset": 4})

        assert first.data["total"] == 5
        assert first.data["has_more"] is True
        assert len(first.data["sessions"]) == 2
        assert len(second.data["sessions"]) == 2
        assert last.data["has_more"] is False
        assert len(last.data["sessions"]) == 1
        ids = [item["id"] for page in (first, second, last) for item in page.data["sessions"]]
        assert len(ids) == len(set(ids)) == 5

    @pytest.mark.django_db
    def test_without_limit_the_whole_list_is_returned(self, session_client, create_user, workspace, sessions_url):
        session_client.force_authenticate(user=create_user)
        _chat_rows(workspace, create_user, 3)

        response = session_client.get(sessions_url)

        assert len(response.data["sessions"]) == 3
        assert response.data["total"] == 3
        assert "has_more" not in response.data

    @pytest.mark.django_db
    def test_limit_is_capped(self, session_client, create_user, workspace, sessions_url):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(sessions_url, {"limit": 5000})

        assert response.data["limit"] == 50

    @pytest.mark.django_db
    def test_invalid_paging_is_rejected(self, session_client, create_user, workspace, sessions_url):
        session_client.force_authenticate(user=create_user)

        assert session_client.get(sessions_url, {"limit": "abc"}).status_code == status.HTTP_400_BAD_REQUEST
        assert session_client.get(sessions_url, {"limit": 0}).status_code == status.HTTP_400_BAD_REQUEST
        assert session_client.get(sessions_url, {"offset": -1}).status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
class TestCopilotChatManagement:
    """Rename, pin and delete a past chat."""

    @pytest.mark.django_db
    def test_rename_sets_the_title_and_clearing_restores_the_auto_title(
        self, session_client, create_user, workspace, session_url, sessions_url
    ):
        session_client.force_authenticate(user=create_user)
        session_id = _archive_chat(session_client, workspace, session_url, sessions_url, "original question")

        renamed = session_client.patch(detail_url(workspace, session_id), {"title": "  Shipping plan  "}, format="json")
        assert renamed.status_code == status.HTTP_200_OK
        assert renamed.data["title"] == "Shipping plan"
        listed = {item["id"]: item for item in session_client.get(sessions_url).data["sessions"]}
        assert listed[session_id]["title"] == "Shipping plan"

        # Clearing the title falls back to the automatic one, not "Untitled".
        cleared = session_client.patch(detail_url(workspace, session_id), {"title": ""}, format="json")
        assert cleared.data["title"] == "original question"

    @pytest.mark.django_db
    def test_rename_does_not_advance_the_concurrency_version(
        self, session_client, create_user, workspace, session_url, sessions_url
    ):
        """A rename is not a transcript write, so an open chat's next save still matches."""
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "hi"}]}, format="json")
        active = session_client.get(session_url).data
        session_client.post(sessions_url, format="json")
        session_id = active["session_id"]
        version = CopilotSession.objects.get(pk=session_id).version

        session_client.patch(detail_url(workspace, session_id), {"title": "renamed"}, format="json")

        assert CopilotSession.objects.get(pk=session_id).version == version

    @pytest.mark.django_db
    def test_non_string_title_is_rejected(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        session_id = _archive_chat(session_client, workspace, session_url, sessions_url, "hi")

        response = session_client.patch(detail_url(workspace, session_id), {"title": 42}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_pinned_chats_sort_first(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        oldest = _archive_chat(session_client, workspace, session_url, sessions_url, "oldest")
        time.sleep(0.2)
        _archive_chat(session_client, workspace, session_url, sessions_url, "newest")

        listed = session_client.get(sessions_url).data["sessions"]
        assert listed[0]["title"] == "newest"
        pinned_id = oldest

        pinned = session_client.patch(detail_url(workspace, oldest), {"is_pinned": True}, format="json")
        assert pinned.status_code == status.HTTP_200_OK
        assert pinned.data["is_pinned"] is True

        listed = session_client.get(sessions_url).data["sessions"]
        assert listed[0]["id"] == oldest
        assert listed[0]["is_pinned"] is True

        # Unpinning puts it back in activity order, and the last edited chat is
        # the one just edited.
        session_client.patch(detail_url(workspace, pinned_id), {"is_pinned": False}, format="json")
        listed = session_client.get(sessions_url).data["sessions"]
        assert listed[0]["id"] == pinned_id
        assert listed[0]["is_pinned"] is False

    @pytest.mark.django_db
    def test_non_boolean_pin_is_rejected(self, session_client, create_user, workspace, session_url, sessions_url):
        session_client.force_authenticate(user=create_user)
        session_id = _archive_chat(session_client, workspace, session_url, sessions_url, "hi")

        response = session_client.patch(detail_url(workspace, session_id), {"is_pinned": "yes"}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_delete_removes_the_chat_and_its_messages(
        self, session_client, create_user, workspace, session_url, sessions_url
    ):
        session_client.force_authenticate(user=create_user)
        session_id = _archive_chat(session_client, workspace, session_url, sessions_url, "to be deleted")
        assert CopilotMessage.objects.filter(session_id=session_id).count() == 1

        response = session_client.delete(detail_url(workspace, session_id))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert CopilotSession.objects.filter(pk=session_id).exists() is False
        assert CopilotMessage.objects.filter(session_id=session_id).count() == 0
        assert session_id not in [item["id"] for item in session_client.get(sessions_url).data["sessions"]]

    @pytest.mark.django_db
    def test_deleting_the_active_chat_leaves_no_active_session(
        self, session_client, create_user, workspace, session_url
    ):
        """The next get or save starts a fresh chat rather than resurrecting it."""
        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "live chat"}]}, format="json")
        session_id = session_client.get(session_url).data["session_id"]

        assert session_client.delete(detail_url(workspace, session_id)).status_code == status.HTTP_204_NO_CONTENT

        assert session_client.get(session_url).data["session_id"] is None
        saved = session_client.put(session_url, {"messages": [{"role": "user", "content": "new"}]}, format="json")
        assert saved.status_code == status.HTTP_200_OK
        assert saved.data["session_id"] != session_id

    @pytest.mark.django_db
    def test_delete_keeps_the_proposals_in_the_change_history(
        self, session_client, create_user, workspace, session_url
    ):
        """A chat's applied changes survive the chat being deleted, detached."""
        from plane.db.models import CopilotProposal

        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "do it"}]}, format="json")
        session_id = session_client.get(session_url).data["session_id"]
        # The proposal's message goes with the chat (CASCADE); its own audit row
        # must not, so the change history still explains what the chat changed.
        proposal = CopilotProposal.objects.create(
            workspace=workspace,
            user=create_user,
            session_id=session_id,
            tool="update_work_item",
            status=CopilotProposal.STATUS_APPLIED,
            expires_at=timezone.now(),
        )
        assert CopilotMessage.objects.filter(session_id=session_id).exists()

        session_client.delete(detail_url(workspace, session_id))

        kept = CopilotProposal.objects.get(pk=proposal.pk)
        assert kept.session_id is None
        assert kept.status == CopilotProposal.STATUS_APPLIED
        history = session_client.get(reverse("copilot-change-history", kwargs={"slug": workspace.slug}))
        assert history.status_code == status.HTTP_200_OK

    @pytest.mark.django_db
    def test_delete_another_users_chat_is_not_found(self, session_client, create_user, workspace, session_url):
        from plane.db.models import User, WorkspaceMember

        other = User.objects.create(email="copilot-other3@example.com", username="copilotother3")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=20, is_active=True)

        session_client.force_authenticate(user=create_user)
        session_client.put(session_url, {"messages": [{"role": "user", "content": "private"}]}, format="json")
        session_id = session_client.get(session_url).data["session_id"]

        session_client.force_authenticate(user=other)
        assert session_client.delete(detail_url(workspace, session_id)).status_code == status.HTTP_404_NOT_FOUND
        # And the owner's chat is untouched.
        assert CopilotSession.objects.filter(pk=session_id).exists()

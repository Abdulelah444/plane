# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Thumbs feedback on copilot messages, and the workspace admins' list.

Covers the "measure quality before shipping changes" surface: a user rates an
assistant message up or down (keyed by the message's stable client id), the
server stores it with the turn's trace id and a content preview, the session
payload restores the pressed thumb on reload, and admins list every rating.
"""

from uuid import uuid4

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import CopilotFeedback, CopilotMessage, CopilotSession, User


def _assistant_message(workspace, user, *, client_id="msg-1", trace_id="0123456789abcdef0123456789abcdef"):
    session = CopilotSession.objects.create(workspace=workspace, user=user)
    message = CopilotMessage.objects.create(
        session=session,
        role=CopilotMessage.ROLE_ASSISTANT,
        content="Here is a full answer to your question.",
        sequence=0,
        client_id=client_id,
        trace_id=trace_id,
    )
    return session, message


@pytest.mark.contract
class TestCopilotFeedbackSubmit:
    @pytest.mark.django_db
    def test_a_rating_is_saved_with_trace_id(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session, _ = _assistant_message(workspace, create_user, trace_id="trace-1234")

        response = session_client.post(
            reverse("copilot-feedback", kwargs={"slug": workspace.slug}),
            {"session_id": str(session.id), "message_id": "msg-1", "rating": "up"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["rating"] == "up"
        saved = CopilotFeedback.objects.get(session=session, user=create_user, client_message_id="msg-1")
        assert saved.trace_id == "trace-1234"
        assert saved.rating == CopilotFeedback.RATING_UP
        assert "answer" in saved.message_preview
        assert str(saved.message_id) == _assistant_message_ref(session)

    @pytest.mark.django_db
    def test_sending_the_same_rating_again_clears_it(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session, _ = _assistant_message(workspace, create_user)
        url = reverse("copilot-feedback", kwargs={"slug": workspace.slug})
        body = {"session_id": str(session.id), "message_id": "msg-1", "rating": "up"}

        first = session_client.post(url, body, format="json")
        assert first.status_code == status.HTTP_201_CREATED

        second = session_client.post(url, body, format="json")
        assert second.status_code == status.HTTP_200_OK
        assert second.data["rating"] is None
        assert not CopilotFeedback.objects.filter(
            session=session, user=create_user, client_message_id="msg-1"
        ).exists()

    @pytest.mark.django_db
    def test_a_rating_can_change_up_to_down(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session, _ = _assistant_message(workspace, create_user)
        url = reverse("copilot-feedback", kwargs={"slug": workspace.slug})

        session_client.post(url, {"session_id": str(session.id), "message_id": "msg-1", "rating": "up"}, format="json")
        response = session_client.post(
            url, {"session_id": str(session.id), "message_id": "msg-1", "rating": "down"}, format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["rating"] == "down"
        assert CopilotFeedback.objects.get(client_message_id="msg-1").rating == CopilotFeedback.RATING_DOWN

    @pytest.mark.django_db
    def test_an_invalid_rating_is_refused(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session, _ = _assistant_message(workspace, create_user)

        response = session_client.post(
            reverse("copilot-feedback", kwargs={"slug": workspace.slug}),
            {"session_id": str(session.id), "message_id": "msg-1", "rating": "maybe"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "rating" in response.data["error"]

    @pytest.mark.django_db
    def test_session_payload_restores_the_thumbs_on_reload(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session, _ = _assistant_message(workspace, create_user, trace_id="trace-5678")
        session_client.post(
            reverse("copilot-feedback", kwargs={"slug": workspace.slug}),
            {"session_id": str(session.id), "message_id": "msg-1", "rating": "up"},
            format="json",
        )

        response = session_client.get(
            reverse("copilot-session-detail", kwargs={"slug": workspace.slug, "session_id": str(session.id)})
        )

        assert response.status_code == status.HTTP_200_OK
        message = response.data["messages"][0]
        assert message["id"] == "msg-1"
        assert message["trace_id"] == "trace-5678"
        assert message["feedback"] == {"rating": "up", "note": ""}


@pytest.mark.contract
class TestCopilotSnapshotRoundTrip:
    @pytest.mark.django_db
    def test_snapshot_round_trips_message_id_and_trace_id(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.put(
            reverse("copilot-session", kwargs={"slug": workspace.slug}),
            {
                "version": 0,
                "messages": [
                    {"role": "user", "content": "hello", "id": "u-1"},
                    {"role": "assistant", "content": "hi there", "id": "a-1", "trace_id": "deadbeef"},
                ],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        messages = response.data["messages"]
        assert [m["id"] for m in messages] == ["u-1", "a-1"]
        assert messages[1]["trace_id"] == "deadbeef"


@pytest.mark.contract
class TestCopilotFeedbackList:
    @pytest.mark.django_db
    def test_admin_lists_ratings_newest_first(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session, _ = _assistant_message(workspace, create_user, trace_id="trace-9999")
        session_client.post(
            reverse("copilot-feedback", kwargs={"slug": workspace.slug}),
            {"session_id": str(session.id), "message_id": "msg-1", "rating": "down", "note": "hallucinated"},
            format="json",
        )

        response = session_client.get(reverse("copilot-feedback-list", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        rows = response.data["feedback"]
        assert len(rows) == 1
        assert rows[0]["rating"] == "down"
        assert rows[0]["note"] == "hallucinated"
        assert rows[0]["trace_id"] == "trace-9999"
        assert rows[0]["message_id"] == "msg-1"
        assert rows[0]["user"]["email"] == create_user.email
        assert "answer" in rows[0]["message_preview"]

    @pytest.mark.django_db
    def test_a_non_admin_cannot_see_the_feedback_list(self, session_client, workspace):
        from plane.db.models import WorkspaceMember

        member = User.objects.create(email=f"member-{uuid4().hex[:8]}@example.com", username=f"m-{uuid4().hex[:6]}")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)
        session_client.force_authenticate(user=member)

        response = session_client.get(reverse("copilot-feedback-list", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_403_FORBIDDEN


def _assistant_message_ref(session):
    return str(CopilotMessage.objects.get(session=session, client_id="msg-1").id)
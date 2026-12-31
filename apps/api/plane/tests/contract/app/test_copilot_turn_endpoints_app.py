# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The background turn's HTTP surface: start, cancel, and resume-by-id events.

These pin that ``stream/`` now returns a turn id instead of holding the model
loop open, that cancel sets a flag rather than killing anything, and that the
events endpoint streams from the turn's Redis stream.
"""

import json
from types import SimpleNamespace

import pytest
from django.urls import reverse
from rest_framework import status

from plane.app.views import ai_copilot as view_module
from plane.db.models import CopilotTurn


@pytest.mark.contract
class TestCopilotTurnEndpoints:
    @pytest.mark.django_db
    def test_stream_creates_a_turn_and_returns_its_id(self, session_client, create_user, workspace, monkeypatch, mock_celery):
        monkeypatch.setattr(
            view_module, "require_personal_provider", lambda user, task=None: SimpleNamespace(api_key="k")
        )
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-stream", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hello"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert "turn_id" in response.data
        turn = CopilotTurn.objects.get(pk=response.data["turn_id"])
        assert turn.kind == CopilotTurn.KIND_PROPOSE
        assert turn.status == CopilotTurn.STATUS_RUNNING
        assert turn.user_id == create_user.id

    @pytest.mark.django_db
    def test_stream_resolves_a_picked_provider_and_stores_its_id(
        self, session_client, create_user, workspace, monkeypatch, mock_celery
    ):
        """A ``provider_id`` from the model picker overrides the default and is
        stored on the turn payload so the worker runs that model."""
        from plane.license.utils.encryption import encrypt_data
        from plane.db.models import UserAIProvider

        provider = UserAIProvider.objects.create(
            user=create_user,
            label="Picked",
            kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
            base_url="https://api.openai.com/v1",
            model="gpt-4o-mini",
            api_key_encrypted=encrypt_data("sk-test-0123456789"),
        )
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-stream", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hello"}], "provider_id": str(provider.id)},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        turn = CopilotTurn.objects.get(pk=response.data["turn_id"])
        assert turn.payload.get("provider_id") == str(provider.id)

    @pytest.mark.django_db
    def test_stream_refuses_an_unknown_provider_id(self, session_client, create_user, workspace, monkeypatch, mock_celery):
        monkeypatch.setattr(
            view_module, "require_personal_provider", lambda user, task=None: SimpleNamespace(api_key="k")
        )
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-stream", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hello"}], "provider_id": "00000000-0000-0000-0000-000000000000"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["code"] == "provider_not_found"

    @pytest.mark.django_db
    def test_cancel_sets_a_flag_for_a_running_turn(self, session_client, create_user, workspace, monkeypatch):
        turn = CopilotTurn.objects.create(
            workspace=workspace,
            user=create_user,
            kind=CopilotTurn.KIND_PROPOSE,
            payload={"messages": [{"role": "user", "content": "hi"}]},
        )
        session_client.force_authenticate(user=create_user)

        cancelled = {}
        monkeypatch.setattr("plane.utils.copilot_turn_stream.redis_client", lambda: object())
        monkeypatch.setattr(
            "plane.utils.copilot_turn_stream.set_cancelled", lambda redis, turn_id: cancelled.setdefault(turn_id, True)
        )

        response = session_client.post(
            reverse("copilot-turn-cancel", kwargs={"slug": workspace.slug, "turn_id": turn.id}),
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert cancelled == {str(turn.id): True}

    @pytest.mark.django_db
    def test_events_for_another_users_turn_are_refused(self, session_client, create_user, workspace):
        from plane.db.models import User, WorkspaceMember

        owner = create_user
        outsider = User.objects.create(email="out@example.com", username="out-sider", display_name="Outsider")
        # A member (so permission passes) who is not the turn's owner.
        WorkspaceMember.objects.create(workspace=workspace, member=outsider, role=15, is_active=True)
        turn = CopilotTurn.objects.create(
            workspace=workspace,
            user=owner,
            kind=CopilotTurn.KIND_PROPOSE,
            payload={"messages": []},
        )
        session_client.force_authenticate(user=outsider)

        response = session_client.get(
            reverse("copilot-turn-events", kwargs={"slug": workspace.slug, "turn_id": turn.id}),
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_events_streams_from_the_redis_stream_with_replay_id(self, session_client, create_user, workspace, monkeypatch):
        turn = CopilotTurn.objects.create(
            workspace=workspace,
            user=create_user,
            kind=CopilotTurn.KIND_PROPOSE,
            payload={"messages": [{"role": "user", "content": "hi"}]},
            status=CopilotTurn.STATUS_DONE,
        )
        session_client.force_authenticate(user=create_user)

        seen_last_id = {}
        monkeypatch.setattr("plane.utils.copilot_turn_stream.redis_client", lambda: object())

        # The view reads with the blocking reader (it wakes on each new entry
        # rather than polling), so that is the seam to stand in for here.
        def fake_read(redis, turn_id, last_id=None, **_kwargs):
            seen_last_id["last_id"] = last_id
            return [("5-0", {"type": "text_delta", "text": "hi"}), ("6-0", {"type": "done", "proposed": []})]

        monkeypatch.setattr("plane.utils.copilot_turn_stream.read_events_after", fake_read)

        response = session_client.get(
            reverse("copilot-turn-events", kwargs={"slug": workspace.slug, "turn_id": turn.id}),
            {"last_id": "4-0"},
        )
        body = b"".join(c.encode() if isinstance(c, str) else c for c in response.streaming_content).decode()

        assert seen_last_id["last_id"] == "4-0"
        assert "id: 5-0" in body
        assert "text_delta" in body
        assert "id: 6-0" in body
        assert "done" in body
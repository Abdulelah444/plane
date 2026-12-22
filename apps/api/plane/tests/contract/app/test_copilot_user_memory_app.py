# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Personal copilot memory is a per-user, per-workspace store.

The endpoints expose CRUD plus a clear-all, and must never let one member read,
edit or delete another member's memories. Turning memory off is a settings
field, not a delete.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import CopilotUserMemory, UserCopilotSettings


@pytest.mark.contract
class TestCopilotUserMemoryEndpoint:
    @pytest.mark.django_db
    def test_list_starts_empty(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("copilot-user-memory", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data == {"memories": [], "memory_enabled": True}

    @pytest.mark.django_db
    def test_create_reads_back(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-user-memory", kwargs={"slug": workspace.slug}),
            {"text": "You like short summaries", "source_message": "asked for a summary"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["text"] == "You like short summaries"
        assert CopilotUserMemory.objects.filter(user=create_user, workspace=workspace).count() == 1

    @pytest.mark.django_db
    def test_create_requires_text(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-user-memory", kwargs={"slug": workspace.slug}), {"text": "   "}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_patch_edits_text(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        memory = CopilotUserMemory.objects.create(user=create_user, workspace=workspace, text="old")

        response = session_client.patch(
            reverse("copilot-user-memory-detail", kwargs={"slug": workspace.slug, "memory_id": memory.id}),
            {"text": "edited"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        memory.refresh_from_db()
        assert memory.text == "edited"

    @pytest.mark.django_db
    def test_delete_removes_one(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        memory = CopilotUserMemory.objects.create(user=create_user, workspace=workspace, text="drop me")

        response = session_client.delete(
            reverse("copilot-user-memory-detail", kwargs={"slug": workspace.slug, "memory_id": memory.id})
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert CopilotUserMemory.objects.filter(user=create_user, workspace=workspace).count() == 0

    @pytest.mark.django_db
    def test_clear_removes_all(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        CopilotUserMemory.objects.create(user=create_user, workspace=workspace, text="one")
        CopilotUserMemory.objects.create(user=create_user, workspace=workspace, text="two")

        response = session_client.delete(reverse("copilot-user-memory-clear", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert CopilotUserMemory.objects.filter(user=create_user, workspace=workspace).count() == 0

    @pytest.mark.django_db
    def test_is_isolated_per_user(self, session_client, create_user, workspace):
        from plane.db.models import User, WorkspaceMember

        stranger = User.objects.create(email="stranger-memory@example.com", username="strangermemory")
        WorkspaceMember.objects.create(workspace=workspace, member=stranger, role=15)
        theirs = CopilotUserMemory.objects.create(user=stranger, workspace=workspace, text="their note")

        session_client.force_authenticate(user=create_user)

        listed = session_client.get(reverse("copilot-user-memory", kwargs={"slug": workspace.slug}))
        assert listed.status_code == status.HTTP_200_OK
        assert listed.data["memories"] == []

        edit = session_client.patch(
            reverse("copilot-user-memory-detail", kwargs={"slug": workspace.slug, "memory_id": theirs.id}),
            {"text": "hijacked"},
            format="json",
        )
        assert edit.status_code == status.HTTP_404_NOT_FOUND
        theirs.refresh_from_db()
        assert theirs.text == "their note"

    @pytest.mark.django_db
    def test_turn_memory_off_via_settings(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(reverse("user-copilot-settings"), {"memory_enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["memory_enabled"] is False
        assert UserCopilotSettings.objects.get(user=create_user).memory_enabled is False

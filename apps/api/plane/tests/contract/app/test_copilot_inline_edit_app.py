# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The inline-edit endpoint backs the editor's Notion-style AI surfaces.

It is workspace-scoped (``slug`` only), runs on the user's own provider, and
validates its own payload before ever touching the model. These tests pin the
contract: a bad task is refused, a missing provider is named, and a non-member
is refused by the permission layer rather than a KeyError.
"""

import pytest
from django.urls import reverse
from rest_framework import status


@pytest.mark.contract
class TestCopilotInlineEditEndpoint:
    @pytest.mark.django_db
    def test_rejects_an_unknown_task(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-inline-edit", kwargs={"slug": workspace.slug}),
            {"task": "not-a-real-task"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "task must be one of" in response.data.get("error", "")

    @pytest.mark.django_db
    def test_reaches_provider_resolution_not_keyerror(self, session_client, create_user, workspace):
        """Without a configured provider the reply names the provider, not a KeyError."""
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-inline-edit", kwargs={"slug": workspace.slug}),
            {"task": "improve", "selection": "hello"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "provider" in response.data.get("error", "").lower()
        assert response.data.get("error") != "The required key does not exist."

    @pytest.mark.django_db
    def test_non_member_is_refused_by_permission(self, session_client):
        from plane.db.models import User

        outsider = User.objects.create(email="outsider-inline@example.com", username="outsider-inline")
        session_client.force_authenticate(user=outsider)

        response = session_client.post(
            reverse("copilot-inline-edit", kwargs={"slug": "some-workspace"}),
            {"task": "improve", "selection": "hi"},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.data.get("error") != "The required key does not exist."
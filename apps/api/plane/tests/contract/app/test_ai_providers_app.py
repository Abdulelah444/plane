# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Providers are per-user resources.

The secret-handling guarantees here are the ones a regression would silently
break: a stored key must never be returned, and one user must never be able to
read, edit or delete another user's provider.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import UserAIProvider
from plane.license.utils.encryption import decrypt_data

PROVIDER_PAYLOAD = {
    "label": "Local Ollama",
    "kind": "local",
    "base_url": "http://localhost:11434/v1",
    "model": "qwen2.5:14b",
    "api_key": "local-secret",
    "task_overrides": ["chat"],
    "is_default": True,
}


@pytest.mark.contract
class TestUserAIProviderEndpoint:
    @pytest.mark.django_db
    def test_create_provider_encrypts_key_and_hides_it(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        url = reverse("user-ai-providers")

        response = session_client.post(url, PROVIDER_PAYLOAD, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert "api_key" not in response.data
        assert response.data["has_key"] is True

        provider = UserAIProvider.objects.get(pk=response.data["id"])
        # Ciphertext at rest, and it decrypts back to what was sent.
        assert provider.api_key_encrypted != "local-secret"
        assert decrypt_data(provider.api_key_encrypted) == "local-secret"

    @pytest.mark.django_db
    def test_local_base_url_is_accepted(self, session_client, create_user):
        """Local model servers are supported on purpose."""
        session_client.force_authenticate(user=create_user)

        response = session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["base_url"] == "http://localhost:11434/v1"

    @pytest.mark.django_db
    def test_create_requires_a_key(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        payload = {**PROVIDER_PAYLOAD}
        payload.pop("api_key")

        response = session_client.post(reverse("user-ai-providers"), payload, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "api_key" in response.data

    @pytest.mark.django_db
    def test_update_without_key_keeps_the_stored_one(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json").data

        response = session_client.patch(
            reverse("user-ai-provider", kwargs={"provider_id": created["id"]}),
            {"model": "llama3.1:8b"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        provider = UserAIProvider.objects.get(pk=created["id"])
        assert provider.model == "llama3.1:8b"
        assert decrypt_data(provider.api_key_encrypted) == "local-secret"

    @pytest.mark.django_db
    def test_one_default_per_user(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json")

        second = {**PROVIDER_PAYLOAD, "label": "OpenRouter", "is_default": True, "task_overrides": []}
        response = session_client.post(reverse("user-ai-providers"), second, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        defaults = UserAIProvider.objects.filter(user=create_user, is_default=True)
        assert defaults.count() == 1
        assert defaults.first().label == "OpenRouter"

    @pytest.mark.django_db
    def test_users_only_see_their_own_providers(self, session_client, create_user):
        other = UserAIProvider.objects.create(
            user=create_user,
            label="Mine",
            model="m",
            base_url="https://example.com/v1",
            api_key_encrypted="x",
        )
        # A different user, created directly to keep the fixture surface small.
        from plane.db.models import User

        stranger = User.objects.create(email="stranger@example.com", username="stranger")
        UserAIProvider.objects.create(
            user=stranger,
            label="Theirs",
            model="m",
            base_url="https://example.com/v1",
            api_key_encrypted="y",
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.get(reverse("user-ai-providers"))

        assert response.status_code == status.HTTP_200_OK
        returned = {str(provider["id"]) for provider in response.data}
        assert returned == {str(other.id)}
        assert all(provider["label"] != "Theirs" for provider in response.data)

    @pytest.mark.django_db
    def test_cannot_read_another_users_provider(self, session_client, create_user):
        from plane.db.models import User

        stranger = User.objects.create(email="stranger2@example.com", username="stranger2")
        theirs = UserAIProvider.objects.create(
            user=stranger,
            label="Theirs",
            model="m",
            base_url="https://example.com/v1",
            api_key_encrypted="y",
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.get(reverse("user-ai-provider", kwargs={"provider_id": theirs.id}))

        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_cannot_delete_another_users_provider(self, session_client, create_user):
        from plane.db.models import User

        stranger = User.objects.create(email="stranger3@example.com", username="stranger3")
        theirs = UserAIProvider.objects.create(
            user=stranger,
            label="Theirs",
            model="m",
            base_url="https://example.com/v1",
            api_key_encrypted="y",
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.delete(reverse("user-ai-provider", kwargs={"provider_id": theirs.id}))

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert UserAIProvider.objects.filter(pk=theirs.id).exists()

    @pytest.mark.django_db
    def test_delete_is_soft(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json").data

        response = session_client.delete(reverse("user-ai-provider", kwargs={"provider_id": created["id"]}))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        provider = UserAIProvider.all_objects.get(pk=created["id"])
        assert provider.deleted_at is not None

    @pytest.mark.django_db
    def test_status_reports_no_ai_without_a_provider(self, session_client, create_user):
        """The instance key is not the only route to AI; this endpoint is per-user."""
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("user-ai-status"))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["is_ai_configured"] is False
        assert response.data["provider_count"] == 0

    @pytest.mark.django_db
    def test_status_reports_ai_once_the_user_has_a_provider(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json")

        response = session_client.get(reverse("user-ai-status"))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["is_ai_configured"] is True
        assert response.data["provider_count"] == 1

    @pytest.mark.django_db
    def test_status_ignores_another_users_provider(self, session_client, create_user):
        from plane.db.models import User

        stranger = User.objects.create(email="stranger-status@example.com", username="strangerstatus")
        UserAIProvider.objects.create(
            user=stranger,
            label="Theirs",
            model="m",
            base_url="https://example.com/v1",
            api_key_encrypted="y",
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.get(reverse("user-ai-status"))

        assert response.data["is_ai_configured"] is False
        assert response.data["provider_count"] == 0

    @pytest.mark.django_db
    def test_unknown_task_override_is_rejected(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        payload = {**PROVIDER_PAYLOAD, "task_overrides": ["not-a-task"]}

        response = session_client.post(reverse("user-ai-providers"), payload, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "task_overrides" in response.data

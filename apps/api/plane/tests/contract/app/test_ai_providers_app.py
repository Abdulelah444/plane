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

from plane.db.models import UserAIProvider, UserCopilotSettings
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
    def test_models_endpoint_uses_the_stored_key_and_hides_it(self, session_client, create_user, monkeypatch):
        """The UI must never have to send a secret back to list models."""
        session_client.force_authenticate(user=create_user)
        created = session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json").data

        captured = {}

        def fake_discover(base_url, api_key):
            captured["base_url"] = base_url
            captured["api_key"] = api_key
            return {"models": ["qwen2.5:14b"], "error": None}

        monkeypatch.setattr("plane.app.views.ai.discover_models", fake_discover)

        response = session_client.post(
            reverse("user-ai-provider-models"), {"provider_id": created["id"]}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["models"] == ["qwen2.5:14b"]
        # The stored (decrypted) key was used, and the body carried no key.
        assert captured["api_key"] == "local-secret"
        assert "api_key" not in response.data

    @pytest.mark.django_db
    def test_models_endpoint_accepts_an_unsaved_provider(self, session_client, create_user, monkeypatch):
        session_client.force_authenticate(user=create_user)
        captured = {}

        def fake_discover(base_url, api_key):
            captured.update({"base_url": base_url, "api_key": api_key})
            return {"models": [], "error": "Could not reach this endpoint."}

        monkeypatch.setattr("plane.app.views.ai.discover_models", fake_discover)

        response = session_client.post(
            reverse("user-ai-provider-models"),
            {"base_url": "http://localhost:11434/v1", "api_key": "sk-live"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert captured["api_key"] == "sk-live"
        # Discovery failures are reported, not raised, so the form can still
        # accept a hand-typed model.
        assert response.data["error"]

    @pytest.mark.django_db
    def test_models_endpoint_requires_a_base_url(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(reverse("user-ai-provider-models"), {}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_models_endpoint_cannot_probe_another_users_provider(self, session_client, create_user, monkeypatch):
        from plane.db.models import User

        stranger = User.objects.create(email="stranger-probe@example.com", username="strangerprobe")
        theirs = UserAIProvider.objects.create(
            user=stranger,
            label="Theirs",
            model="m",
            base_url="https://example.com/v1",
            api_key_encrypted="y",
        )

        calls = []
        monkeypatch.setattr(
            "plane.app.views.ai.discover_models", lambda *a, **k: calls.append(a) or {"models": [], "error": None}
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.post(reverse("user-ai-provider-models"), {"provider_id": theirs.id}, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        # Nothing was sent to a stranger's endpoint.
        assert calls == []

    @pytest.mark.django_db
    def test_test_endpoint_reports_the_completion_result(self, session_client, create_user, monkeypatch):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json").data

        monkeypatch.setattr(
            "plane.app.views.ai.test_provider",
            lambda base_url, api_key, model: {"ok": True, "error": None, "latency_ms": 42, "message": "ok"},
        )

        response = session_client.post(reverse("user-ai-provider-test"), {"provider_id": created["id"]}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["ok"] is True
        assert response.data["latency_ms"] == 42

    @pytest.mark.django_db
    def test_test_endpoint_returns_200_with_a_failure_payload(self, session_client, create_user, monkeypatch):
        """A failed test is a normal result, not an HTTP error."""
        session_client.force_authenticate(user=create_user)
        monkeypatch.setattr(
            "plane.app.views.ai.test_provider",
            lambda base_url, api_key, model: {
                "ok": False,
                "error": "The API key was rejected by this endpoint.",
                "latency_ms": None,
                "message": None,
            },
        )

        response = session_client.post(
            reverse("user-ai-provider-test"),
            {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "api_key": "sk-bad"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["ok"] is False
        assert "API key was rejected" in response.data["error"]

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
        assert response.data["is_personal_provider_configured"] is False
        assert response.data["provider_count"] == 0

    @pytest.mark.django_db
    def test_status_reports_ai_once_the_user_has_a_provider(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        session_client.post(reverse("user-ai-providers"), PROVIDER_PAYLOAD, format="json")

        response = session_client.get(reverse("user-ai-status"))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["is_ai_configured"] is True
        assert response.data["is_personal_provider_configured"] is True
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
        assert response.data["is_personal_provider_configured"] is False
        assert response.data["provider_count"] == 0

    @pytest.mark.django_db
    def test_background_agents_is_an_allowed_task_override(self, session_client, create_user):
        """``agents`` is accepted, so a provider can be pinned to background work."""
        session_client.force_authenticate(user=create_user)
        payload = {**PROVIDER_PAYLOAD, "task_overrides": ["chat", "agents"]}

        response = session_client.post(reverse("user-ai-providers"), payload, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert set(response.data["task_overrides"]) == {"chat", "agents"}

    @pytest.mark.django_db
    def test_unknown_task_override_is_rejected(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        payload = {**PROVIDER_PAYLOAD, "task_overrides": ["not-a-task"]}

        response = session_client.post(reverse("user-ai-providers"), payload, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "task_overrides" in response.data


SURFACE_DEFAULTS = {
    # Every inline surface of an answer: the admin allow switch and the person's
    # own switch. Missing means never set, so each defaults ON for a new user.
    "rich_results_workspace_enabled": True,
    "rich_results_enabled": True,
    "sources_workspace_enabled": True,
    "sources_enabled": True,
    "insert_into_page_workspace_enabled": True,
    "insert_into_page_enabled": True,
    # The "one click away" entry points (Ask-copilot headers, row menus, Power-K,
    # comment actions, create-form suggestions, the launcher).
    "inline_entries_workspace_enabled": True,
    "inline_entries_enabled": True,
    # The four places inline AI writes for you (card 52).
    "comments_workspace_enabled": True,
    "comments_enabled": True,
    "create_form_workspace_enabled": True,
    "create_form_enabled": True,
    "intake_workspace_enabled": True,
    "intake_enabled": True,
    "chat_slash_workspace_enabled": True,
    "chat_slash_enabled": True,
}


@pytest.mark.contract
class TestUserCopilotSettingsEndpoint:
    """The window-mode preference is per user, not per workspace."""

    @pytest.mark.django_db
    def test_defaults_to_docked_right_before_first_save(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("user-copilot-settings"))

        assert response.status_code == status.HTTP_200_OK
        assert response.data == {
            "mode": "docked",
            "dock_side": "right",
            "always_show_diffs": True,
            "memory_enabled": True,
            "inline_edits_enabled": True,
            "selection_suggestions_enabled": True,
            # The live "Thinking" block collapses once it ends by default.
            "reasoning_display": "collapsed",
            **SURFACE_DEFAULTS,
        }
        # A read must not create a row.
        assert UserCopilotSettings.objects.filter(user=create_user).count() == 0

    @pytest.mark.django_db
    def test_patch_persists_and_returns_the_saved_value(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(reverse("user-copilot-settings"), {"mode": "floating"}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data == {
            "mode": "floating",
            "dock_side": "right",
            "always_show_diffs": True,
            "memory_enabled": True,
            "inline_edits_enabled": True,
            "selection_suggestions_enabled": True,
            # The live "Thinking" block collapses once it ends by default.
            "reasoning_display": "collapsed",
            **SURFACE_DEFAULTS,
        }
        assert UserCopilotSettings.objects.get(user=create_user).mode == "floating"

    @pytest.mark.django_db
    def test_patch_dock_side_keeps_mode(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)
        session_client.patch(reverse("user-copilot-settings"), {"mode": "docked", "dock_side": "left"}, format="json")

        response = session_client.get(reverse("user-copilot-settings"))

        assert response.status_code == status.HTTP_200_OK
        assert response.data == {
            "mode": "docked",
            "dock_side": "left",
            "always_show_diffs": True,
            "memory_enabled": True,
            "inline_edits_enabled": True,
            "selection_suggestions_enabled": True,
            # The live "Thinking" block collapses once it ends by default.
            "reasoning_display": "collapsed",
            **SURFACE_DEFAULTS,
        }

    @pytest.mark.django_db
    def test_rejects_an_unknown_mode(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(reverse("user-copilot-settings"), {"mode": "sideways"}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_is_isolated_per_user(self, session_client, create_user):
        from plane.db.models import User

        stranger = User.objects.create(email="stranger-settings@example.com", username="strangersettings")
        UserCopilotSettings.objects.create(user=stranger, mode="floating", dock_side="left")

        session_client.force_authenticate(user=create_user)
        response = session_client.get(reverse("user-copilot-settings"))

        # The other user's floating/left preference never leaks into this user's default.
        assert response.data == {
            "mode": "docked",
            "dock_side": "right",
            "always_show_diffs": True,
            "memory_enabled": True,
            "inline_edits_enabled": True,
            "selection_suggestions_enabled": True,
            # The live "Thinking" block collapses once it ends by default.
            "reasoning_display": "collapsed",
            **SURFACE_DEFAULTS,
        }

    @pytest.mark.django_db
    def test_surface_switches_persist_per_person(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("user-copilot-settings"),
            {
                "rich_results_enabled": False,
                "sources_enabled": False,
                "insert_into_page_enabled": False,
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["rich_results_enabled"] is False
        assert response.data["sources_enabled"] is False
        assert response.data["insert_into_page_enabled"] is False
        # The workspace allow switches are untouched by a personal save.
        assert response.data["rich_results_workspace_enabled"] is True
        stored = UserCopilotSettings.objects.get(user=create_user)
        assert stored.rich_results_enabled is False

    @pytest.mark.django_db
    def test_workspace_allow_switch_persists(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("user-copilot-settings"),
            {"sources_workspace_enabled": False},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        # The admin close and the person's own switch are distinct fields: the
        # person's preference stays on, the effective read on the client closes.
        assert response.data["sources_workspace_enabled"] is False
        assert response.data["sources_enabled"] is True

    @pytest.mark.django_db
    def test_unknown_surface_field_is_ignored(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("user-copilot-settings"),
            {"not_a_surface_enabled": False, "mode": "floating"},
            format="json",
        )

        # An unknown key is dropped; the valid sibling field still saves.
        assert response.status_code == status.HTTP_200_OK
        assert "not_a_surface_enabled" not in response.data
        assert response.data["mode"] == "floating"

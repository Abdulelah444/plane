# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Provider resolution order and the project section-template validator."""

import pytest

from plane.app.serializers.ai import ProjectAISettingsSerializer, validate_base_url
from plane.utils.ai_provider import AI_TASK_KEYS


def _section(**overrides):
    section = {
        "key": "what-it-is",
        "name": "What it is",
        "prompt": "Explain the purpose in two sentences.",
        "order": 0,
        "target": "task",
        "enabled": True,
    }
    section.update(overrides)
    return section


class _FakeProvider:
    """Stands in for a resolved provider without touching the network."""

    def __init__(self, base_url, model, api_key, label, source, provider_id=None):
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.label = label
        self.source = source
        self.provider_id = provider_id

    def is_configured(self):
        return bool(self.base_url and self.model)


@pytest.mark.unit
class TestProviderResolutionOrder:
    def test_user_provider_wins_over_instance(self, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(
            ai_provider,
            "_user_provider",
            lambda user, task: _FakeProvider("http://local:11434/v1", "m", "k", "u", "user"),
        )
        monkeypatch.setattr(
            ai_provider,
            "_instance_provider",
            lambda: _FakeProvider("https://x", "m", "k", "i", "instance"),
        )

        assert ai_provider.resolve_provider(object(), "chat").source == "user"

    def test_falls_back_to_instance_when_user_has_none(self, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(ai_provider, "_user_provider", lambda user, task: None)
        monkeypatch.setattr(
            ai_provider,
            "_instance_provider",
            lambda: _FakeProvider("https://x", "m", "k", "i", "instance"),
        )

        assert ai_provider.resolve_provider(object(), "chat").source == "instance"

    def test_raises_when_nothing_is_configured(self, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(ai_provider, "_user_provider", lambda user, task: None)
        monkeypatch.setattr(ai_provider, "_instance_provider", lambda: None)

        with pytest.raises(ai_provider.AIProviderError) as excinfo:
            ai_provider.resolve_provider(object(), "chat")
        assert excinfo.value.code == "not_configured"

    def test_has_any_provider_is_false_without_configuration(self, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(ai_provider, "_user_provider", lambda user, task: None)
        monkeypatch.setattr(ai_provider, "_instance_provider", lambda: None)

        assert ai_provider.has_any_provider(object()) is False

    def test_require_personal_provider_refuses_the_instance_fallback(self, monkeypatch):
        """The copilot never spills over to the instance key."""
        from plane.utils import ai_provider

        monkeypatch.setattr(ai_provider, "_user_provider", lambda user, task: None)
        monkeypatch.setattr(
            ai_provider,
            "_instance_provider",
            lambda: _FakeProvider("https://x", "m", "k", "i", "instance"),
        )

        with pytest.raises(ai_provider.AIProviderError) as excinfo:
            ai_provider.require_personal_provider(object(), "chat")
        assert excinfo.value.code == "personal_provider_required"

    def test_require_personal_provider_returns_the_users_provider(self, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(
            ai_provider,
            "_user_provider",
            lambda user, task: _FakeProvider("http://local:11434/v1", "m", "k", "u", "user"),
        )

        provider = ai_provider.require_personal_provider(object(), "chat")
        assert provider.source == "user"

    def test_has_personal_provider_ignores_the_instance_key(self, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(ai_provider, "_user_provider", lambda user, task: None)
        monkeypatch.setattr(
            ai_provider,
            "_instance_provider",
            lambda: _FakeProvider("https://x", "m", "k", "i", "instance"),
        )

        assert ai_provider.has_personal_provider(object()) is False

        monkeypatch.setattr(
            ai_provider,
            "_user_provider",
            lambda user, task: _FakeProvider("http://local:11434/v1", "m", "k", "u", "user"),
        )
        assert ai_provider.has_personal_provider(object()) is True

    def test_task_keys_match_the_documented_set(self):
        # ``suggestions`` is the editor's selection dropdown: a fast task, so a small quick
        # model can serve it while the chat keeps the strong one.
        assert set(AI_TASK_KEYS) == {"chat", "description", "sections", "agents", "suggestions"}


@pytest.mark.unit
@pytest.mark.django_db
class TestResolveProviderById:
    """The chat's model picker resolves one specific provider, ignoring the
    default and the task pinning."""

    def _provider(self, user, label, model, *, is_default=False):
        from plane.license.utils.encryption import encrypt_data
        from plane.db.models import UserAIProvider

        return UserAIProvider.objects.create(
            user=user,
            label=label,
            kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
            base_url="https://api.openai.com/v1",
            model=model,
            api_key_encrypted=encrypt_data("sk-test-0123456789"),
            is_default=is_default,
        )

    def test_resolves_the_named_provider_not_the_default(self, create_user):
        from plane.utils import ai_provider

        default = self._provider(create_user, "Default", "gpt-4o", is_default=True)
        chosen = self._provider(create_user, "Chosen", "gpt-4o-mini")

        resolved = ai_provider.resolve_provider_by_id(create_user, str(chosen.id))
        assert resolved is not None
        assert resolved.model == "gpt-4o-mini"
        assert resolved.provider_id == str(chosen.id)
        assert resolved.provider_id != str(default.id)

    def test_returns_none_for_another_users_provider(self, create_user):
        from plane.db.models import User
        from plane.utils import ai_provider

        owner = create_user
        other = User.objects.create(email="other@example.com", username="other-user", display_name="Other")
        provider = self._provider(owner, "Mine", "gpt-4o")

        assert ai_provider.resolve_provider_by_id(other, str(provider.id)) is None

    def test_returns_none_for_an_unknown_id(self, create_user):
        from plane.utils import ai_provider

        assert ai_provider.resolve_provider_by_id(create_user, "00000000-0000-0000-0000-000000000000") is None


@pytest.mark.unit
class TestModelCapabilities:
    def test_a_vision_reasoning_model_supports_everything(self):
        from plane.utils.ai_provider import model_capabilities

        caps = model_capabilities("gpt-4o")
        assert caps["supports_tools"] is True
        assert caps["supports_images"] is True

    def test_a_text_only_model_has_no_images(self):
        from plane.utils.ai_provider import model_capabilities

        caps = model_capabilities("gpt-4-turbo")
        assert caps["supports_images"] is True
        assert model_capabilities("gpt-3.5-turbo")["supports_images"] is False

    def test_a_reasoning_model_is_detected(self):
        from plane.utils.ai_provider import model_capabilities

        assert model_capabilities("o1")["supports_reasoning"] is True
        assert model_capabilities("gpt-4o")["supports_reasoning"] is False

    def test_a_non_tool_model_is_flagged(self):
        from plane.utils.ai_provider import model_capabilities

        assert model_capabilities("o1-preview")["supports_tools"] is False
        assert model_capabilities("gpt-4o")["supports_tools"] is True


@pytest.mark.unit
@pytest.mark.django_db
class TestBackgroundAgentTaskKey:
    """``agents`` lets a cheap model do the background work while chat keeps the
    strong one. Nothing pinned to ``agents`` keeps the old behaviour: the
    owner's default provider."""

    def _provider(self, user, label, model, *, is_default=False, tasks=None):
        from plane.license.utils.encryption import encrypt_data
        from plane.db.models import UserAIProvider

        return UserAIProvider.objects.create(
            user=user,
            label=label,
            kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
            base_url="https://api.openai.com/v1",
            model=model,
            api_key_encrypted=encrypt_data("sk-test-0123456789"),
            is_default=is_default,
            task_overrides=list(tasks or []),
        )

    def test_agents_picks_the_pinned_provider_and_chat_ignores_it(self, create_user):
        from plane.utils import ai_provider

        chat = self._provider(create_user, "Strong", "gpt-4o", is_default=True, tasks=["chat"])
        self._provider(create_user, "Cheap", "gpt-4o-mini", tasks=["agents"])

        assert ai_provider.require_personal_provider(create_user, "agents").model == "gpt-4o-mini"
        assert ai_provider.require_personal_provider(create_user, "chat").model == chat.model

    def test_no_pinned_agent_provider_falls_back_to_the_default(self, create_user):
        from plane.utils import ai_provider

        self._provider(create_user, "Strong", "gpt-4o", is_default=True, tasks=["chat"])

        assert ai_provider.require_personal_provider(create_user, "agents").model == "gpt-4o"

    def test_agents_never_falls_back_to_the_instance_key(self, create_user, monkeypatch):
        from plane.utils import ai_provider

        monkeypatch.setattr(
            ai_provider,
            "_instance_provider",
            lambda: _FakeProvider("https://x", "m", "k", "i", "instance"),
        )

        with pytest.raises(ai_provider.AIProviderError) as excinfo:
            ai_provider.require_personal_provider(create_user, "agents")
        assert excinfo.value.code == "personal_provider_required"


@pytest.mark.unit
class TestBaseUrlValidation:
    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost:11434/v1",
            "http://192.168.1.20:8000/v1",
            "https://openrouter.ai/api/v1",
        ],
    )
    def test_private_and_public_urls_are_allowed(self, url):
        """Local model servers are a first-class use case, not an exception."""
        assert validate_base_url(url) == url.rstrip("/")

    def test_trailing_slash_is_stripped(self):
        assert validate_base_url("https://openrouter.ai/api/v1/") == "https://openrouter.ai/api/v1"

    @pytest.mark.parametrize("url", ["ftp://example.com", "not-a-url", "", "//example.com"])
    def test_invalid_urls_are_rejected(self, url):
        from rest_framework import serializers

        with pytest.raises(serializers.ValidationError):
            validate_base_url(url)


@pytest.mark.unit
class TestProjectAISettingsSerializer:
    def test_valid_template_passes(self):
        serializer = ProjectAISettingsSerializer(data={"sections": [_section()]})

        assert serializer.is_valid(), serializer.errors
        assert serializer.validated_data["sections"][0]["key"] == "what-it-is"

    def test_empty_template_is_allowed(self):
        serializer = ProjectAISettingsSerializer(data={"sections": []})

        assert serializer.is_valid(), serializer.errors

    def test_duplicate_keys_are_rejected(self):
        """Keys are referenced from saved documents; duplicates would collide."""
        serializer = ProjectAISettingsSerializer(data={"sections": [_section(), _section(name="Other")]})

        assert not serializer.is_valid()
        assert "sections" in serializer.errors

    def test_key_with_unsafe_characters_is_rejected(self):
        serializer = ProjectAISettingsSerializer(data={"sections": [_section(key='x" onload="y')]})

        assert not serializer.is_valid()

    def test_key_with_dash_and_underscore_is_allowed(self):
        serializer = ProjectAISettingsSerializer(data={"sections": [_section(key="api_design-v2")]})

        assert serializer.is_valid(), serializer.errors

    def test_blank_prompt_is_rejected(self):
        serializer = ProjectAISettingsSerializer(data={"sections": [_section(prompt="")]})

        assert not serializer.is_valid()

    def test_unknown_target_is_rejected(self):
        serializer = ProjectAISettingsSerializer(data={"sections": [_section(target="epic")]})

        assert not serializer.is_valid()

    def test_defaults_are_applied(self):
        serializer = ProjectAISettingsSerializer(
            data={"sections": [{"key": "a", "name": "A", "prompt": "p", "order": 0}]}
        )

        assert serializer.is_valid(), serializer.errors
        section = serializer.validated_data["sections"][0]
        assert section["target"] == "task"
        assert section["enabled"] is True

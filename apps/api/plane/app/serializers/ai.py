# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from urllib.parse import urlparse

from rest_framework import serializers

from plane.db.models import CopilotUserMemory, UserAIProvider, UserCopilotSettings
from plane.license.utils.encryption import encrypt_data
from plane.utils.ai_provider import AI_TASK_KEYS
from plane.utils.copilot_surfaces import SURFACE_FIELDS


from .base import BaseSerializer


def validate_base_url(value: str) -> str:
    """Validate a provider base URL.

    Private and loopback addresses are allowed on purpose: local model servers
    (Ollama, vLLM, LM Studio) are a first-class use case.
    """
    parsed = urlparse(value or "")
    if parsed.scheme not in ("http", "https"):
        raise serializers.ValidationError("Base URL must start with http:// or https://")
    if not parsed.netloc:
        raise serializers.ValidationError("Base URL must include a host")
    return value.rstrip("/")


class UserAIProviderSerializer(BaseSerializer):
    """Read/write serializer for a user's AI providers.

    ``api_key`` is write-only. Reads expose ``has_key`` instead so a stored key
    is never sent back to the browser.
    """

    api_key = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        trim_whitespace=False,
    )
    has_key = serializers.SerializerMethodField()
    endpoint_reachable = serializers.SerializerMethodField()
    # Alias kept for clients that call the paging limit a "result cap".
    result_cap = serializers.SerializerMethodField()

    class Meta:
        model = UserAIProvider
        fields = [
            "id",
            "label",
            "kind",
            "base_url",
            "model",
            "max_result_chars",
            "result_cap",
            "max_tokens",
            "context_window",
            "task_overrides",
            "is_default",
            "api_key",
            "has_key",
            "endpoint_reachable",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "has_key", "endpoint_reachable"]

    def get_has_key(self, obj: UserAIProvider) -> bool:
        return bool(obj.api_key_encrypted)

    def get_endpoint_reachable(self, obj: UserAIProvider) -> bool | None:
        # Only computed on the detail endpoint, where an explicit health check
        # was requested; list responses stay cheap.
        return self.context.get("endpoint_reachable")

    def get_result_cap(self, obj: UserAIProvider) -> int:
        return obj.max_result_chars

    def to_internal_value(self, data):
        # Accept the common aliases for the per-provider result cap.
        if hasattr(data, "copy"):
            data = data.copy()
        for alias in (
            "result_cap",
            "result_cap_chars",
            "max_tool_result_chars",
            "tool_result_limit",
            "max_chars",
            "char_limit",
        ):
            if not data.get("max_result_chars") and data.get(alias) not in (None, ""):
                data["max_result_chars"] = data[alias]
                break
        return super().to_internal_value(data)

    def validate_max_result_chars(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError("Result cap must be at least 1 character")
        return value

    def validate_max_tokens(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError("max_tokens must be at least 1 token")
        return value

    def validate_context_window(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError("context_window must be at least 1 token")
        return value

    def validate_task_overrides(self, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("task_overrides must be a list")
        unknown = [task for task in value if task not in AI_TASK_KEYS]
        if unknown:
            raise serializers.ValidationError(
                f"Unknown task(s) {', '.join(unknown)}. Allowed: {', '.join(AI_TASK_KEYS)}"
            )
        return list(dict.fromkeys(value))

    def validate_base_url(self, value: str) -> str:
        return validate_base_url(value)

    def validate(self, attrs):
        # On create a key is required; on update an omitted key keeps the
        # stored one so the UI never has to round-trip the secret.
        if self.instance is None and not attrs.get("api_key"):
            raise serializers.ValidationError({"api_key": "An API key is required"})
        return attrs

    def create(self, validated_data):
        api_key = validated_data.pop("api_key", "")
        user = self.context["request"].user
        provider = UserAIProvider(
            user=user,
            api_key_encrypted=encrypt_data(api_key) if api_key else "",
            **validated_data,
        )
        # Only one default per user.
        if provider.is_default:
            UserAIProvider.objects.filter(user=user, is_default=True).update(is_default=False)
        provider.save()
        return provider

    def update(self, instance, validated_data):
        api_key = validated_data.pop("api_key", None)
        if api_key:
            instance.api_key_encrypted = encrypt_data(api_key)
        if validated_data.get("is_default"):
            UserAIProvider.objects.filter(user=instance.user, is_default=True).exclude(pk=instance.pk).update(
                is_default=False
            )
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance


class UserCopilotSettingsSerializer(BaseSerializer):
    """Read/write serializer for a user's Copilot window-mode preference."""

    class Meta:
        model = UserCopilotSettings
        # The inline-surface switches come from the one shared list, so a new
        # surface is saved as soon as it is registered there.
        fields = [
            "mode",
            "dock_side",
            "always_show_diffs",
            "memory_enabled",
            "inline_edits_enabled",
            *SURFACE_FIELDS,
        ]
        read_only_fields: list[str] = []

    def validate_mode(self, value):
        if value not in (UserCopilotSettings.MODE_FLOATING, UserCopilotSettings.MODE_DOCKED):
            raise serializers.ValidationError("mode must be 'floating' or 'docked'")
        return value

    def validate_dock_side(self, value):
        if value not in (UserCopilotSettings.SIDE_LEFT, UserCopilotSettings.SIDE_RIGHT):
            raise serializers.ValidationError("dock_side must be 'left' or 'right'")
        return value


class CopilotUserMemorySerializer(BaseSerializer):
    """Read/write serializer for one personal copilot memory entry."""

    class Meta:
        model = CopilotUserMemory
        fields = ["id", "text", "source_message", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_text(self, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise serializers.ValidationError("Memory text cannot be blank")
        return text[:4000]


class ProjectAISectionSerializer(serializers.Serializer):
    key = serializers.CharField(max_length=64)
    name = serializers.CharField(max_length=120)
    prompt = serializers.CharField(max_length=4000)
    order = serializers.IntegerField(min_value=0)
    target = serializers.ChoiceField(choices=["task", "module", "page"], default="task")
    enabled = serializers.BooleanField(default=True)

    def validate_key(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Section key cannot be blank")
        # Keys are referenced from saved documents; keep them URL- and
        # attribute-safe so they can travel in a data attribute.
        if not all(char.isalnum() or char in "-_" for char in value):
            raise serializers.ValidationError("Section key may contain only letters, digits, '-' and '_'")
        return value


class ProjectAISettingsSerializer(serializers.Serializer):
    """Validates ``Project.ai_settings``.

    The client edits a structured form; this serializer is what stops a
    malformed blob from disabling the copilot silently.
    """

    sections = ProjectAISectionSerializer(many=True, required=False)

    def validate(self, attrs):
        """Reject duplicate section keys.

        The check lives here rather than in ``validate_sections``: the
        document is atomic, so the whole payload is available and the error
        lands on the ``sections`` field.
        """
        sections = attrs.get("sections")
        if sections is None:
            return attrs

        keys = [section["key"] for section in sections]
        duplicates = {key for key in keys if keys.count(key) > 1}
        if duplicates:
            raise serializers.ValidationError(
                {"sections": f"Duplicate section key(s): {', '.join(sorted(duplicates))}"}
            )
        return attrs

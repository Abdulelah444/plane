# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from urllib.parse import urlparse

from rest_framework import serializers

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    CopilotUserMemory,
    UserAIProvider,
    UserCopilotSettings,
)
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
    # The effective context window in tokens (configured, or auto-detected from
    # the model name, or the default), so the chat's model picker can show it.
    context_size = serializers.SerializerMethodField()
    # What the model supports (tools / images / reasoning), derived from its name.
    capabilities = serializers.SerializerMethodField()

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
            "context_size",
            "capabilities",
            # Where this provider's thinking comes from; blank/``auto`` detects.
            "reasoning_source",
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

    def get_context_size(self, obj: UserAIProvider) -> int:
        from plane.utils.copilot_context import context_window_for
        from plane.utils.ai_provider import ResolvedAIProvider

        # ``context_window_for`` reads ``context_window`` then the model name, so
        # a lightweight stand-in provider is enough to reuse the same detection.
        provider = ResolvedAIProvider(
            base_url=obj.base_url or "",
            model=obj.model,
            api_key="",
            label=obj.label,
            source="user",
            context_window=obj.context_window,
        )
        return context_window_for(provider)

    def get_capabilities(self, obj: UserAIProvider) -> dict:
        from plane.utils.ai_provider import model_capabilities

        return model_capabilities(obj.model)

    def get_endpoint_reachable(self, obj: UserAIProvider) -> bool | None:
        # Only computed on the detail endpoint, where an explicit health check
        # was requested; list responses stay cheap.
        return self.context.get("endpoint_reachable")

    def get_result_cap(self, obj: UserAIProvider) -> int | None:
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
            "selection_suggestions_enabled",
            # How the live "Thinking" block is shown: collapsed (default),
            # expanded, or hidden. Per person, like the rest of this row.
            "reasoning_display",
            # "My agents": the personal switches card 52 adds. Per person, so
            # they live with the other Copilot preferences.
            "agents_enabled",
            "digest_time",
            "digest_delivery",
            *SURFACE_FIELDS,
        ]
        read_only_fields: list[str] = []

    def validate_digest_time(self, value):
        # Blank means "use the rule's own schedule"; anything else is HH:MM.
        if value in (None, ""):
            return ""
        if not isinstance(value, str) or len(value.split(":")) != 2:
            raise serializers.ValidationError("digest_time must be HH:MM, or blank")
        hour, minute = value.split(":")
        if not (hour.isdigit() and minute.isdigit()) or int(hour) > 23 or int(minute) > 59:
            raise serializers.ValidationError("digest_time must be HH:MM, or blank")
        return f"{int(hour):02d}:{int(minute):02d}"

    def validate_digest_delivery(self, value):
        allowed = (
            UserCopilotSettings.DIGEST_INBOX,
            UserCopilotSettings.DIGEST_NOTIFICATION,
            UserCopilotSettings.DIGEST_EMAIL,
        )
        if value not in allowed:
            raise serializers.ValidationError(f"digest_delivery must be one of: {', '.join(allowed)}")
        return value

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


class CopilotAgentRuleSerializer(BaseSerializer):
    """Read/write serializer for one proactive agent rule.

    ``owner``, ``kind`` and ``workspace`` are never taken from the client: the
    view sets the owner to the requester and the kind from the route, so a
    member cannot mint an admin-only workspace rule by posting one. The
    permission rules themselves live in ``plane.utils.copilot_agent_rules``;
    this serializer only makes sure the payload is well-formed and honest
    (write tools only, a valid trigger, sane caps).

    ``can_run`` / ``run_blocked_reason`` answer "would this rule start right
    now" using the same check the run loop uses, so the UI can show the pause
    without guessing.
    """

    project_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    project = serializers.SerializerMethodField()
    owner = serializers.SerializerMethodField()
    workspace = serializers.SerializerMethodField()
    can_run = serializers.SerializerMethodField()
    run_blocked_reason = serializers.SerializerMethodField()
    last_run = serializers.SerializerMethodField()
    # The card's plain rows: when it runs, whose account pays, and what it has
    # spent today. Computed here so every screen shows the same words.
    trigger_summary = serializers.SerializerMethodField()
    provider = serializers.SerializerMethodField()
    tokens_today = serializers.SerializerMethodField()
    # When a schedule rule is next due, in its own timezone. Read-only: the beat
    # task owns it (``plane.utils.copilot_agent_runner.advance_schedule``).
    next_run_at = serializers.DateTimeField(read_only=True)
    # The options the rule was added with (``stale_days``, ``digest_frequency``),
    # so its card can show what the person chose rather than only the filled-in
    # instruction.
    preferences = serializers.SerializerMethodField()

    class Meta:
        model = CopilotAgentRule
        fields = [
            "id",
            "workspace",
            "project_id",
            "project",
            "owner",
            "kind",
            "builtin_key",
            "name",
            "instruction",
            "trigger_type",
            "trigger_config",
            "allowed_tools",
            "enabled",
            "paused_reason",
            "paused_code",
            "daily_token_budget",
            "max_runs_per_hour",
            "delivery",
            "next_run_at",
            "can_run",
            "run_blocked_reason",
            "last_run",
            "trigger_summary",
            "provider",
            "tokens_today",
            "preferences",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "workspace",
            "kind",
            "paused_reason",
            "paused_code",
            "next_run_at",
            "can_run",
            "run_blocked_reason",
            "last_run",
            "trigger_summary",
            "provider",
            "tokens_today",
            "preferences",
            "created_at",
            "updated_at",
        ]

    def get_owner(self, obj: CopilotAgentRule):
        from plane.app.serializers.user import UserLiteSerializer

        return UserLiteSerializer(obj.owner).data if obj.owner_id else None

    def get_workspace(self, obj: CopilotAgentRule):
        return str(obj.workspace_id)

    def get_preferences(self, obj: CopilotAgentRule) -> dict:
        """The stored options of a built-in rule (``{}`` for a plain rule).

        Only the options its catalogue entry actually offers, so the card can
        never show an option the agent does not read.
        """
        from plane.utils.copilot_builtin_agents import BUILTIN_AGENTS

        agent = BUILTIN_AGENTS.get(obj.builtin_key or "")
        stored = (obj.trigger_config or {}).get("options")
        if agent is None or not isinstance(stored, dict):
            return {}
        return {name: stored[name] for name in agent.preferences if name in stored}

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Ids travel as strings everywhere else in the copilot API (the chat,
        # the change history), so a rule list joins to them without a cast.
        data["id"] = str(instance.id)
        return data

    def get_project(self, obj: CopilotAgentRule):
        if obj.project_id is None:
            return None
        return {"id": str(obj.project_id), "name": obj.project.name, "identifier": obj.project.identifier}

    def _run_block(self, obj: CopilotAgentRule):
        from plane.utils.copilot_agent_rules import check_rule_can_run

        cached = self.context.get("run_blocks", {}).get(str(obj.id), _UNSET)
        if cached is _UNSET:
            return check_rule_can_run(obj)
        return cached

    def get_can_run(self, obj: CopilotAgentRule) -> bool:
        return self._run_block(obj) is None

    def get_run_blocked_reason(self, obj: CopilotAgentRule) -> str:
        block = self._run_block(obj)
        return block.message if block is not None else ""

    def get_last_run(self, obj: CopilotAgentRule):
        run = self.context.get("last_runs", {}).get(str(obj.id))
        return CopilotAgentRunSerializer(run).data if run is not None else None

    def get_allowed_tools(self, obj: CopilotAgentRule):
        """The tools a run may actually propose.

        Read through the same policy the runner uses (write tier only, never a
        destructive tool), so a row carrying one — written by a hand edit, not by
        this API — shows what the agent can really do, not what is stored.
        """
        from plane.utils.copilot_agent_safety import enforce_tool_policy

        return enforce_tool_policy(obj)

    def get_trigger_summary(self, obj: CopilotAgentRule) -> str:
        """The rule's trigger in one plain sentence for its card.

        "Every Monday at 09:00 (Europe/Berlin)" or "When a work item is
        created". A schedule with an unreadable cron falls back to the raw
        expression, so the card never claims more than it knows.
        """
        from plane.utils.copilot_trigger_text import describe_cron, describe_event

        config = obj.trigger_config or {}
        if obj.trigger_type == CopilotAgentRule.TRIGGER_SCHEDULE:
            return describe_cron(config.get("cron"), config.get("timezone") or "UTC")
        events = [describe_event(event) for event in config.get("events") or []]
        return " or ".join(events) if events else "No event chosen"

    def get_provider(self, obj: CopilotAgentRule) -> str:
        """The provider a background run will spend (the owner's personal one)."""
        from plane.utils.copilot_agent_rules import provider_label

        return provider_label(obj)

    def get_tokens_today(self, obj: CopilotAgentRule) -> int:
        from plane.utils.copilot_agent_rules import rule_tokens_today

        return rule_tokens_today(obj)

    def validate_allowed_tools(self, value):
        from plane.utils.copilot_agent_rules import validate_allowed_tools

        tools, error = validate_allowed_tools(value)
        if error:
            raise serializers.ValidationError(error)
        return tools

    def validate_max_runs_per_hour(self, value):
        from plane.utils.copilot_agent_rules import MAX_RUNS_PER_HOUR_LIMIT

        if value is None:
            return 20
        if value < 1 or value > MAX_RUNS_PER_HOUR_LIMIT:
            raise serializers.ValidationError(f"max_runs_per_hour must be between 1 and {MAX_RUNS_PER_HOUR_LIMIT}")
        return value

    def validate_daily_token_budget(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError("daily_token_budget must be at least 1 token")
        return value

    def validate_instruction(self, value: str) -> str:
        # An instruction is what the agent runs; an empty one would make a
        # rule that does nothing on every trigger.
        if not (value or "").strip():
            raise serializers.ValidationError("Describe what the agent should do")
        return value.strip()[:8000]

    def validate(self, attrs):
        from plane.utils.copilot_agent_rules import validate_trigger

        instance = self.instance
        trigger_type = attrs.get("trigger_type") or (instance.trigger_type if instance else None)
        trigger_config = attrs.get("trigger_config")
        if trigger_config is None:
            trigger_config = instance.trigger_config if instance else {}
        normalised, error = validate_trigger(trigger_type, trigger_config)
        if error:
            raise serializers.ValidationError({"trigger_config": error})
        attrs["trigger_config"] = normalised

        # A project target is optional, but when given it must belong to this
        # workspace; the view then checks the owner can reach it.
        project_id = attrs.pop("project_id", _UNSET)
        if project_id is not _UNSET:
            from plane.db.models import Project

            if project_id in (None, ""):
                attrs["project"] = None
            else:
                project = Project.objects.filter(pk=project_id, workspace=self.context["workspace"]).first()
                if project is None:
                    raise serializers.ValidationError({"project_id": "Project not found in this workspace"})
                attrs["project"] = project

        return attrs


class CopilotAgentRunSerializer(BaseSerializer):
    """Read serializer for one rule run (the run history the UI lists)."""

    rule_id = serializers.UUIDField(read_only=True)
    rule_name = serializers.SerializerMethodField()

    class Meta:
        model = CopilotAgentRun
        fields = [
            "id",
            "rule_id",
            "rule_name",
            "trigger_summary",
            "status",
            "prompt_tokens",
            "completion_tokens",
            "cached_tokens",
            "proposals_created",
            "trace_id",
            "error",
            "started_at",
            "finished_at",
            "created_at",
        ]

    def get_rule_name(self, obj: CopilotAgentRun) -> str:
        rule = obj.rule
        return rule.name if rule is not None else ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["id"] = str(instance.id)
        data["rule_id"] = str(instance.rule_id)
        return data


# A sentinel so an explicitly cached ``None`` block is not recomputed.
_UNSET = object()


class CopilotSuggestionSerializer(BaseSerializer):
    """One agent suggestion in the inbox: a proposal card with its provenance.

    The row carries everything the inbox renders without a second request: the
    tool and a human description, the server-computed before/after diff (card
    23), the rule that fired and *why* (the run's trigger — an event or a
    schedule), who wrote it, when it expires and how many items it touches. The
    reviewer's own snooze comes from the view's batched map, so a page of rows
    costs one query rather than one per row.
    """

    description = serializers.SerializerMethodField()
    rule = serializers.SerializerMethodField()
    trigger = serializers.SerializerMethodField()
    author = serializers.SerializerMethodField()
    preview_diff = serializers.SerializerMethodField()
    affected_count = serializers.SerializerMethodField()
    snoozed_until = serializers.SerializerMethodField()
    can_decide = serializers.SerializerMethodField()

    class Meta:
        model = CopilotProposal
        fields = [
            "id",
            "tool",
            "arguments",
            "edited_arguments",
            "editable_fields",
            "status",
            "description",
            "rule",
            "trigger",
            "author",
            "preview_diff",
            "affected_count",
            "plan_id",
            "created_at",
            "expires_at",
            "decided_at",
            "snoozed_until",
            "can_decide",
        ]

    def _args(self, obj) -> dict:
        return obj.edited_arguments or obj.arguments or {}

    def get_description(self, obj) -> str:
        from plane.utils.ai_copilot import describe_action

        try:
            return describe_action(obj.user, obj.workspace.slug, obj.tool, self._args(obj))
        except Exception:  # noqa: BLE001 - a broken describer must not break the inbox
            return obj.tool.replace("_", " ")

    def get_rule(self, obj):
        rule = obj.rule
        if rule is None:
            return None
        return {"id": str(rule.id), "name": rule.name, "kind": rule.kind, "enabled": rule.enabled}

    def get_trigger(self, obj):
        """Why the run fired: the stored trigger summary plus its shape."""
        run = obj.run
        if run is None:
            return None
        payload = run.trigger_payload if isinstance(run.trigger_payload, dict) else {}
        return {
            "type": payload.get("trigger") or ("event" if payload.get("events") else "schedule"),
            "summary": run.trigger_summary,
            "events": payload.get("events") or [],
            "cron": payload.get("cron"),
            "timezone": payload.get("timezone"),
            "run_id": str(run.id),
            "run_status": run.status,
            "ran_at": run.created_at.isoformat() if run.created_at else None,
        }

    def get_author(self, obj):
        from plane.app.serializers.user import UserLiteSerializer

        return UserLiteSerializer(obj.user).data if obj.user_id else None

    def get_preview_diff(self, obj):
        diff = obj.preview_diff if isinstance(obj.preview_diff, dict) else {}
        return diff or None

    def get_affected_count(self, obj) -> int:
        diff = obj.preview_diff if isinstance(obj.preview_diff, dict) else {}
        if isinstance(diff.get("count"), int):
            return diff["count"]
        return 1

    def get_snoozed_until(self, obj):
        return (self.context.get("snoozed") or {}).get(str(obj.id))

    def get_can_decide(self, obj) -> bool:
        return bool(self.context.get("can_decide"))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["id"] = str(instance.id)
        data["plan_id"] = str(instance.plan_id) if instance.plan_id else None
        if not data.get("edited_arguments"):
            data["edited_arguments"] = None
        return data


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

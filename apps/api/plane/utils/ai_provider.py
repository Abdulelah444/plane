# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""AI provider resolution.

The old implementation kept a hardcoded allowlist of models per vendor and ran
every request through ``OpenAI(api_key=...)`` with no base URL. That made
OpenRouter keys and local endpoints (Ollama, vLLM, LM Studio) impossible to use:
their model names were rejected and the whole feature silently disabled.

Providers are now resolved in this order, first match wins:

1. the user's provider for the requested task (see ``UserAIProvider``)
2. the user's default provider
3. the instance-level provider (the admin panel / environment variables)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from plane.license.utils.encryption import decrypt_data

# Task keys a provider can be pinned to. ``chat`` covers the copilot, ``agents``
# covers every proactive background run (rules, digests, triage), and the others
# back a specific generation flow. ``suggestions`` is the fast task behind the
# editor's selection dropdown — pin it to a small, quick model so an inferred
# suggestion arrives in a blink while the chat keeps the strong one. A task with
# no provider pinned to it falls back to the user's default provider, then the
# instance key.
AI_TASK_KEYS = ("chat", "description", "sections", "agents", "suggestions")

# The task key every background agent run resolves with: the shipped built-ins
# (weekly digest, stale work, blocked work, cycle report, intake triage,
# duplicate guard) and any rule a person wrote. Kept as a named constant so the
# runner, the safety rails and the rule card cannot drift apart on the string.
AGENTS_TASK_KEY = "agents"

# The task key the editor's selection dropdown resolves with: a fast task, so a
# person can pin a small quick model to it and get suggestions in a blink.
AGENT_SUGGESTIONS_TASK_KEY = "suggestions"

OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"

# The old ``UserAIProvider.max_result_chars`` column default. A saved row still
# holding it means "never chosen" — the cap is derived from the model instead.
LEGACY_DEFAULT_RESULT_CHARS = 12000


class AIProviderError(Exception):
    """Raised when a provider cannot be resolved or is misconfigured."""

    def __init__(self, message: str, code: str = "provider_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, init=False)
class ResolvedAIProvider:
    """A provider ready to be handed to an HTTP client."""

    base_url: str
    model: str
    api_key: str
    label: str
    source: str  # "user" | "instance"
    provider_id: Optional[str] = None
    # Cap on one tool-result page, in characters. ``None`` means "not chosen":
    # the cap is derived from the model's context window (see
    # ``copilot_text.current_result_cap``). An explicit value always wins.
    max_result_chars: Optional[int] = None
    # Cap on completion length in tokens; None means "provider default" and the
    # request omits ``max_tokens`` entirely.
    max_tokens: Optional[int] = None
    # Context window in tokens; None means "auto" (derived from the model name
    # or a sensible default) by the conversation-budgeting code.
    context_window: Optional[int] = None

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        label: str,
        source: str,
        provider_id: Optional[str] = None,
        max_result_chars: Optional[int] = None,
        max_tokens: Optional[int] = None,
        context_window: Optional[int] = None,
        **kwargs,
    ) -> None:
        # Accept common aliases so a per-provider cap can be configured under
        # whichever name the caller uses.
        for alias in (
            "result_cap",
            "result_cap_chars",
            "max_chars",
            "char_limit",
            "result_limit",
            "tool_result_limit",
            "max_tool_result_chars",
        ):
            if alias in kwargs and max_result_chars is None:
                max_result_chars = kwargs.pop(alias)
        object.__setattr__(self, "base_url", base_url)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "api_key", api_key)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "max_result_chars", int(max_result_chars) if max_result_chars else None)
        object.__setattr__(self, "max_tokens", max_tokens)
        object.__setattr__(self, "context_window", context_window)

    def is_configured(self) -> bool:
        return bool(self.base_url and self.model)

    @property
    def result_cap(self) -> Optional[int]:
        return self.max_result_chars


def _effective_max_result_chars(value) -> Optional[int]:
    """A provider's configured result cap, or ``None`` when it is not set.

    The old column default was 12000, indistinguishable from someone choosing
    12000; both mean "unset" here, so the cap is derived from the model's
    context window. The data migration clears those rows to NULL as well.
    """
    if not value:
        return None
    number = int(value)
    return None if number == LEGACY_DEFAULT_RESULT_CHARS else number


def _instance_provider() -> Optional[ResolvedAIProvider]:
    """Build a provider from instance configuration."""
    # Import here: the module pulls in Django settings at import time.
    from plane.app.views.external.base import get_llm_config

    api_key, model, provider = get_llm_config()
    if not api_key or not model:
        return None

    base_url = OPENAI_DEFAULT_BASE_URL
    if provider and provider != "openai":
        # Legacy vendors without an OpenAI-compatible endpoint are only
        # usable through their own base URLs; these are the documented ones.
        from plane.app.views.external.base import SUPPORTED_BASE_URLS

        base_url = SUPPORTED_BASE_URLS.get(provider, OPENAI_DEFAULT_BASE_URL)

    from plane.utils.copilot_text import configured_result_cap

    return ResolvedAIProvider(
        base_url=base_url,
        model=model,
        api_key=api_key,
        label=f"Instance ({provider or 'openai'})",
        source="instance",
        max_result_chars=configured_result_cap(),
    )


def _user_provider(user, task: str) -> Optional[ResolvedAIProvider]:
    """Build a provider from the acting user's configuration."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None

    # Import here to avoid a circular import through plane.db.models.
    from plane.db.models.ai import UserAIProvider

    queryset = UserAIProvider.objects.filter(user=user)

    provider = None
    if task in AI_TASK_KEYS:
        provider = queryset.filter(task_overrides__contains=[task]).order_by("created_at").first()
    if provider is None:
        provider = queryset.filter(is_default=True).order_by("created_at").first()

    if provider is None:
        return None

    return _provider_from_row(provider)


def _provider_from_row(provider) -> Optional[ResolvedAIProvider]:
    """Build a ``ResolvedAIProvider`` from a ``UserAIProvider`` row."""
    api_key = decrypt_data(provider.api_key_encrypted) if provider.api_key_encrypted else ""
    if not api_key:
        # A provider without a usable key cannot serve requests; fall through to
        # the instance provider rather than failing the whole request.
        return None

    return ResolvedAIProvider(
        base_url=provider.base_url or OPENAI_DEFAULT_BASE_URL,
        model=provider.model,
        api_key=api_key,
        label=provider.label or provider.kind,
        source="user",
        provider_id=str(provider.id),
        max_result_chars=_effective_max_result_chars(getattr(provider, "max_result_chars", None)),
        max_tokens=getattr(provider, "max_tokens", None),
        context_window=getattr(provider, "context_window", None),
    )


def resolve_provider_by_id(user, provider_id: str) -> Optional[ResolvedAIProvider]:
    """Resolve one of the user's own providers by id, ignoring task/default.

    The chat's model picker chooses a specific provider for a conversation; this
    resolves exactly that row (never the default or the instance key) so a turn
    runs on the model the user picked. Returns ``None`` when the id is not one of
    the user's providers or the row has no usable key.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    from plane.db.models.ai import UserAIProvider

    provider = UserAIProvider.objects.filter(user=user, pk=provider_id).first()
    if provider is None:
        return None
    return _provider_from_row(provider)


def resolve_provider(user, task: str = "chat") -> ResolvedAIProvider:
    """Resolve the provider that should serve ``task`` for ``user``.

    Raises ``AIProviderError`` when nothing is configured, so callers can return
    a useful message instead of a generic 500.
    """
    provider = _user_provider(user, task) or _instance_provider()
    if provider is None or not provider.is_configured():
        raise AIProviderError(
            "No AI provider is configured. Add one in Account settings → AI providers, "
            "or ask an administrator to configure an instance provider.",
            code="not_configured",
        )
    return provider


def require_personal_provider(user, task: str = "chat") -> ResolvedAIProvider:
    """Resolve only the user's own provider, refusing the instance fallback.

    The copilot always runs on the acting user's configured provider — their
    personal key, or their default provider row. It must never silently spill
    over to the instance key, which would let one user draw on infrastructure
    they did not configure (and, on a self-hosted install with a single shared
    key, bill every user's requests to the same account). Distinct error code so
    the panel can show a setup prompt instead of a mid-chat failure.
    """
    provider = _user_provider(user, task)
    if provider is None or not provider.is_configured():
        raise AIProviderError(
            "Configure a personal AI provider to use the copilot. Add one in Account settings → AI providers.",
            code="personal_provider_required",
        )
    return provider


def has_personal_provider(user, task: str = "chat") -> bool:
    """Whether the user has their own provider for ``task``, ignoring the
    instance key. This is the signal the copilot preflights on."""
    try:
        return require_personal_provider(user, task).is_configured()
    except AIProviderError:
        return False


def has_any_provider(user) -> bool:
    """Whether AI features should be offered to this actor at all."""
    try:
        return resolve_provider(user).is_configured()
    except AIProviderError:
        return False


# Model-name fragments that mark a model as *not* supporting a capability. The
# copilot always uses tools, so a model without function calling is a real
# limitation the picker warns about; images and reasoning are optional. Kept as
# substring matches (like the context-window table) so a provider that did not
# configure anything still gets a sane answer from its model name.
_NO_TOOL_MODELS = ("o1-preview", "o1-mini", "gpt-3.5-turbo-instruct", "text-", "embedding", "whisper", "tts-")
_VISION_MODELS = ("gpt-4o", "gpt-4.1", "gpt-4-turbo", "gpt-4-vision", "claude", "gemini", "llava", "qwen-vl", "pixtral")
_REASONING_MODELS = ("o1", "o3", "o4", "claude", "gemini", "deepseek-r1", "deepseek-reasoner", "qwq", "kimi-k2")


def model_capabilities(model: str) -> dict:
    """What a model supports, derived from its name.

    Returns ``{supports_tools, supports_images, supports_reasoning}``. The three
    booleans are best-effort name matches: a model the table does not know
    defaults to tools-on, images-off, reasoning-off, which is the safe reading
    for an OpenAI-compatible endpoint.
    """
    name = (model or "").lower()
    supports_tools = not any(fragment in name for fragment in _NO_TOOL_MODELS)
    supports_images = any(fragment in name for fragment in _VISION_MODELS)
    supports_reasoning = any(fragment in name for fragment in _REASONING_MODELS)
    return {
        "supports_tools": supports_tools,
        "supports_images": supports_images,
        "supports_reasoning": supports_reasoning,
    }

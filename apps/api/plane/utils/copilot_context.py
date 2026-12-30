# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Keep long copilot conversations inside the model's context window.

Today the client caps the *shape* of a turn (last 20 messages, 8,000 chars each)
with no idea how many tokens that actually is. A conversation that drifts past
the provider's context window starts silently losing the oldest turns, or fails
with a provider truncation error.

This module replaces that blind character cap with token budgeting:

* ``estimate_tokens`` — a tiktoken-compatible estimate, so the budget is
  computed even when the provider reports no usage yet.
* ``context_window_for`` / ``conversation_budget`` — the budget is the
  provider's context window (configured on the provider, or auto-detected from
  the model name, or a sensible default) minus a reserve for the system prompt,
  the tool schemas and the completion.
* ``plan_context`` — decides which turns stay verbatim (the recent tail that
  fits) and which older turns are folded into a running summary.
* ``summarise_conversation`` — folds the older turns into the running summary
  with the *same* provider, keeping the identifiers of every entity touched.

The module is pure where it can be (no database, no network): the caller owns
when to load sessions and when to persist the summary back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

# A sensible default context window (tokens) when neither the provider nor the
# model name tells us one. Matches the current-generation mid-tier models.
DEFAULT_CONTEXT_WINDOW = 128_000

# A share of the window kept for the completion (the answer being written),
# with a floor so a small model still has room to answer.
COMPLETION_BUDGET_FRACTION = 0.10
MIN_COMPLETION_TOKENS = 1_024

# A small allowance for the context message (screen context, attachment names,
# read memory — the memory budget is itself a fraction of the conversation
# budget) appended after the conversation.
CONTEXT_MESSAGE_TOKENS = 1_000

# The conversation needs at least this much room to be usable; below it the
# model is too small for the prompt and tools and the copilot says so plainly.
MIN_CONVERSATION_TOKENS = 2_000

# The running summary is itself bounded, so it can never eat the budget it was
# created to protect. The bound is a *fraction* of the conversation budget (not
# a fixed character count): a summary may use at most this share of the tokens
# the conversation itself may spend, so a small model gets a small summary and a
# large model a large one.
SUMMARY_BUDGET_FRACTION = 0.5

# Read memory (prior reads replayed into the context message) is a cache the
# model can re-read, so it is bounded as a fraction of the conversation budget
# too: a small model keeps little, a large model keeps more.
MEMORY_BUDGET_FRACTION = 0.25

# A rough per-message overhead for the role framing the providers add around
# each message (the ``<im_start>``/role markers and separators).
MESSAGE_OVERHEAD_TOKENS = 4

# Substring → context window (tokens), matched against the model name so a
# provider that did not configure one still gets a sane budget. Longest-first
# match wins; a provider that does configure ``context_window`` overrides this.
_MODEL_CONTEXT_WINDOWS: tuple[tuple[str, int], ...] = (
    ("gpt-4.1", 1_000_000),
    ("gpt-4o", 128_000),
    ("gpt-4-turbo", 128_000),
    ("gpt-4", 8_192),
    ("gpt-3.5", 16_384),
    ("o3", 200_000),
    ("o1", 200_000),
    ("claude", 200_000),
    ("gemini", 1_000_000),
    ("deepseek", 128_000),
    ("llama", 128_000),
    ("mistral", 128_000),
    ("qwen", 128_000),
)


_tiktoken_encoding = None


def _tokenizer():
    """The tiktoken encoder when it is installed, else ``None``.

    Plane does not depend on tiktoken, so the estimate normally uses the
    deterministic fallback below. When a deployment does install it (or carries
    it through the OpenAI SDK), the real BPE count wins, making the budget exact.
    """
    global _tiktoken_encoding
    if _tiktoken_encoding is False:
        return None
    if _tiktoken_encoding is not None:
        return _tiktoken_encoding
    try:
        import tiktoken  # type: ignore

        _tiktoken_encoding = tiktoken.get_encoding("cl100k_base")
    except Exception:  # noqa: BLE001 - optional dependency, fall through
        _tiktoken_encoding = False
        return None
    return _tiktoken_encoding


def estimate_tokens(text: str) -> int:
    """A tiktoken-compatible token estimate for ``text``.

    Uses the real ``cl100k_base`` encoder when tiktoken is installed; otherwise
    approximates cl100k's behaviour: roughly four ASCII characters per token,
    with each non-ASCII code point (CJK, Cyrillic, etc.) counted as one token
    because those rarely merge under the BPE.
    """
    if not text:
        return 0
    encoder = _tokenizer()
    if encoder is not None:
        return len(encoder.encode(text))
    ascii_chars = 0
    other_chars = 0
    for char in text:
        if ord(char) < 128:
            ascii_chars += 1
        else:
            other_chars += 1
    return max(1, (ascii_chars + 3) // 4 + other_chars)


def estimate_message_tokens(message: dict) -> int:
    """Tokens one message contributes: its role framing plus its content."""
    role = message.get("role") if isinstance(message, dict) else None
    role_tokens = 1 if role else 0
    content = message.get("content")
    if isinstance(content, str):
        return MESSAGE_OVERHEAD_TOKENS + role_tokens + estimate_tokens(content)
    return MESSAGE_OVERHEAD_TOKENS + role_tokens


def estimate_messages_tokens(messages, summary: str = "") -> int:
    """Tokens for ``messages`` plus the (already rendered) running ``summary``."""
    total = estimate_tokens(summary)
    for message in messages:
        total += estimate_message_tokens(message)
    return total


def context_window_for(provider) -> int:
    """The provider's context window in tokens, from config, model or default."""
    configured = getattr(provider, "context_window", None)
    if isinstance(configured, int) and configured > 0:
        return configured
    model = (getattr(provider, "model", "") or "").lower()
    for fragment, window in _MODEL_CONTEXT_WINDOWS:
        if fragment in model:
            return window
    return DEFAULT_CONTEXT_WINDOW


# Cached measurements of the static parts of a prompt.
_STATIC_TOKEN_CACHE: dict[str, int] = {}


def _static_tokens(key: str, build) -> int:
    if key not in _STATIC_TOKEN_CACHE:
        _STATIC_TOKEN_CACHE[key] = estimate_tokens(build())
    return _STATIC_TOKEN_CACHE[key]


def prompt_tokens() -> int:
    """Tokens the static system prompt needs."""
    from plane.utils import ai_copilot

    return _static_tokens("prompt", lambda: ai_copilot.SYSTEM_PROMPT)


def base_tools_tokens() -> int:
    """Tokens the base tool schemas need (the general tools, the core work-item
    tools and ``load_tools``) — what every copilot round carries."""
    import json

    from plane.utils import ai_copilot

    return _static_tokens("tools", lambda: json.dumps(ai_copilot.tool_schemas(set())))


def _reserve_for_window(window: int) -> int:
    """Tokens a prompt needs besides the conversation, for a window this size."""
    completion = max(int(window * COMPLETION_BUDGET_FRACTION), MIN_COMPLETION_TOKENS)
    return prompt_tokens() + base_tools_tokens() + completion + CONTEXT_MESSAGE_TOKENS


def reserve_tokens(provider) -> int:
    """Tokens reserved for the prompt, tools, context message and completion for
    this provider's context window."""
    return _reserve_for_window(context_window_for(provider))


def conversation_budget(provider) -> int:
    """The token budget the conversation itself may spend.

    The window minus what the prompt really needs: the measured static system
    prompt and base tool schemas, the context message allowance and a share of
    the window for the completion. A small window gets a small (or no) budget;
    :func:`context_budget_problem` says so plainly when it is too small.
    """
    window = context_window_for(provider)
    return max(window - _reserve_for_window(window), 1)


def minimum_window_tokens() -> int:
    """The smallest context window the copilot's prompt and tools leave usable."""
    window = prompt_tokens() + base_tools_tokens() + CONTEXT_MESSAGE_TOKENS + MIN_CONVERSATION_TOKENS
    while window - _reserve_for_window(window) < MIN_CONVERSATION_TOKENS:
        window += 1
    return window


def context_budget_problem(provider) -> Optional[str]:
    """A plain sentence when the model is too small for the prompt and tools.

    Returns ``None`` when the window leaves a usable conversation budget.
    """
    window = context_window_for(provider)
    if window - _reserve_for_window(window) >= MIN_CONVERSATION_TOKENS:
        return None
    fixed = prompt_tokens() + base_tools_tokens()
    needed = minimum_window_tokens()
    return (
        f"This model's context window is {window:,} tokens, too small for the copilot: "
        f"the system prompt and tool schemas need about {fixed:,} tokens, leaving no room for the "
        f"conversation and the answer. Use a model with a context window of at least {needed:,} tokens, "
        f"or set a larger context window on the provider."
    )


def summary_char_budget(provider) -> int:
    """The character cap for the running summary, derived from the model's budget.

    The summary may use at most ``SUMMARY_BUDGET_FRACTION`` of the conversation's
    token budget, converted to a rough character count (four ASCII characters per
    token, matching :func:`estimate_tokens`). A small model gets a small summary
    and a large model a large one — never a fixed constant.
    """
    token_budget = max(int(conversation_budget(provider) * SUMMARY_BUDGET_FRACTION), 1)
    return token_budget * 4


def memory_char_budget(provider) -> int:
    """The character cap for read memory, derived from the model's budget.

    Read memory may use at most ``MEMORY_BUDGET_FRACTION`` of the conversation's
    token budget, converted to a rough character count (four ASCII characters
    per token). A small model keeps little memory and a large model keeps more —
    never a fixed constant. Trimmed items can always be re-read.
    """
    token_budget = max(int(conversation_budget(provider) * MEMORY_BUDGET_FRACTION), 1)
    return token_budget * 4


@dataclass(frozen=True)
class ContextPlan:
    """The outcome of budgeting one conversation.

    ``messages`` are the recent turns kept verbatim; ``folded`` is the older
    prefix that should be represented by the running ``summary`` instead.
    ``summary_count`` is how many leading messages the summary covers after this
    turn; ``needs_summary`` is true when ``folded`` goes beyond the summary the
    session already holds, so a fresh (re)generation is required. ``total_tokens``
    is the estimated size of ``summary`` + ``messages``, for assertions and
    logging.
    """

    messages: list[dict]
    folded: list[dict]
    summary: str
    summary_count: int
    needs_summary: bool
    total_tokens: int


def plan_context(
    messages,
    *,
    summary: str = "",
    summary_count: int = 0,
    budget: int,
) -> ContextPlan:
    """Budget ``messages`` verbatim vs. folded into the running ``summary``.

    ``messages`` is the full ordered transcript (oldest first) as
    ``{role, content}`` dicts; ``summary`` / ``summary_count`` describe the
    running summary the session already holds. When everything fits, nothing is
    folded. Otherwise the smallest prefix is folded such that ``summary`` + the
    remaining tail fit under ``budget`` (the largest verbatim tail that fits).
    The newest message is always kept verbatim: the only hard guarantee, so the
    user's latest line reaches the model even under a degenerate budget.
    """
    messages = [
        message
        for message in messages
        if isinstance(message, dict) and message.get("role") in ("user", "assistant")
    ]
    n = len(messages)

    def fits(folded_count: int) -> bool:
        return estimate_messages_tokens(messages[folded_count:], summary) <= budget

    if n == 0:
        return ContextPlan(
            messages=[],
            folded=[],
            summary=summary,
            summary_count=summary_count,
            needs_summary=False,
            total_tokens=estimate_tokens(summary),
        )

    if fits(0):
        return ContextPlan(
            messages=list(messages),
            folded=[],
            summary=summary,
            summary_count=summary_count,
            needs_summary=False,
            total_tokens=estimate_messages_tokens(messages, summary),
        )

    # Fold the smallest prefix that fits (largest possible verbatim tail), never
    # folding the newest message away.
    folded_count = n - 1
    for candidate in range(1, n):
        if fits(candidate):
            folded_count = candidate
            break

    needs_summary = bool(folded_count) and folded_count > summary_count
    return ContextPlan(
        messages=messages[folded_count:],
        folded=messages[:folded_count],
        summary=summary,
        summary_count=max(summary_count, folded_count),
        needs_summary=needs_summary,
        total_tokens=estimate_messages_tokens(messages[folded_count:], summary),
    )


SUMMARISE_SYSTEM_PROMPT = (
    "You compress the earlier turns of a conversation into a concise running "
    "summary. The summary is injected back as context for later turns, so keep "
    "everything a future reply would need to stay coherent: decisions, facts, "
    "the user's preferences and goals, and any outstanding actions.\n"
    "Preserve the exact identifiers of every entity mentioned or changed — work "
    "items (e.g. OWNIT-12), projects, cycles, modules, pages, members, labels "
    "and states — because later replies will look those up.\n"
    "Drop pleasantries, restated questions and anything a later turn can re-derive. "
    "Write only the updated running summary, as plain prose with identifiers intact. "
    "Do not address the user."
)


def _render_transcript(messages) -> str:
    lines: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role") or "?"
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            lines.append(f"<{role}>\n{content}\n</{role}>")
    return "\n".join(lines)


def _clip_summary(summary: str, max_chars: int) -> str:
    """Keep ``summary`` within ``max_chars`` without cutting mid-sentence.

    Prefer the last sentence or line boundary at or before the limit; then the
    last word boundary; only if the text has none of those, cut at the limit.
    """
    if max_chars is None or len(summary) <= max_chars:
        return summary
    window = summary[:max_chars]
    for boundary in ("\n", ". ", "! ", "? ", "。) ", "；"):
        index = window.rfind(boundary)
        if index > 0:
            # Keep the sentence's terminator, drop the trailing space.
            return window[: index + len(boundary)].rstrip()
    space = window.rfind(" ")
    if space > 0:
        return window[:space].rstrip()
    return window


def summarise_conversation(
    client,
    model: str,
    messages,
    existing_summary: str = "",
    max_chars: Optional[int] = None,
) -> str:
    """Fold ``messages`` into the running summary, keeping identifiers.

    ``messages`` are the turns not yet covered by ``existing_summary``; the model
    returns the complete updated summary (existing summary folded in), which is
    then bounded to ``max_chars`` so a runaway summary can never eat the budget.
    ``max_chars`` is derived from the model's budget by the caller
    (:func:`summary_char_budget`); the summary is clipped at a sentence or word
    boundary, never mid-sentence. When omitted, the summary is not truncated.
    A non-streaming call — the only provider call in this module, and the one the
    stub model in tests keys off (``stream=False``).
    """
    transcript = _render_transcript(messages)
    if existing_summary.strip():
        existing_block = f"<existing_summary>\n{existing_summary}\n</existing_summary>"
        body = f"{existing_block}\n\n<new_turns>\n{transcript}\n</new_turns>"
    else:
        body = f"<new_turns>\n{transcript}\n</new_turns>"

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SUMMARISE_SYSTEM_PROMPT},
            {"role": "user", "content": body},
        ],
        stream=False,
    )
    try:
        content = response.choices[0].message.content
    except Exception:  # noqa: BLE001 - a provider deviation must not kill the turn
        content = ""
    summary = (content or "").strip()
    if existing_summary.strip() and not summary:
        summary = existing_summary
    if max_chars is not None:
        summary = _clip_summary(summary, max_chars)
    return summary


def fold_new_messages(messages, summary_count: int, folded_count: int):
    """The prefix slice not yet covered by the summary, for regeneration.

    When ``plan_context`` decides to fold up to ``folded_count`` messages and the
    summary already covers ``summary_count``, only
    ``messages[summary_count:folded_count]`` are new and need summarising.
    """
    if folded_count <= summary_count:
        return []
    return messages[summary_count:folded_count]

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Where a copilot turn's live "Thinking" text comes from, and how to read it.

Three sources, in the order the panel expects them:

``native``
    The provider streams reasoning on its own field — ``reasoning_content``
    (DeepSeek, vLLM, several OpenAI-compatible servers), ``reasoning``
    (OpenRouter), ``thinking`` — alongside the answer. Read defensively: any of
    these may be absent, empty, or arrive on only some chunks.

``inline``
    The provider has no reasoning channel but the model writes its working
    inside ``<thinking>…</thinking>`` (or ``<thought>``) in the text itself. The
    tags are stripped live, so they never reach the answer, and the text between
    them is the thinking block.

``fallback``
    Neither: no reasoning field and no inline tags. The prompt asks the model
    for a short plain-words working note before each group of tool calls and
    before the final answer, and that note streams into the same block. It costs
    no extra model call; it is the model's own words, just asked for directly.
    Last resort only: a model in ``auto``/``inline`` mode is told up front to
    write ``<thinking>`` (see :data:`INLINE_THINKING_INSTRUCTION`), and the note
    is asked solely when a round ignored it and produced no thinking at all.

The mode is detected, not configured: the first chunk that carries a native
reasoning field, or the first inline tag in the text, picks it for the turn. A
per-provider override pins it instead (``reasoning_source`` on the provider),
for a server whose reasoning field arrives in a shape auto-detection misses.

This module is pure parsing — no Django, no network — so it is unit-testable
against every chunk boundary.
"""

from __future__ import annotations

import re
from typing import Iterable

SOURCE_AUTO = "auto"
SOURCE_NATIVE = "native"
SOURCE_INLINE = "inline"
SOURCE_FALLBACK = "fallback"

# The per-provider override values (``UserAIProvider.reasoning_source``).
SOURCE_CHOICES = (SOURCE_AUTO, SOURCE_NATIVE, SOURCE_INLINE, SOURCE_FALLBACK)

# The delta fields a provider may carry reasoning on, most specific first.
_NATIVE_FIELDS = ("reasoning_content", "reasoning", "thinking", "reasoning_text")

# Inline working tags. Matched case-insensitively; a closing tag with no opener
# is dropped rather than shown (a provider may strip the opener of a truncated
# stream). ``<thinking>`` and ``<thought>`` are the two models actually emit.
_OPEN_TAGS = ("thinking", "thought", "reasoning")

_OPEN_RE = re.compile(r"<(thinking|thought|reasoning)>", re.IGNORECASE)
_CLOSE_RE = re.compile(r"</(thinking|thought|reasoning)>", re.IGNORECASE)

# The longest tag prefix we might have to hold back at a chunk boundary:
# ``</thinking>`` (a full tag) or ``<reasoning>``; compare lower-cased.
_MAX_TAG = max(len(f"</{tag}>") for tag in _OPEN_TAGS)


def native_reasoning(delta) -> str:
    """The reasoning text on one provider chunk's delta, or ``""``.

    Reads every known field and joins what is there, so a provider that names
    it differently, or sends two, still produces one stream. Values that are
    not strings (a structured block, ``None``) are ignored rather than shown.
    """
    if delta is None:
        return ""
    parts = []
    for field in _NATIVE_FIELDS:
        value = getattr(delta, field, None) if not isinstance(delta, dict) else delta.get(field)
        if isinstance(value, str) and value:
            parts.append(value)
    return "".join(parts)


def resolve_source(override: str = SOURCE_AUTO) -> str:
    """The override, or ``auto`` when it is blank/unknown.

    ``auto`` means "detect per turn". An override pins the source for every turn
    on that provider, including ``fallback`` on a provider whose reasoning field
    exists but reads badly.
    """
    override = (override or "").strip().lower()
    return override if override in SOURCE_CHOICES else SOURCE_AUTO


# Asked of a model whose provider has no reasoning channel: write the working
# inside the tags, which :class:`InlineThinkingParser` strips into the thinking
# block live, so the thought still streams word by word in the same round. It is
# a system-prompt line, so it must not read as something to answer.
INLINE_THINKING_INSTRUCTION = (
    "Thinking: write your working inside <thinking>…</thinking> tags, never as the answer. "
    "Put one short block before each tool call and before your final answer, one or two "
    "sentences in plain English — what you are about to do and what you expect to learn — "
    "not a recap of the request. The user sees it as your thinking, not as your answer."
)


def wants_inline_thinking(source: str, seen_native: bool = False, wrote_thinking: bool = False) -> bool:
    """Whether this round's prompt should ask the model to think in tags.

    Only ``auto``/``inline`` providers (the ones with no reasoning field of
    their own) that showed no reasoning yet. Once native reasoning has been
    seen, or the model already wrote a tag, the earlier instruction still stands
    (the text already contains the tags it was asked for) and asking again would
    only repeat it, so it is left out.
    """
    return source in (SOURCE_AUTO, SOURCE_INLINE) and not seen_native and not wrote_thinking


class InlineThinkingParser:
    """Split a streamed answer into answer text and inline thinking text.

    Feed each ``delta.content`` to :meth:`feed`; it returns ``(answer, thinking)``.
    Tag-looking text at the end of a chunk is held back until the next chunk can
    complete or refute it, so ``"…<thin"`` + ``"king>why…"`` is recognised across
    a split instead of leaking ``<thin`` into the answer. The held tail is
    released by :meth:`flush` when the stream ends.

    ``seen_tag`` becomes true once any working tag has been seen, which is how
    auto-detection chooses ``inline`` for the turn.
    """

    def __init__(self) -> None:
        self._in_thinking = False
        self._pending = ""
        self.seen_tag = False

    def feed(self, text: str) -> tuple[str, str]:
        if not text:
            return "", ""
        buffer = self._pending + text
        self._pending = ""
        answer: list[str] = []
        thinking: list[str] = []
        i = 0
        while i < len(buffer):
            if self._in_thinking:
                match = _CLOSE_RE.search(buffer, i)
                if match is None:
                    # No close tag yet: everything after a possible partial tag
                    # is thinking text, the possible partial tag is held back.
                    hold = _partial_tag_start(buffer, i)
                    thinking.append(buffer[i:hold])
                    self._pending = buffer[hold:]
                    break
                thinking.append(buffer[i : match.start()])
                self._in_thinking = False
                i = match.end()
                continue
            match = _OPEN_RE.search(buffer, i)
            if match is None:
                hold = _partial_tag_start(buffer, i)
                answer.append(buffer[i:hold])
                self._pending = buffer[hold:]
                break
            answer.append(buffer[i : match.start()])
            self._in_thinking = True
            self.seen_tag = True
            i = match.end()
        return "".join(answer), "".join(thinking)

    def flush(self) -> tuple[str, str]:
        """Release anything held back at the end of the stream.

        A half-written tag at the very end (``"…results <thin"``) is real text
        the model wanted shown: it is not a tag, so it goes wherever the parser
        currently is, never silently dropped.
        """
        held, self._pending = self._pending, ""
        if not held:
            return "", ""
        return ("", held) if self._in_thinking else (held, "")


def _partial_tag_start(buffer: str, start: int) -> int:
    """Index where a tag-looking suffix begins, or ``len(buffer)`` if none.

    Only a suffix that could still become ``<thinking>``/``</thought>`` etc. when
    the next chunk arrives is held; a lone ``<`` in ordinary text ("a < b") is
    released immediately, because no working tag can be completed from it.
    """
    window = buffer[max(start, len(buffer) - _MAX_TAG) :].lower()
    for size in range(len(window), 0, -1):
        tail = window[-size:]
        if any(tag.startswith(tail) for tag in _TAG_FORMS):
            return len(buffer) - size
    return len(buffer)


_TAG_FORMS = tuple([f"<{tag}>" for tag in _OPEN_TAGS] + [f"</{tag}>" for tag in _OPEN_TAGS])


def strip_inline_thinking(text: str) -> tuple[str, str]:
    """Split a whole (already complete) text into ``(answer, thinking)``.

    Used where a turn is read back rather than streamed — the fallback note that
    is saved with a message, and any provider that sends everything in one chunk.
    """
    parser = InlineThinkingParser()
    answer, thinking = parser.feed(text)
    tail_answer, tail_thinking = parser.flush()
    return answer + tail_answer, thinking + tail_thinking


def join_notes(notes: Iterable[str]) -> str:
    """The display text of a turn's thinking, one note per paragraph."""
    return "\n\n".join(note.strip() for note in notes if note and note.strip())

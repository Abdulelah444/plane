# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Remember what the copilot has already read, across turns.

A follow-up question about an item the copilot read a turn ago should not make
it fetch the item again. Read-tool results are therefore compacted to a small
record — identifier, name, outline and the page of text that was returned —
and injected into later turns as plain text. Outlines are kept the longest:
they are cheap and carry every heading, so when the memory exceeds its budget
the full page text is dropped oldest-first, then oldest records, and only in
the last resort an outline.

This module is pure: it turns result dicts into a bounded, rendered memory
string. The caller (``ai_copilot``) owns when and where it is injected.
"""

from __future__ import annotations

import json
from typing import Any, Optional

# How much conversation memory a turn may carry is derived from the model's
# budget (``copilot_context.memory_char_budget``) — never a fixed constant.
# Trimming is safe: a trimmed item can always be read again.
#
# Marker fields carried inside the kept records so the rendered memory can tell
# the model plainly that it was trimmed (and therefore to re-read):
TEXT_OMITTED_KEY = "_text_omitted"
DROPPED_KEY = "_dropped"

# The content keys that hold a read page, in priority order.
_TEXT_KEYS = ("description_text", "text", "content")


def compact_result(result: Any) -> Optional[dict]:
    """Reduce one read-tool result to its durable parts, or ``None``.

    Only document-like results (those with an ``outline`` or a page of text
    under a stable identifier) are remembered; bare lists and counts are cheap
    to re-run and change too often to be worth caching.
    """
    if not isinstance(result, dict):
        return None

    identifier = result.get("identifier") or result.get("path") or result.get("id")
    if identifier is None:
        return None

    outline = result.get("outline")
    outline = outline if isinstance(outline, list) else []
    text = ""
    for key in _TEXT_KEYS:
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            text = value
            break

    if not outline and not text:
        return None

    record: dict = {
        "identifier": str(identifier),
        "name": result.get("name") or result.get("section_name") or "",
        "outline": [
            {
                "id": entry.get("id"),
                "name": entry.get("name"),
                "size": entry.get("size"),
                "empty": entry.get("empty"),
            }
            for entry in outline
            if isinstance(entry, dict)
        ],
    }
    if text:
        record["text"] = text
    return record


def memory_size(memory: list[dict]) -> int:
    return len(json.dumps(memory, ensure_ascii=False, default=str))


def _record_id(record: dict) -> str:
    return str(record.get("identifier") or record.get("name") or "")


def trim_memory(memory: list[dict], cap: int) -> list[dict]:
    """Bound ``memory`` to ``cap`` chars, keeping outlines longest.

    Drop full page text oldest-first, then drop the oldest records, and only
    finally truncate the newest record's own text. Never mutates its input.

    Marks what was trimmed inside the kept records so :func:`render_memory` can
    tell the model plainly that memory was trimmed (and therefore to re-read):
    a record whose text was dropped carries ``_text_omitted``; the newest kept
    record carries ``_dropped`` with the identifiers that were removed.
    """
    memory = [dict(record) for record in memory if isinstance(record, dict)]
    cap = max(cap, 1)
    dropped: list[str] = []

    # 1. Drop page text (oldest first), keeping every outline.
    for record in memory:
        if memory_size(memory) <= cap:
            break
        if record.pop("text", None) is not None:
            record[TEXT_OMITTED_KEY] = True

    # 2. Drop the oldest records entirely.
    while len(memory) > 1 and memory_size(memory) > cap:
        dropped.append(_record_id(memory.pop(0)))

    # 3. Last resort: shrink the newest record's own text to what fits.
    if memory and memory_size(memory) > cap:
        last = memory[-1]
        text = last.get("text")
        if isinstance(text, str) and text:
            over = memory_size(memory) - cap
            keep = len(text) - over - 64
            if keep > 20:
                last["text"] = text[:keep] + "…"
                last[TEXT_OMITTED_KEY] = True
            else:
                last.pop("text", None)
                last[TEXT_OMITTED_KEY] = True
        if memory_size(memory) > cap:
            dropped.append(_record_id(memory.pop()))

    if dropped and memory:
        existing = list(memory[-1].get(DROPPED_KEY) or [])
        memory[-1][DROPPED_KEY] = [*dropped, *existing]
    if dropped:
        # Make sure the dropped note fits too: drop the dropped note's overflow
        # from the text of the newest record if the marker pushed it over.
        while memory and memory_size(memory) > cap:
            last = memory[-1]
            text = last.get("text")
            if isinstance(text, str) and len(text) > 20:
                last["text"] = text[: max(20, len(text) // 2)] + "…"
                last[TEXT_OMITTED_KEY] = True
            else:
                break
    if not memory and dropped:
        # Every record was dropped: keep a notice so the model knows memory was
        # trimmed (and to re-read) instead of silently seeing no memory at all.
        return [{"identifier": "", "name": "", "outline": [], DROPPED_KEY: dropped}]
    return memory


def remember(memory: list[dict], result: Any, cap: Optional[int] = None) -> list[dict]:
    """Append a read result to memory, trimming it to ``cap`` when one is given."""
    record = compact_result(result)
    if record is None:
        return list(memory)
    if cap is None:
        return [*memory, record]
    return trim_memory([*memory, record], cap)


def _has_body(record: dict) -> bool:
    """True when the record carries something beyond trim notices."""
    return bool(
        str(record.get("identifier") or record.get("name") or "")
        or (record.get("outline") or [])
        or isinstance(record.get("text"), str)
        or record.get(TEXT_OMITTED_KEY)
    )


def render_memory(memory: list[dict]) -> str:
    """Render prior reads as text the model can answer from, or ``""``."""
    memory = [record for record in memory if isinstance(record, dict)]
    if not memory:
        return ""

    body = [record for record in memory if _has_body(record)]
    lines: list[str] = []
    if body:
        lines.append(
            "You have already read these in this conversation. Prefer this memory "
            "over re-fetching; only re-read if the user asks for fresh data:"
        )
    for record in body:
        identifier = str(record.get("identifier") or record.get("name") or "")
        lines.append("")
        lines.append(f"## {identifier}")
        outline = record.get("outline") or []
        if outline:
            lines.append("Outline (id, heading, size; 'empty' means no content):")
            for entry in outline:
                name = str(entry.get("name") or "")
                size = entry.get("size")
                if entry.get("empty"):
                    size_label = "empty"
                else:
                    size_label = f"{size} chars" if isinstance(size, int) else "unknown"
                lines.append(f"- {entry.get('id')} {name} ({size_label})")
        text = record.get("text")
        if isinstance(text, str) and text.strip():
            lines.append("Text already read:")
            lines.append(text)
        elif record.get(TEXT_OMITTED_KEY):
            lines.append("Text already read: omitted to fit the memory budget — re-read it if you need it.")
    # Say plainly when memory was trimmed, so the model knows to re-read.
    dropped: list[str] = []
    for record in memory:
        dropped.extend(str(item) for item in (record.get(DROPPED_KEY) or []))
    omitted = [str(r.get("identifier") or r.get("name") or "") for r in memory if r.get(TEXT_OMITTED_KEY)]
    if dropped or omitted:
        lines.append("")
        lines.append("Memory was trimmed to fit the model's context:")
        if omitted:
            lines.append("- Text was omitted for: " + ", ".join(sorted(set(omitted))) + ".")
        if dropped:
            lines.append("- These earlier reads were dropped: " + ", ".join(sorted(set(dropped))) + ".")
        lines.append("Re-read an item if you need its full content.")
    return "\n".join(lines)

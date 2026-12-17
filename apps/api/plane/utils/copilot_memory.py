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

# How much conversation memory a turn may carry, in characters of the compact
# JSON. A generous fraction of the result cap — outlines compress well.
DEFAULT_MEMORY_CHARS = 12_000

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


def trim_memory(memory: list[dict], cap: int) -> list[dict]:
    """Bound ``memory`` to ``cap`` chars, keeping outlines longest.

    Drop full page text oldest-first, then drop the oldest records, and only
    finally truncate the newest record's own text. Never mutates its input.
    """
    memory = [dict(record) for record in memory if isinstance(record, dict)]
    cap = max(cap, 1)

    # 1. Drop page text (oldest first), keeping every outline.
    for record in memory:
        if memory_size(memory) <= cap:
            return memory
        record.pop("text", None)

    # 2. Drop the oldest records entirely.
    while len(memory) > 1 and memory_size(memory) > cap:
        memory.pop(0)

    # 3. Last resort: shrink the newest record's own text to what fits.
    if memory and memory_size(memory) > cap:
        last = memory[-1]
        text = last.get("text")
        if isinstance(text, str) and text:
            over = memory_size(memory) - cap
            keep = len(text) - over - 64
            if keep > 20:
                last["text"] = text[:keep] + "…"
            else:
                last.pop("text", None)
        if memory_size(memory) > cap:
            memory.pop()

    return memory


def remember(memory: list[dict], result: Any, cap: int = DEFAULT_MEMORY_CHARS) -> list[dict]:
    """Append a read result to memory and trim it to ``cap``."""
    record = compact_result(result)
    if record is None:
        return list(memory)
    return trim_memory([*memory, record], cap)


def render_memory(memory: list[dict]) -> str:
    """Render prior reads as text the model can answer from, or ``""``."""
    memory = [record for record in memory if isinstance(record, dict)]
    if not memory:
        return ""

    lines = [
        "You have already read these in this conversation. Prefer this memory "
        "over re-fetching; only re-read if the user asks for fresh data:",
    ]
    for record in memory:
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
    return "\n".join(lines)

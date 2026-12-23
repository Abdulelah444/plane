# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Which fenced code blocks in an answer are visuals.

A ```mermaid or ```html fence in the copilot's answer is a visual the chat draws
(and offers to place) rather than a code block to copy. The client renders the
answer from its Markdown, so this module is only the record kept *with the
message*: which fences are visuals, in which order, and how each is described.
One classifier on the server (here) and one on the client
(``apps/web/components/copilot/copilot-visual-place.ts``) must agree, because a
reloaded message and a streaming one are drawn by the same component.

Deliberately narrow: an unclosed fence, an empty fence or any other language is
ordinary code and is never promoted into a drawing.
"""

from __future__ import annotations

#: The fence languages the chat draws: Mermaid (``mmd`` is its short alias) and
#: a complete HTML document, which only ever renders inside the sandboxed frame.
VISUAL_FENCE_LANGUAGES = ("mermaid", "mmd", "html")

_FENCE = "```"


def _language(info: str) -> str:
    """The language token of a fence's info string (``mermaid title="x"`` -> ``mermaid``)."""
    text = (info or "").strip()
    if not text:
        return ""
    return text.split()[0].strip().lower()


def _caption_near(lines: list[str], opening: int) -> str:
    """The line just above a fence, when it reads like a caption and not prose.

    A short line (a heading, a bold label, a sentence without its full stop) is
    what a reader would call the diagram's name; it is used for the visual's
    caption. Anything longer, or a blank line, means it has no caption of its
    own — and a caption is never copied out of another fence.
    """
    index = opening - 1
    while index >= 0 and not lines[index].strip():
        index -= 1
    if index < 0:
        return ""
    text = lines[index].strip()
    if text.startswith(_FENCE) or text.startswith("|") or text.startswith(">") or len(text) > 120:
        return ""
    if text.endswith((".", "!", "?")):
        return ""
    return text.lstrip("#").strip().strip("*").strip()


def visual_fences(content: str) -> list[dict]:
    """Every visual fence in ``content``, in order: ``{kind, index, caption}``.

    ``index`` counts fenced blocks from zero, the same order the client sees, so
    a fence can be matched to its record however the answer was rendered.
    """
    text = (content or "").replace("\r\n", "\n")
    lines = text.split("\n")
    found: list[dict] = []
    index = 0
    position = 0
    while position < len(lines):
        stripped = lines[position].strip()
        if not stripped.startswith(_FENCE):
            position += 1
            continue
        opening = position
        info = stripped[len(_FENCE) :]
        position += 1
        while position < len(lines) and not lines[position].strip().startswith(_FENCE):
            position += 1
        closed = position < len(lines)
        body = lines[opening + 1 : position]
        # Step past the closing fence; an unclosed one ends at the document.
        if closed:
            position += 1
        language = _language(info)
        if closed and language in VISUAL_FENCE_LANGUAGES and any(line.strip() for line in body):
            found.append(
                {
                    "kind": "html" if language == "html" else "mermaid",
                    "index": index,
                    "caption": _caption_near(lines, opening),
                }
            )
        index += 1
    return found

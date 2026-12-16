# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Markdown -> editor HTML for *free-text* template sections only.

A template section that declares typed ``blocks`` is never rendered from
Markdown: the model returns JSON and ``template_blocks.render_blocks`` builds
the nodes. But a section with no blocks is "free text", and there the model's
answer is Markdown, which must land in the editor as real nodes:

* GFM tables become real ``<table>`` (never a line of literal pipes),
* ``- [ ]`` becomes a task list with the text beside the box,
* a leading heading that just repeats the section heading is dropped,
* headings, lists, quotes, code and inline emphasis are supported.

This is intentionally a small, dependency-free GFM subset: the editor needs
exactly these node types, and a full Markdown engine would emit nodes the
sanitizer then strips.
"""

from __future__ import annotations

import html as _html
import re

_FENCE = re.compile(r"^\s{0,3}(```|~~~)\s*([\w+-]*)")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_TASK_ITEM = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_HR = re.compile(r"^\s{0,3}([-*_])\s*(?:\1\s*){2,}$")
_TABLE_DIVIDER = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _inline(text: str) -> str:
    """Bold, italic, code, links — and nothing else (everything is escaped)."""
    out = _html.escape(text or "")

    def link(match):
        return f'<a href="{_html.escape(match.group(2), quote=True)}">{match.group(1)}</a>'

    out = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", link, out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", out)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return out


def _split_row(line: str) -> list[str]:
    """Split a GFM table row into cells, honouring escaped pipes."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _is_table_start(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines):
        return False
    head = lines[index]
    separator = lines[index + 1]
    if "|" not in head:
        return False
    return bool(_TABLE_DIVIDER.match(separator)) and "|" in separator


def _task_item_html(checked: bool, text: str) -> str:
    # Text lives in the same block as the box (not on the next line).
    return (
        f'<li data-type="taskItem" data-checked="{"true" if checked else "false"}">'
        '<label><input type="checkbox"' + (" checked" if checked else "") + "><span></span></label>"
        f"<div><p>{_inline(text)}</p></div></li>"
    )


def markdown_to_editor_html(markdown: str, section_heading: str | None = None) -> str:
    """Convert a free-text section's Markdown to editor HTML."""
    if not markdown or not markdown.strip():
        return ""

    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    index = 0
    dropped_heading = False

    def flush_paragraph(buffer: list[str]):
        if buffer:
            out.append("<p>" + _inline(" ".join(buffer).strip()) + "</p>")
            buffer.clear()

    paragraph: list[str] = []

    while index < len(lines):
        line = lines[index]

        if not line.strip():
            flush_paragraph(paragraph)
            index += 1
            continue

        fence = _FENCE.match(line)
        if fence:
            flush_paragraph(paragraph)
            marker = fence.group(1)
            code: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith(marker):
                code.append(lines[index])
                index += 1
            index += 1
            out.append("<pre><code>" + _html.escape("\n".join(code)) + "</code></pre>")
            continue

        heading = _HEADING.match(line)
        if heading:
            flush_paragraph(paragraph)
            level = min(len(heading.group(1)) + 1, 6)  # never an h1 (the doc title)
            text = heading.group(2).strip()
            # Drop one heading that merely repeats the section's own heading.
            if (
                section_heading
                and not dropped_heading
                and not out
                and text.lower() == section_heading.strip().lower()
            ):
                dropped_heading = True
                index += 1
                continue
            out.append(f"<h{level}>{_inline(text)}</h{level}>")
            index += 1
            continue

        if _is_table_start(lines, index):
            flush_paragraph(paragraph)
            header = _split_row(lines[index])
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                rows.append(_split_row(lines[index]))
                index += 1
            head_cells = "".join(f"<th>{_inline(cell)}</th>" for cell in header)
            body = "".join(
                "<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in row) + "</tr>" for row in rows
            )
            out.append(f"<table><thead><tr>{head_cells}</tr></thead><tbody>{body}</tbody></table>")
            continue

        if _HR.match(line):
            flush_paragraph(paragraph)
            out.append("<hr>")
            index += 1
            continue

        # A contiguous run of task items becomes one task list.
        if _TASK_ITEM.match(line):
            flush_paragraph(paragraph)
            items: list[str] = []
            while index < len(lines):
                match = _TASK_ITEM.match(lines[index])
                if not match:
                    break
                items.append(_task_item_html(match.group(1).lower() == "x", match.group(2)))
                index += 1
            out.append('<ul data-type="taskList">' + "".join(items) + "</ul>")
            continue

        bullet = _BULLET.match(line)
        ordered = _ORDERED.match(line)
        if bullet or ordered:
            flush_paragraph(paragraph)
            tag = "ol" if ordered else "ul"
            pattern = _ORDERED if ordered else _BULLET
            items = []
            while index < len(lines):
                match = pattern.match(lines[index])
                if not match or _TASK_ITEM.match(lines[index]):
                    break
                items.append(f"<li><p>{_inline(match.group(1))}</p></li>")
                index += 1
            out.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
            continue

        quote = _QUOTE.match(line)
        if quote:
            flush_paragraph(paragraph)
            quoted: list[str] = []
            while index < len(lines):
                match = _QUOTE.match(lines[index])
                if not match:
                    break
                quoted.append(match.group(1))
                index += 1
            out.append("<blockquote><p>" + _inline(" ".join(quoted)) + "</p></blockquote>")
            continue

        paragraph.append(line.strip())
        index += 1

    flush_paragraph(paragraph)
    return "".join(out)

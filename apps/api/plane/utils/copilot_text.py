# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Readable Markdown and bounded paging for long tool results.

Long documents (work item descriptions, vault files) are not useful to a model
once somebody slices their JSON at an arbitrary character. Instead every long
result is rendered as clean Markdown, accompanied by an outline of its headings
with their sizes, and paged with an explicit ``truncated`` flag and ``cursor``.
A model that only needs one part of a document can ask for that ``section``
directly.

The result cap is not a global constant: it can be configured per AI provider
(``max_result_chars``), per request through a contextvar, or by deployment
settings/environment.
"""

from __future__ import annotations

import base64
import copy
import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

from bs4 import BeautifulSoup, Comment, Declaration, Doctype, NavigableString, ProcessingInstruction, Tag

from plane.utils.comment_marks import strip_comment_marks

# Historical cap, now only the fallback when nothing configures one.
DEFAULT_RESULT_CHARS = 12_000
MIN_RESULT_CHARS = 1

_CAP_ENV_NAMES = (
    "COPILOT_MAX_RESULT_CHARS",
    "AI_COPILOT_MAX_RESULT_CHARS",
    "COPILOT_RESULT_CHARS",
    "AI_MAX_RESULT_CHARS",
    "LLM_MAX_RESULT_CHARS",
    "COPILOT_RESULT_CAP",
)

_CAP_PROVIDER_ATTRS = (
    "max_result_chars",
    "result_cap",
    "result_cap_chars",
    "max_chars",
    "char_limit",
    "result_limit",
    "tool_result_limit",
    "max_tool_result_chars",
    "copilot_max_result_chars",
)

_cap_var: ContextVar[Optional[int]] = ContextVar("copilot_result_cap", default=None)

_SKIP_TAGS = {"script", "style", "noscript", "template", "head"}
# Non-content string nodes: comments and the markup declarations a parser
# surfaces (doctype, XML declarations, processing instructions). These are not
# text the model should read, so they are dropped wherever a comment is.
_SKIP_STRINGS = (Comment, Doctype, Declaration, ProcessingInstruction)
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "body",
    "div",
    "dl",
    "dt",
    "dd",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "header",
    "hgroup",
    "hr",
    "html",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "ul",
    *_HEADING_TAGS,
}

_HEADING_LINE_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")


def _as_positive_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < 1:
        return None
    return number


def configured_result_cap() -> Optional[int]:
    """A deployment-level cap from Django settings or environment variables."""
    try:
        from django.conf import settings

        for name in _CAP_ENV_NAMES:
            value = _as_positive_int(getattr(settings, name, None))
            if value is not None:
                return value
    except Exception:
        # Settings can be unconfigured when this module is used standalone.
        pass
    for name in _CAP_ENV_NAMES:
        value = _as_positive_int(os.environ.get(name))
        if value is not None:
            return value
    return None


def provider_result_cap(provider: Any = None) -> Optional[int]:
    """The cap configured on a resolved provider, if any."""
    if provider is None:
        return None
    if isinstance(provider, dict):
        for name in _CAP_PROVIDER_ATTRS:
            if name in provider:
                value = _as_positive_int(provider.get(name))
                if value is not None:
                    return value
        return None
    for name in _CAP_PROVIDER_ATTRS:
        value = _as_positive_int(getattr(provider, name, None))
        if value is not None:
            return value
    return None


def current_result_cap(provider: Any = None) -> int:
    """Effective result cap for the active call."""
    provider_cap = provider_result_cap(provider)
    if provider_cap is not None:
        return provider_cap
    contextual = _cap_var.get()
    if contextual is not None:
        return contextual
    configured = configured_result_cap()
    if configured is not None:
        return configured
    return DEFAULT_RESULT_CHARS


@contextmanager
def result_cap(limit: Optional[int]) -> Iterator[None]:
    """Set the active result cap for the duration of a tool turn."""
    token = _cap_var.set(_as_positive_int(limit))
    try:
        yield
    finally:
        _cap_var.reset(token)


# ---------------------------------------------------------------------------
# HTML -> Markdown
# ---------------------------------------------------------------------------


def _collapse_space(value: str) -> str:
    return re.sub(r"[ \t\r\n\f\v]+", " ", value.replace("\xa0", " ")).strip()


def _plain_text(node: Any) -> str:
    if isinstance(node, NavigableString):
        if isinstance(node, _SKIP_STRINGS):
            return ""
        return _collapse_space(str(node))
    if not isinstance(node, Tag):
        return ""
    if node.name and node.name.lower() in _SKIP_TAGS:
        return ""
    return _collapse_space(node.get_text(" "))


def _inline(node: Any) -> str:
    """Inline Markdown for a node, never its HTML markup."""
    if isinstance(node, NavigableString):
        if isinstance(node, _SKIP_STRINGS):
            return ""
        return re.sub(r"[ \t\r\n\f\v]+", " ", str(node).replace("\xa0", " "))
    if not isinstance(node, Tag):
        return ""
    name = (node.name or "").lower()
    if name in _SKIP_TAGS:
        return ""
    if name == "br":
        return "\n"
    if name == "img":
        alt = _collapse_space(node.get("alt") or "")
        return f"![{alt}]" if alt else ""
    if name == "hr":
        return "\n\n---\n\n"

    inner = "".join(_inline(child) for child in node.children)
    stripped = inner.strip()

    if name in ("strong", "b"):
        return f"**{stripped}**" if stripped else ""
    if name in ("em", "i"):
        return f"*{stripped}*" if stripped else ""
    if name in ("del", "s", "strike"):
        return f"~~{stripped}~~" if stripped else ""
    if name == "code":
        if not stripped:
            return ""
        ticks = "``" if "`" in stripped else "`"
        return f"{ticks}{inner.strip()}{ticks}"
    if name == "a":
        href = (node.get("href") or "").strip()
        if stripped and href and not href.lower().startswith(("javascript:", "data:")):
            return f"[{stripped}]({href})"
        return stripped
    return inner


def _inline_children(node: Tag) -> str:
    return "".join(_inline(child) for child in node.children)


def _render_list(node: Tag, ordered: bool, depth: int = 0) -> str:
    lines: list[str] = []
    index = 0
    for item in node.find_all("li", recursive=False):
        index += 1
        pieces: list[str] = []
        nested: list[Tag] = []
        for child in item.children:
            if isinstance(child, Tag) and (child.name or "").lower() in ("ul", "ol"):
                nested.append(child)
            elif isinstance(child, Tag) and (child.name or "").lower() in _BLOCK_TAGS:
                rendered = _block(child).strip()
                if rendered:
                    pieces.append(rendered)
            else:
                pieces.append(_inline(child))
        text = _collapse_space(" ".join(pieces))
        prefix = f"{index}. " if ordered else "- "
        indent = "  " * depth
        lines.append(f"{indent}{prefix}{text}".rstrip())
        for sub in nested:
            sub_text = _render_list(sub, (sub.name or "").lower() == "ol", depth + 1)
            if sub_text:
                lines.append(sub_text)
    return "\n".join(lines)


def _render_table(node: Tag) -> str:
    rows: list[list[str]] = []
    for row in node.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if not cells:
            cells = row.find_all(["th", "td"])
        if not cells:
            continue
        rendered = []
        for cell in cells:
            value = _collapse_space(_inline_children(cell)).replace("|", "\\|")
            rendered.append(value)
        rows.append(rendered)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    matrix = [row + [""] * (width - len(row)) for row in rows]
    body = matrix[1:]
    header = matrix[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in body:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _render_children(node: Tag) -> str:
    parts: list[str] = []
    inline_parts: list[str] = []

    def flush_inline() -> None:
        if inline_parts:
            value = _collapse_space("".join(inline_parts))
            # Preserve intentional line breaks introduced by <br>.
            raw = "".join(inline_parts)
            if "\n" in raw:
                lines = [_collapse_space(line) for line in raw.split("\n")]
                value = "  \n".join(line for line in lines if line)
            if value:
                parts.append(value)
            inline_parts.clear()

    for child in node.children:
        child_name = (child.name or "").lower() if isinstance(child, Tag) else ""
        if isinstance(child, Tag) and child_name in _BLOCK_TAGS:
            flush_inline()
            rendered = _block(child).strip()
            if rendered:
                parts.append(rendered)
        else:
            inline_parts.append(_inline(child))
    flush_inline()
    return "\n\n".join(parts)


def _block(node: Any) -> str:
    if isinstance(node, NavigableString):
        if isinstance(node, _SKIP_STRINGS):
            return ""
        text = _collapse_space(str(node))
        return text
    if not isinstance(node, Tag):
        return ""
    name = (node.name or "").lower()
    if name in _SKIP_TAGS:
        return ""
    if name in _HEADING_TAGS:
        title = _plain_text(node)
        if not title:
            return ""
        return "\n\n" + "#" * _HEADING_TAGS[name] + " " + title + "\n\n"
    if name == "p":
        content = _render_children(node)
        return "\n\n" + content + "\n\n" if content else ""
    if name in ("ul", "ol"):
        rendered = _render_list(node, ordered=name == "ol")
        return "\n\n" + rendered + "\n\n" if rendered else ""
    if name == "table":
        rendered = _render_table(node)
        return "\n\n" + rendered + "\n\n" if rendered else ""
    if name == "pre":
        text = node.get_text().strip("\n")
        if not text.strip():
            return ""
        return "\n\n```\n" + text + "\n```\n\n"
    if name == "blockquote":
        inner = _render_children(node)
        quoted = "\n".join(f"> {line}" if line else ">" for line in inner.splitlines())
        return "\n\n" + quoted + "\n\n" if quoted else ""
    if name == "hr":
        return "\n\n---\n\n"
    inner = _render_children(node)
    return "\n\n" + inner + "\n\n" if inner else ""


def _normalize_markdown(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [line.rstrip() for line in value.split("\n")]
    value = "\n".join(lines)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


# A data block is a ProseMirror atom whose payload lives in an attribute. That
# attribute is the block's source (JSON, sometimes holding a whole HTML
# document), not text anybody should read: a reader gets the block's caption, or
# a neutral placeholder — exactly the fallback the editor itself writes.
_BLOCK_PLACEHOLDERS = {
    "htmlBlock": "an embedded HTML visual",
    "mermaid": "a Mermaid diagram",
    "chart": "a chart",
}
# Children a plain fallback is made of (text, a heading, a list, a table).
_FALLBACK_TAGS = {"table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "a", "p", "div", "span"}


def block_reader_text(kind: str, data: dict) -> str:
    """The one line a reader is told about a data block, from its caption/title."""
    caption = str(data.get("caption") or data.get("title") or "").strip()
    if caption:
        return caption
    # A chart carries its title inside the spec; a reader should get it before
    # the neutral placeholder.
    spec = data.get("spec")
    if isinstance(spec, dict):
        title = str(spec.get("title") or "").strip()
        if title:
            return title
    return _BLOCK_PLACEHOLDERS.get(kind, "")


def _block_children_read(block: Tag, raw: str) -> bool:
    """True when a block's children already read as text, not as its source.

    A fallback the editor writes is plain text, a heading, a list or a table. A
    block whose children carry the source instead — a ``<pre>`` of it, a copy of
    the payload, a lived-in ``<div class=…>`` — has nothing readable in it, and
    handing that to a reader is the bug this fixes.
    """
    text = _collapse_space(block.get_text(" "))
    if not text:
        return False
    # A copy of the payload is the source, whatever wraps it.
    if raw:
        for candidate in (text, text.replace("&quot;", '"').replace("&#x27;", "'").replace("&#39;", "'")):
            if candidate in raw:
                return False
    return all((child.name or "").lower() in _FALLBACK_TAGS for child in block.find_all(True))


def _replace_data_blocks(soup: BeautifulSoup) -> None:
    """Swap a block with no readable fallback for the summary a reader should see.

    The payload stays in the attributes; only what a reader is told changes: the
    caption if the block has one, a neutral placeholder otherwise, and never the
    source. A block whose children already read is left alone, so a document's
    structure survives.
    """
    for block in soup.find_all("div", attrs={"data-block": True}):
        raw = block.get("data-block-data") or ""
        if _block_children_read(block, raw):
            continue
        try:
            payload = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            payload = {}
        label = block_reader_text(str(block.get("data-block-kind") or ""), payload if isinstance(payload, dict) else {})
        replacement = soup.new_tag("p")
        if label:
            replacement.string = label
        block.replace_with(replacement)


def markdown_of_html(html: Optional[str]) -> str:
    """Render stored HTML as clean Markdown (never raw markup).

    Headings, lists and tables survive as Markdown structure so the outline and
    section lookup work on real documents; scripts/styles are dropped. A visual
    block is summarised from its caption — its source is never reader text, so a
    description the Copilot wrote does not come back to it as escaped markup.
    """
    if not html:
        return ""
    soup = BeautifulSoup(strip_comment_marks(html), "html.parser")
    _replace_data_blocks(soup)
    rendered = _render_children(soup)
    return _normalize_markdown(rendered)


# ---------------------------------------------------------------------------
# Outline, sections, cursors
# ---------------------------------------------------------------------------


def _heading_name(raw: str) -> str:
    value = raw.strip()
    value = re.sub(r"[*_`~]+", "", value)
    return _collapse_space(value)


def _section_id(index: int) -> str:
    """The stable, unique id of a heading: ``h1``, ``h2``… in document order."""
    return f"h{index + 1}"


def _sections_of(text: str) -> list[dict]:
    """Internal section records with absolute character offsets.

    Every heading gets a unique ``id`` (``h1``, ``h2``…) and an ``empty`` flag
    that is true when the section has no content beyond its heading line.
    """
    lines = text.splitlines(keepends=True)
    headings: list[dict] = []
    offset = 0
    in_fence = False
    for line in lines:
        stripped = line.rstrip("\r\n")
        if _FENCE_RE.match(stripped):
            in_fence = not in_fence
            offset += len(line)
            continue
        if not in_fence:
            match = _HEADING_LINE_RE.match(stripped)
            if match:
                level = len(match.group(1))
                name = _heading_name(match.group(2))
                if name:
                    headings.append(
                        {
                            "name": name,
                            "level": level,
                            "start": offset,
                            "line_end": offset + len(line),
                        }
                    )
        offset += len(line)

    for index, heading in enumerate(headings):
        heading["id"] = _section_id(index)
        end = len(text)
        for following in headings[index + 1 :]:
            if following["level"] <= heading["level"]:
                end = following["start"]
                break
        heading["end"] = end
        heading["size"] = max(0, end - heading["start"])
        body = text[heading["line_end"] : end]
        heading["empty"] = not body.strip()
    return headings


def outline_of(text: str) -> list[dict]:
    """Every Markdown heading with its id, level, size and emptiness.

    The ``id`` (``h1``, ``h2``…) is what ``section`` accepts; a heading name is
    accepted only when it is unique.
    """
    return [
        {
            "id": section["id"],
            "name": section["name"],
            "heading": section["name"],
            "level": section["level"],
            "size": section["size"],
            "chars": section["size"],
            "empty": section["empty"],
        }
        for section in _sections_of(text or "")
    ]


def sections_of(text: str) -> list[dict]:
    """Every heading section with its id, name, level and body text.

    Unlike :func:`outline_of`, this keeps the section's ``body`` (the text
    between the heading line and the next heading of equal or higher level) so a
    caller can map content — paragraphs, bullets, tables — to the heading it
    belongs under, without re-parsing the document. The ``start``, ``line_end``
    and ``end`` offsets are kept too, so a caller can trim a parent's body to
    its own content (excluding nested headings).
    """
    sections = _sections_of(text or "")
    for section in sections:
        section["body"] = text[section["line_end"] : section["end"]]
    return sections


_SECTION_ID_RE = re.compile(r"^h[0-9]+$", re.IGNORECASE)


def _resolve_section(sections: list[dict], section: str) -> tuple[Optional[dict], Optional[list[dict]]]:
    """Resolve a ``section`` reference against a parsed heading list.

    Returns ``(match, ambiguous)`` where exactly one of the two is non-``None``:
    ``match`` is the uniquely resolved section, or ``ambiguous`` is the list of
    sections the reference could mean. A reference may be a heading id (``h2``)
    or a unique heading name; a name matching more than one heading is never
    silently taken as the first.
    """
    ref = (section or "").strip()
    if not ref:
        return None, None

    # A heading id is unique by construction: match it directly.
    if _SECTION_ID_RE.match(ref):
        wanted_id = ref.lower()
        for item in sections:
            if item["id"] == wanted_id:
                return item, None
        return None, None

    wanted = _normalize_section_name(ref)
    if not wanted:
        return None, None

    exact = [item for item in sections if _normalize_section_name(item["name"]) == wanted]
    if len(exact) == 1:
        return exact[0], None
    if len(exact) > 1:
        return None, exact

    # A unique partial match is friendlier to hand-typed section names.
    partial = [item for item in sections if wanted in _normalize_section_name(item["name"])]
    if len(partial) == 1:
        return partial[0], None
    if len(partial) > 1:
        return None, partial
    return None, None


def _normalize_section_name(name: str) -> str:
    value = (name or "").strip()
    value = re.sub(r"^#+\s*", "", value)
    value = _heading_name(value)
    return value.casefold()


def _encode_cursor(section_id: Optional[str], offset: int) -> str:
    data = json.dumps({"s": section_id, "o": offset}, separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> Optional[dict]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return None
        offset = data.get("o", 0)
        if not isinstance(offset, int) or offset < 0:
            return None
        section_id = data.get("s")
        if section_id is not None and not isinstance(section_id, str):
            return None
        return {"section_id": section_id, "offset": offset}
    except Exception:
        return None


def _match_section_by_id(sections: list[dict], section_id: Optional[str]) -> Optional[dict]:
    if not section_id:
        return None
    for item in sections:
        if item["id"] == section_id:
            return item
    return None


def _match_shapes(items: list[dict]) -> list[dict]:
    """Public section summaries for ambiguity/not-found messages."""
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "size": item["size"],
            "empty": item["empty"],
        }
        for item in items
    ]


# ---------------------------------------------------------------------------
# Paging and result serialization
# ---------------------------------------------------------------------------


def page_into(
    payload: dict,
    text: str,
    content_key: str,
    *,
    section: Optional[str] = None,
    cursor: Optional[str] = None,
    offset: Optional[int] = None,
    cap: Optional[int] = None,
) -> dict:
    """Add Markdown/text paging fields to ``payload`` for a long document.

    Returns the payload with ``outline``, ``total_size``, ``truncated``,
    ``cursor`` and the requested content slice under ``content_key``. The
    serialized result is kept within the effective result cap.

    ``section`` takes a heading id (``h2``) or a unique heading name. A name
    that matches several headings is reported as ambiguous with their ids and
    sizes, never silently resolved to the first one. A cursor encodes the
    heading id, so paging survives duplicate heading names.
    """
    text = text or ""
    limit = _as_positive_int(cap) or current_result_cap()
    sections = _sections_of(text)
    public_outline = outline_of(text)

    decoded = _decode_cursor(cursor) if cursor else None
    if cursor and decoded is None:
        return {
            "outline": public_outline,
            **payload,
            "total_size": len(text),
            "truncated": False,
            "cursor": None,
            "error": "Invalid cursor. Start again without a cursor.",
        }

    if decoded:
        section_id = decoded["section_id"]
        start = decoded["offset"]
        match = _match_section_by_id(sections, section_id)
        if section_id and match is None:
            # The cursor names a heading that no longer exists (the document
            # was edited). Ask for a fresh read rather than paging wrong text.
            return {
                "outline": public_outline,
                **payload,
                "total_size": len(text),
                "truncated": False,
                "cursor": None,
                "error": "This cursor's section is no longer in the document. Read it again.",
            }
    else:
        start = max(0, int(offset or 0))
        match = None
        if section:
            match, ambiguous = _resolve_section(sections, str(section))
            if ambiguous is not None:
                return {
                    "outline": public_outline,
                    **payload,
                    "total_size": len(text),
                    "truncated": False,
                    "cursor": None,
                    "error": (
                        f'Section name “{section}” is ambiguous. '
                        "Pick one of these ids and pass it as `section`:"
                    ),
                    "matches": _match_shapes(ambiguous),
                }
            if match is None:
                names = ", ".join(f"{item['name']} ({item['id']})" for item in sections) or "none"
                return {
                    "outline": public_outline,
                    **payload,
                    "total_size": len(text),
                    "truncated": False,
                    "cursor": None,
                    "error": (
                        f"Section “{section}” was not found. "
                        f"Available headings: {names}."
                    ),
                }
        section_id = match["id"] if match else None

    if match is not None:
        selected = text[match["start"] : match["end"]]
        selected_total = len(selected)
    else:
        selected = text
        selected_total = len(text)

    start = min(max(0, start), selected_total)
    remaining = selected_total - start

    def build(take: int) -> dict:
        truncated = start + take < selected_total
        next_cursor = (
            _encode_cursor(section_id, start + take) if truncated else None
        )
        candidate = {"outline": public_outline, **payload}
        candidate["total_size"] = len(text)
        candidate["total_chars"] = len(text)
        if match is not None:
            candidate["section"] = section_id
            candidate["section_name"] = match["name"]
            candidate["section_size"] = selected_total
        candidate["truncated"] = truncated
        candidate["cursor"] = next_cursor
        # Kept alongside cursor for callers that still page by offset.
        candidate["offset"] = start
        candidate["has_more"] = truncated
        candidate["next_offset"] = start + take if truncated else None
        candidate[content_key] = selected[start : start + take]
        return candidate

    full = build(remaining)
    if len(json.dumps(full, default=str)) <= limit:
        return full

    low, high = 0, remaining
    best = build(0)
    while low <= high:
        mid = (low + high) // 2
        candidate = build(mid)
        if len(json.dumps(candidate, default=str)) <= limit:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    if len(json.dumps(best, default=str)) > limit:
        best = _shrink_payload(best, limit)
    return best


def _shrink_payload(value: Any, limit: int) -> Any:
    """Keep a JSON-serializable payload within ``limit`` without breaking JSON.

    Lists are trimmed item-by-item (with ``truncated: true``) rather than
    replaced by an envelope, so a long list result keeps its items and just
    reports that more were dropped.
    """
    payload = copy.deepcopy(value)
    if isinstance(payload, list):
        return _shrink_list(payload, limit)
    if not isinstance(payload, dict):
        return {"truncated": True, "value": str(value)[: max(0, limit - 100)]}

    payload["truncated"] = True

    def encoded_len() -> int:
        return len(json.dumps(payload, default=str))

    # First trim the longest string leaves (usually a long description).
    for _ in range(200):
        if encoded_len() <= limit:
            return payload
        longest_path: Optional[tuple] = None
        longest_len = 0

        def walk(node: Any, path: tuple) -> None:
            nonlocal longest_path, longest_len
            if isinstance(node, str):
                if len(node) > longest_len:
                    longest_len = len(node)
                    longest_path = path
            elif isinstance(node, dict):
                for key, child in node.items():
                    if key in ("outline", "cursor", "truncated", "total_size"):
                        continue
                    walk(child, path + (key,))
            elif isinstance(node, list):
                for index, child in enumerate(node):
                    walk(child, path + (index,))
            return

        walk(payload, ())
        if longest_path is None or longest_len <= 20:
            break
        overshoot = encoded_len() - limit
        target = max(20, longest_len - overshoot - 64)
        if target >= longest_len:
            target = max(20, longest_len // 2)
        parent = payload
        for key in longest_path[:-1]:
            parent = parent[key]
        final = longest_path[-1]
        current = parent[final]
        parent[final] = current[:target] + "…"

    if encoded_len() <= limit:
        return payload

    # Then trim the largest list (drop trailing items) before the envelope, so a
    # long list result keeps its items and just reports the truncation. Loop
    # until it fits or every list is down to a single item.
    while encoded_len() > limit:
        largest_path: Optional[tuple] = None
        largest_len = 0

        def walk_lists(node: Any, path: tuple) -> None:
            nonlocal largest_path, largest_len
            if isinstance(node, dict):
                for key, child in node.items():
                    if key in ("outline", "cursor", "truncated", "total_size"):
                        continue
                    walk_lists(child, path + (key,))
            elif isinstance(node, list):
                if len(node) > largest_len:
                    largest_len = len(node)
                    largest_path = path
                for index, child in enumerate(node):
                    walk_lists(child, path + (index,))
            return

        walk_lists(payload, ())
        if largest_path is None or largest_len <= 1:
            break
        parent = payload
        for key in largest_path[:-1]:
            parent = parent[key]
        final = largest_path[-1]
        parent[final] = parent[final][:-1]

    if encoded_len() <= limit:
        return payload

    # Last resort: a small valid envelope preserving the useful metadata.
    minimal: dict[str, Any] = {
        "truncated": True,
        "cursor": payload.get("cursor"),
        "outline": payload.get("outline", []),
        "error": "This result was larger than the configured tool result cap.",
    }
    for key in ("identifier", "id", "name", "path", "total_size", "section"):
        if key in payload and payload[key] is not None:
            minimal[key] = payload[key]
    while len(json.dumps(minimal, default=str)) > limit:
        outline = minimal.get("outline") or []
        if outline:
            minimal["outline"] = outline[:-1]
            continue
        error = str(minimal.get("error") or "")
        if len(error) > 20:
            minimal["error"] = error[: len(error) // 2] + "…"
            continue
        # Avoid leaving a payload larger than a tiny configured cap.
        return {"truncated": True}
    return minimal


def _shrink_list(items: list, limit: int) -> dict:
    """Trim a top-level list to fit ``limit``, keeping items and marking truncation."""
    if not items:
        return {"truncated": True, "items": []}
    kept = list(items)
    while len(kept) > 1 and len(json.dumps(kept, default=str)) > limit:
        kept = kept[:-1]
    if len(json.dumps(kept, default=str)) > limit:
        # Even a single item is too large: shrink that item in place.
        return _shrink_payload(kept[0], limit)
    return {"truncated": True, "items": kept}


def serialize_tool_result(result: Any, cap: Optional[int] = None) -> str:
    """Serialize a tool result as valid JSON no larger than the cap."""
    limit = _as_positive_int(cap) or current_result_cap()
    raw = json.dumps(result, default=str)
    if len(raw) <= limit:
        return raw
    return json.dumps(_shrink_payload(result, limit), default=str)

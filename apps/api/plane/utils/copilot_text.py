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

# Historical cap, now only the fallback when no model is known.
DEFAULT_RESULT_CHARS = 12_000
MIN_RESULT_CHARS = 1

# How much of a model's context window one tool result page may use, as a
# fraction of the window in tokens (converted to characters at 4 chars/token).
# A small model gets a small page and a large model a large one; an explicit
# per-provider ``max_result_chars`` always overrides this.
RESULT_CAP_WINDOW_FRACTION = 1.0 / 8.0
CHARS_PER_TOKEN = 4

# How much of a page's result cap the ``outline`` may use. The rest goes to the
# text, so a document with many headings still gets a useful share of text per
# page; the rest of the outline is reachable through ``outline_cursor``.
OUTLINE_BUDGET_SHARE = 0.25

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


def _result_cap_for_provider(provider: Any) -> Optional[int]:
    """A result cap derived from the model's context window, or ``None``.

    A model's page size follows its context size: an eighth of the window in
    tokens (``RESULT_CAP_WINDOW_FRACTION``), converted to characters. A provider
    with no known window (or no provider at all) yields ``None`` so the flat
    fallback applies.
    """
    if provider is None:
        return None
    try:
        from plane.utils.copilot_context import context_window_for

        window = context_window_for(provider)
    except Exception:  # noqa: BLE001 - a missing model window must not break a read
        return None
    if not isinstance(window, int) or window <= 0:
        return None
    return max(int(window * RESULT_CAP_WINDOW_FRACTION) * CHARS_PER_TOKEN, MIN_RESULT_CHARS)


def current_result_cap(provider: Any = None) -> int:
    """Effective result cap for the active call.

    An explicit per-provider ``max_result_chars`` wins; then the request's
    contextvar; then deployment settings; then a cap derived from the model's
    context window; and only when none of those is known the flat fallback.
    """
    provider_cap = provider_result_cap(provider)
    if provider_cap is not None:
        return provider_cap
    contextual = _cap_var.get()
    if contextual is not None:
        return contextual
    configured = configured_result_cap()
    if configured is not None:
        return configured
    derived = _result_cap_for_provider(provider)
    if derived is not None:
        return derived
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


#: Separates the blocks of one table cell in Markdown. Markdown cannot nest a
#: table inside a cell (and no table cell may hold a line break), so an inner
#: table's rows, a second paragraph or a list item each go on their own line
#: inside the cell, joined by this marker. It is never a ``|`` and never a
#: newline, so ``|``-joining, cell escaping and the section/paging split (which
#: only ever looks at ``\n`` and leading ``#``) are unaffected by it.
_CELL_BREAK = "<br>"


def _own_rows(table: Tag) -> list[Tag]:
    """The ``<tr>`` of this table only: never a row of a table inside a cell.

    Rows sit directly under ``table`` or inside its ``thead``/``tbody``/
    ``tfoot``; a nested table's rows belong to it, not here. Only the table's own
    children are read, so a row written inside a cell can never be mistaken for
    the outer table's — which is what ``find_all("tr")`` used to do.
    """
    rows: list[Tag] = []
    for child in table.children:
        if not isinstance(child, Tag):
            continue
        name = (child.name or "").lower()
        if name == "tr":
            rows.append(child)
        elif name in ("thead", "tbody", "tfoot"):
            rows.extend(row for row in child.find_all("tr", recursive=False))
    return rows


def _nearest_table(node: Tag) -> Optional[Tag]:
    """The table a node is written in, searching outwards by tag name.

    ``node.find_parent()`` cannot be used for this: for some rows of a table
    nested in a cell it returns an element outside the nested table, so a nested
    table could look like a top-level one. A tag-name walk is exact.
    """
    return node.find_parent("table")


def _contains_table(node: Tag) -> bool:
    return any((tag.name or "").lower() == "table" for tag in node.find_all("table"))


def _inner_table_lines(table: Tag) -> list[str]:
    """A nested table as ``Label: value; …`` lines, one per body row.

    The first row is the header; every later row is read against it. A row's
    cells are written ``<label>: <value>``, so no two values run together (the
    cell's ``|`` are escaped once for the whole row by the caller). A table with
    only a header has no rows.
    """
    grids = []
    for row in _own_rows(table):
        cells = row.find_all(["th", "td"], recursive=False)
        if cells:
            grids.append([_cell_text(cell) for cell in cells])
    if len(grids) < 2:
        return []
    header = grids[0]
    lines: list[str] = []
    for cells in grids[1:]:
        pieces = []
        for index, value in enumerate(cells):
            label = header[index] if index < len(header) else ""
            if label:
                pieces.append(f"{label}: {value}" if value else f"{label}:")
            elif value:
                pieces.append(value)
        lines.append("; ".join(pieces) if pieces else "")
    return lines


def _cell_text(cell: Tag) -> str:
    """One table cell as a single line of Markdown, with its blocks separated.

    An inner table becomes one line per row (Markdown cannot nest tables); a
    paragraph, heading or list item inside the cell keeps its words apart from
    its neighbour's with ``_CELL_BREAK``. A cell that holds no block starts and
    ends exactly as it always has: only text between two blocks is separated,
    so `` <ul>…`` still renders inline as it did.

    ``cell`` itself may be a ``<li>`` (a list inside a cell), whose items are
    rendered as its own blocks.
    """
    lines: list[str] = []
    seen_block = False

    def walk(node: Tag) -> None:
        nonlocal seen_block
        pieces: list[str] = []
        inline: list[str] = []

        def flush() -> None:
            value = _collapse_space("".join(inline))
            if value:
                pieces.append(value)
            inline.clear()

        for child in node.children:
            if not isinstance(child, Tag):
                inline.append(_inline(child))
                continue
            name = (child.name or "").lower()
            if name in _SKIP_TAGS:
                continue
            if name == "table":
                flush()
                seen_block = True
                for line in _inner_table_lines(child):
                    pieces.append(line)
                continue
            if name in ("ul", "ol"):
                flush()
                seen_block = True
                for item in child.find_all("li", recursive=False):
                    item_text = _cell_text(item)
                    if item_text:
                        pieces.append(f"{'-' if name == 'ul' else '1.'} {item_text}")
                continue
            if name in _BLOCK_TAGS:
                flush()
                seen_block = True
                walk(child)
                continue
            inline.append(_inline(child))
        flush()
        for piece in pieces:
            if piece and piece not in lines:
                lines.append(piece)

    walk(cell)
    if not seen_block:
        return _collapse_space(_inline_children(cell))
    return _CELL_BREAK.join(lines)


def _render_table(node: Tag) -> str:
    rows: list[list[str]] = []
    for row in _own_rows(node):
        cells = row.find_all(["th", "td"], recursive=False)
        if not cells:
            cells = row.find_all(["th", "td"])
        if not cells:
            continue
        rendered = []
        for cell in cells:
            # ``|`` is escaped exactly once, here, for the whole cell — an inner
            # table's cells included, which arrive unescaped.
            rendered.append(_cell_text(cell).replace("|", "\\|"))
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


def _is_blank_cell(cell: Tag) -> bool:
    """Whether a table cell has no value the renderer would count as filled.

    A table inside the cell is a value when it has at least one body row (a
    header-only table holds nothing, as the renderer's ``_value_present`` says).
    """
    # Only a table this cell directly holds (``find`` would search outwards).
    nested = next(iter(cell.find_all("table", recursive=False)), None)
    if nested is not None:
        return not _own_rows(nested)[1:]
    text = _collapse_space(_plain_text(cell))
    if not text:
        return True
    # "OPEN — " with no question is the one OPEN the template renderer calls blank
    # (``{"open": ""}``); any other text, an OPEN question included, is an answer.
    plain = _collapse_space(text.replace("*", ""))
    return bool(re.fullmatch(r"OPEN\s*[\u2014\u2013-]*", plain))


def _bolded_th(cell: Tag) -> bool:
    """A card field's label cell: ``<th>`` holding bold text, as our renderer writes it."""
    if (cell.name or "").lower() != "th":
        return False
    bold = cell.find(["strong", "b"])
    return bold is not None and bool(_collapse_space(_plain_text(bold)))


def _count_blanks(table: Tag) -> int:
    """Blank values of one (not nested) table, one per empty value slot.

    A card field row (``data-field-key``) is one value, so it is one blank when
    any of its cells holds nothing — never more, however many cells that is.
    Every other body row counts each empty cell; a header row (the first row, or
    any row inside ``thead``) never counts, since a label is not a value. A
    ``<th>`` counts as blank only when it is styled as a value slot (bold text),
    so an ordinary table's labels are never mistaken for missing values.
    """
    total = 0
    for index, row in enumerate(_own_rows(table)):
        blanks = sum(1 for cell in row.find_all(["th", "td"], recursive=False) if _is_blank_cell(cell))
        if row.get("data-field-key") is not None:
            # One field is one value: blank only when every cell is blank.
            total += 1 if blanks else 0
            continue
        if index == 0:
            continue
        parent = row.parent
        if parent is not None and parent.name is not None and parent.name.lower() == "thead":
            continue
        for cell in row.find_all(["th", "td"], recursive=False):
            if _is_blank_cell(cell) or _bolded_th(cell):
                total += 1
    return total


def html_blanks_of(html: Optional[str]) -> dict[str, int]:
    """Blank values of a stored HTML document, keyed by the card (or heading).

    A card (``data-card-id``) is the one place where every value slot is known
    from the markers our renderer writes (``data-field-key`` on its rows,
    ``data-row-id`` on a table's rows), so its key is its id (``R1``) and its
    count is every blank in its span — a ``<th>`` label with no value, an inner
    table's empty cell. Nothing is guessed from the text, and OPEN counts as
    filled, the rule the template renderer itself applies
    (``template_blocks._value_present``).

    An ordinary table outside every card is counted the same careful way and
    keyed by the heading before it (its text, as ``outline_of`` names it); a
    table before any heading is keyed by ``""``. A table inside a cell is
    covered by the row that holds it, so it is never counted twice. A card with
    no blanks is present with a count of 0, so a caller can drop it.

    This reads the raw HTML deliberately: the markers are attributes, which
    every stored document still has, and the Markdown a reader gets has lost
    them. Pass the HTML to :func:`outline_of` and its ``blank_values`` is exact,
    where Markdown alone can only be best-effort (see
    :func:`_markdown_blanks_of`).
    """
    if not html:
        return {}
    soup = BeautifulSoup(strip_comment_marks(html), "html.parser")
    _replace_data_blocks(soup)
    order = soup.find_all(True)
    position = {id(node): index for index, node in enumerate(order)}
    cards = [node for node in order if node.get("data-card-id") is not None]
    counts: dict[str, int] = {}
    card_spans: list[tuple[int, int]] = []
    for index, card in enumerate(cards):
        start = position[id(card)]
        end = position[id(cards[index + 1])] if index + 1 < len(cards) else len(order)
        card_spans.append((start, end))
        total = 0
        for node in order[start:end]:
            if (node.name or "").lower() != "table" or _nearest_table(node) is not None:
                continue
            total += _count_blanks(node)
        counts[str(card.get("data-card-id"))] = total
    headings = [node for node in order if (node.name or "").lower() in _HEADING_TAGS and _plain_text(node)]
    for index, node in enumerate(order):
        if (node.name or "").lower() != "table" or _nearest_table(node) is not None:
            continue
        if any(start <= index < end for start, end in card_spans):
            continue
        count = _count_blanks(node)
        if not count:
            continue
        key = ""
        for heading in headings:
            if position[id(heading)] < index:
                key = _heading_name(_plain_text(heading))
        counts[key] = counts.get(key, 0) + count
    return counts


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


_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
# A separator cell holds at least one dash; `re.match` would accept an empty cell.
_SEPARATOR_CELL_RE = re.compile(r"^:?-+:?$")


def _table_cells(line: str) -> list[str]:
    """The cells of one Markdown table line, honouring escaped ``|``."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for char in body:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            current.append(char)
            escaped = True
        elif char == "|":
            cells.append("".join(current))
            current = []
        else:
            current.append(char)
    cells.append("".join(current))
    return [cell.strip() for cell in cells]


def _markdown_cell_blank(cell: str) -> bool:
    value = cell.strip()
    if not value or value in ("-", "_"):
        return True
    if value.upper().startswith("**OPEN**"):
        rest = re.sub(r"<[^>]*>", "", value[len("**OPEN**") :])
        rest = re.sub(r"^[\s\u2014\u2013-]+", "", rest).strip()
        return not rest
    return False


def _is_label(cell: str) -> bool:
    return cell.startswith("**") and cell.endswith("**") and len(cell) > 4


def _markdown_blanks_of(body: str) -> int:
    """Blank value cells in the Markdown of one section (best effort).

    The Markdown has already lost the card markers, so only what the text shows
    can be counted. A table line is split on its own ``|``; the table's first
    line is its header and a ``---`` line is a separator, so only body rows are
    counted (a table inside a cell is one cell of the row that holds it, never a
    table of its own). In a body row an empty cell is a blank; a row that is
    nothing but bold labels is a label-only card field and counts as one blank;
    an OPEN marker with no question after it is blank. Nothing inside a fence is
    a table.

    What this cannot do: a label-only card row and an ordinary table that puts
    its labels in bold look the same here, and an ordinary table with a
    deliberately empty data cell counts as a blank. :func:`html_blanks_of` is
    the accurate path; this is the best a reader with only Markdown gets.
    """
    count = 0
    in_fence = False
    first_line_of_table = True
    for line in body.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            first_line_of_table = True
            continue
        if in_fence or not _TABLE_ROW_RE.fullmatch(line):
            first_line_of_table = True
            continue
        cells = _table_cells(line)
        if any(_SEPARATOR_CELL_RE.fullmatch(cell.replace(" ", "")) for cell in cells if cell):
            first_line_of_table = False
            continue
        if first_line_of_table:
            first_line_of_table = False
            continue
        blank = sum(1 for cell in cells if _markdown_cell_blank(cell))
        if not blank:
            continue
        if all(_is_label(cell) or _markdown_cell_blank(cell) for cell in cells):
            count += 1
        else:
            count += blank
    return count


def _markdown_blanks_by_section(text: str, sections: list[dict]) -> dict[str, int]:
    """Section id -> blanks in that heading's own body, from the Markdown alone.

    A heading's body stops at the next heading of *any* level (see
    :func:`_sections_of` for the other shape), so a card under its own ``###``
    heading is counted once, on the card, and never again on the ``##`` above it.
    The HTML path rolls children into their parents; this one cannot, because
    the same table would be counted twice.
    """
    counts: dict[str, int] = {}
    ordered = sorted(sections, key=lambda item: item["start"])
    for index, section in enumerate(ordered):
        body_end = len(text)
        for following in ordered[index + 1 :]:
            if following["start"] > section["start"]:
                body_end = following["start"]
                break
        # ``line_end`` runs to the heading line's newline; a body line must keep
        # its leading ``|``, so count from just after that newline.
        body_start = max(section["start"], section["line_end"] - 1)
        count = _markdown_blanks_of(text[body_start:body_end])
        if count:
            counts[section["id"]] = count
    return counts


def _blanks_for(
    blanks: Optional[dict[str, int]],
    text: str,
    sections: list[dict],
) -> tuple[dict[str, int], dict[str, int]]:
    """Blank values per section: ``(own, total)``, by section id.

    * ``own`` is what a section's *own* body holds — its heading line up to the
      next heading of any level, so a ``### R1. …`` card is own to itself and
      never counted again on its ``##`` parent.
    * ``total`` is a section's own blanks plus its sub-sections' (up to the next
      heading of equal or higher level), so a ``## Requests`` heading with three
      blank cards reports all of them. No blank is counted twice.

    ``blanks`` is :func:`html_blanks_of`'s output, keyed by card id for a card
    and by heading text for an ordinary table under that heading (``""`` for a
    table before any heading). Its keys are matched to sections here by
    position; the HTML says what is blank and the Markdown says where it is
    printed, and the HTML count wins when the two disagree. ``blanks`` of
    ``None`` counts the Markdown alone (:func:`_markdown_blanks_of`).
    """
    ordered = sorted(sections, key=lambda item: item["start"])
    own = _markdown_blanks_by_section(text, sections) if blanks is None else _html_own(text, ordered, blanks)
    return own, _roll_up(own, sections)


def _html_own(text: str, ordered: list[dict], blanks: dict[str, int]) -> dict[str, int]:
    """``own`` per section, from the HTML's counts and the Markdown's positions."""
    entries = {str(key): int(value or 0) for key, value in blanks.items() if int(value or 0) > 0}
    if not entries:
        return _markdown_blanks_by_section(text, ordered)

    # (offset, heading text) for every heading, in document order.
    headings: list[tuple[int, str]] = []
    in_fence = False
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if _FENCE_RE.match(stripped):
            in_fence = not in_fence
        elif not in_fence:
            match = _HEADING_LINE_RE.match(stripped)
            if match and _heading_name(match.group(2)):
                headings.append((offset, _heading_name(match.group(2))))
        offset += len(line)

    def heading_of(name: str) -> Optional[tuple[int, str]]:
        found: Optional[tuple[int, str]] = None
        for start, heading in headings:
            if heading == name or heading.startswith(f"{name}.") or heading.startswith(f"{name} "):
                found = (start, heading)
        return found

    own: dict[str, int] = {}
    for key, count in entries.items():
        heading = heading_of(key)
        if heading is not None:
            target = _section_at(ordered, heading[0])
        else:
            # An ordinary table under a heading, keyed by that heading's text.
            exact = [start for start, name in headings if name == key]
            if exact:
                target = _section_at(ordered, exact[0])
            elif key == "":
                target = ordered[0] if ordered else None
            else:
                target = None
        if target is not None:
            own[target["id"]] = own.get(target["id"], 0) + count
    return own


def _section_at(ordered: list[dict], start: Optional[int]) -> Optional[dict]:
    """The section whose start is the nearest at or before ``start``."""
    if start is None:
        return ordered[0] if ordered else None
    found = None
    for item in ordered:
        if item["start"] <= start:
            found = item
    return found


def _roll_up(own: dict[str, int], sections: list[dict]) -> dict[str, int]:
    """``own`` plus every sub-section's, for each heading (no blank twice)."""
    ordered = sorted(sections, key=lambda item: item["start"])
    counts = {item["id"]: own.get(item["id"], 0) for item in ordered}
    for index in range(len(ordered) - 1, -1, -1):
        item = ordered[index]
        for child in ordered[index + 1 :]:
            if child["start"] >= item["end"]:
                break
            counts[item["id"]] += counts[child["id"]]
    return counts


def outline_of(
    text: str,
    *,
    html: Optional[str] = None,
    blanks: Optional[dict[str, int]] = None,
) -> list[dict]:
    """Every Markdown heading with its id, level, size, emptiness and blanks.

    The ``id`` (``h1``, ``h2``…) is what ``section`` accepts; a heading name is
    accepted only when it is unique. ``empty`` is true only when the section has
    no text at all — it is not changed by ``blank_values``, which is what fill
    and paging rely on.

    ``blank_values`` is the count of values a section shows a slot for but has
    not filled (an empty card field, an empty table body cell). A section can be
    non-``empty`` and still have blank values: a typed-template card draws its
    labels, so a card with five labels and no values is filled with text and has
    five blanks. It is left out when the count is zero.

    The count is exact when it is given: ``blanks`` from :func:`html_blanks_of`
    (card id -> blanks, computed on the HTML that still has
    ``data-card-id``/``data-field-key``). With neither ``html`` nor ``blanks``
    the Markdown is counted instead — see :func:`_markdown_blanks_of` for what
    that can and cannot see.
    """
    sections = _sections_of(text or "")
    if blanks is None and html is not None:
        blanks = html_blanks_of(html)
    _, blank_counts = _blanks_for(blanks, text or "", sections)
    outline = []
    for section in sections:
        entry = {
            "id": section["id"],
            "name": section["name"],
            "heading": section["name"],
            "level": section["level"],
            "size": section["size"],
            "chars": section["size"],
            "empty": section["empty"],
        }
        count = blank_counts.get(section["id"], 0)
        if count > 0:
            entry["blank_values"] = count
        outline.append(entry)
    return outline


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


def _encode_outline_cursor(offset: int) -> str:
    """A cursor that reads the next slice of the outline (not the text)."""
    data = json.dumps({"ol": offset}, separators=(",", ":"))
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> Optional[dict]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return None
        outline_offset = data.get("ol")
        if outline_offset is not None:
            if not isinstance(outline_offset, int) or outline_offset < 0:
                return None
            return {"section_id": None, "offset": 0, "outline": True, "outline_offset": outline_offset}
        offset = data.get("o", 0)
        if not isinstance(offset, int) or offset < 0:
            return None
        section_id = data.get("s")
        if section_id is not None and not isinstance(section_id, str):
            return None
        return {"section_id": section_id, "offset": offset, "outline": False}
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


def _fit_outline(outline: list[dict], offset: int, budget: int) -> tuple[list[dict], int]:
    """The outline entries from ``offset`` that fit ``budget`` JSON characters.

    Returns ``(entries, next_offset)``. Always takes at least one entry when
    there is one at ``offset``, so paging the outline always makes progress.
    """
    taken: list[dict] = []
    used = 2  # "[]"
    index = offset
    while index < len(outline):
        encoded = len(json.dumps(outline[index], default=str))
        addition = encoded + (2 if taken else 0)
        if taken and used + addition > budget:
            break
        taken.append(outline[index])
        used += addition
        index += 1
    return taken, index


def _outline_page_slice(
    public_outline: list[dict], limit: int
) -> tuple[list[dict], bool, Optional[str]]:
    """The outline a page shows: the whole outline when it fits the outline share
    of the cap, otherwise its first slice plus a cursor for the rest.

    Returns ``(entries, truncated, outline_cursor)``. The outline never uses
    more than ``OUTLINE_BUDGET_SHARE`` of the cap so the page keeps a useful
    share of text, and every heading stays reachable by following
    ``outline_cursor``.
    """
    total = len(public_outline)
    if total == 0:
        return [], False, None
    budget = max(int(limit * OUTLINE_BUDGET_SHARE), 1)
    if len(json.dumps(public_outline, default=str)) <= budget:
        return public_outline, False, None
    taken, next_offset = _fit_outline(public_outline, 0, budget)
    if next_offset >= total:
        return taken, False, None
    return taken, True, _encode_outline_cursor(next_offset)


def _outline_page(
    public_outline: list[dict], payload: dict, text: str, offset: int, limit: int, content_key: str
) -> dict:
    """The next slice of the outline, for a cursor that came from ``outline_cursor``.

    Returns the outline slice (with ``outline_total`` and the next
    ``outline_cursor`` when more remain) and no text; the text is paged by the
    normal cursor.
    """
    total = len(public_outline)
    offset = min(max(0, offset), total)
    budget = max(int(limit * OUTLINE_BUDGET_SHARE), 1)
    taken, next_offset = _fit_outline(public_outline, offset, budget) if offset < total else ([], total)
    more = next_offset < total
    return {
        **payload,
        "outline": taken,
        "outline_total": total,
        "outline_offset": offset,
        "outline_truncated": more,
        "outline_cursor": _encode_outline_cursor(next_offset) if more else None,
        "total_size": len(text),
        "truncated": False,
        "cursor": None,
        content_key: "",
    }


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
    html: Optional[str] = None,
) -> dict:
    """Add Markdown/text paging fields to ``payload`` for a long document.

    Returns the payload with ``outline``, ``total_size``, ``truncated``,
    ``cursor`` and the requested content slice under ``content_key``. The
    serialized result is kept within the effective result cap.

    ``section`` takes a heading id (``h2``) or a unique heading name. A name
    that matches several headings is reported as ambiguous with their ids and
    sizes, never silently resolved to the first one. A cursor encodes the
    heading id, so paging survives duplicate heading names.

    Pass the stored ``html`` the ``text`` came from whenever there is one: the
    outline's ``blank_values`` is then counted from the card markers the
    Markdown no longer has (see :func:`html_blanks_of`). Without it the Markdown
    is counted instead. When a page holds only part of a section, only the
    blanks inside that part are reported for it, so a page never claims a
    section it did not fully return is complete.
    """
    text = text or ""
    limit = _as_positive_int(cap) or current_result_cap()
    sections = _sections_of(text)
    blanks = html_blanks_of(html) if html is not None else None
    public_outline = outline_of(text, blanks=blanks)

    def outline_fields() -> dict:
        """Outline fields for a result that is not a text page (an error or an
        outline slice): a slice that fits the outline share, plus the total."""
        entries, truncated, outline_cursor = _outline_page_slice(public_outline, limit)
        fields: dict = {"outline": entries, "outline_total": len(public_outline)}
        if truncated:
            fields["outline_truncated"] = True
            fields["outline_cursor"] = outline_cursor
        return fields

    decoded = _decode_cursor(cursor) if cursor else None
    if cursor and decoded is None:
        return {
            **outline_fields(),
            **payload,
            "total_size": len(text),
            "truncated": False,
            "cursor": None,
            "error": "Invalid cursor. Start again without a cursor.",
        }

    if decoded and decoded.get("outline"):
        # The cursor came from ``outline_cursor``: return the next outline slice.
        return _outline_page(
            public_outline, payload, text, decoded["outline_offset"], limit, content_key
        )

    if decoded:
        section_id = decoded["section_id"]
        start = decoded["offset"]
        match = _match_section_by_id(sections, section_id)
        if section_id and match is None:
            # The cursor names a heading that no longer exists (the document
            # was edited). Ask for a fresh read rather than paging wrong text.
            return {
                **outline_fields(),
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
                    **outline_fields(),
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
                    **outline_fields(),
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
        entries, outline_truncated, outline_cursor = _outline_page_slice(public_outline, limit)
        candidate = {"outline": entries, **payload}
        candidate["outline_total"] = len(public_outline)
        if outline_truncated:
            candidate["outline_truncated"] = True
            candidate["outline_cursor"] = outline_cursor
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
        if truncated and blanks is not None:
            adjusted = _outline_for_slice(
                public_outline, text, sections, blanks, section_id, start, start + take
            )
            candidate["outline"] = adjusted[: len(entries)]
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
    # Never return an empty page while text remains: a zero-length take would
    # repeat the same cursor forever. Take one character so the page advances,
    # then let ``_shrink_payload`` keep the payload under the cap.
    if not best.get(content_key) and remaining > 0:
        best = build(1)
    if len(json.dumps(best, default=str)) > limit:
        best = _shrink_payload(best, limit)
    return best


def _outline_for_slice(
    public_outline: list[dict],
    text: str,
    sections: list[dict],
    blanks: dict[str, int],
    section_id: Optional[str],
    start: int,
    end: int,
) -> list[dict]:
    """The outline for a page that holds only ``text[start:end]`` of the document.

    Only blanks whose text the page returned are reported. The page is a slice
    of one section (or of the whole document), so every other section was paged
    out completely and keeps its whole count; a blank is never credited to a
    page that did not hold it.
    """
    ordered = sorted(sections, key=lambda item: item["start"])
    own, total = _blanks_for(blanks, text, sections)
    window = (max(0, start), max(0, end))
    for item in ordered:
        if item["id"] == section_id:
            window = (max(start, item["start"]), max(start, min(end, item["end"])))
    # What the slice's own table rows show. The HTML can know blanks the
    # Markdown cannot print (a card's empty list field, say); those are shared
    # in proportion to the part of the section the page returned.
    shown_here = _markdown_blanks_of(text[window[0] : window[1]])
    outline = []
    for entry in public_outline:
        item = dict(entry)
        item.pop("blank_values", None)
        count = total.get(item["id"], 0)
        if item["id"] == section_id:
            hidden = max(0, count - own.get(item["id"], 0))
            size = max(1, item["size"])
            share = -(-hidden * (window[1] - window[0]) // size)
            count = min(count, shown_here + share)
        if count > 0:
            item["blank_values"] = count
        outline.append(item)
    return outline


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

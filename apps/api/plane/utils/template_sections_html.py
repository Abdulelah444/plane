# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Template ``templateSection`` nodes as HTML: build, locate and fill them.

The web app writes a template into a description as one ``<section>`` per
section, carrying only ids and a status (``templateSectionsToHtml`` in
``apps/web/components/copilot/template-section-html.ts``)::

    <section data-template-section="true" data-template-id="…"
             data-section-id="needs" data-status="empty">
      <h2>Needs</h2><p></p>
    </section>

The editor turns those nodes into collapsible blocks, and "fill from document"
later replaces a section's body in place. The Copilot writes the same shape, so
this module is the single server-side renderer for it — and the only place that
knows how to find one section inside a whole description and replace just its
body, leaving everything around it exactly as it was.

Two jobs:

* :func:`skeleton_html` — a template rendered as empty sections (the "create
  from template" skeleton). Byte-for-byte the shape the web app emits.
* :func:`splice_sections` — a filled or re-filled section written back into an
  existing description, in place. Every ``templateSection`` of that template is
  replaced where it already stands; sections missing from the document are
  appended in template order, so a fill never reorders what a person wrote.
"""

from __future__ import annotations

import html as _html
import re
from typing import Iterable, Optional

#: A section's own attributes the editor understands.
ATTR_TEMPLATE_ID = "data-template-id"
ATTR_SECTION_ID = "data-section-id"
ATTR_STATUS = "data-status"

STATUS_EMPTY = "empty"
STATUS_FILLED = "filled"

_SECTION_OPEN = re.compile(r"<section\b[^>]*>", re.IGNORECASE)
_TAG_NAME = re.compile(r"<\s*(/?)\s*([a-zA-Z][a-zA-Z0-9:-]*)")
# Tags that never close.
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


def escape_html(text) -> str:
    """Escape text for HTML content (the web app's ``escapeHtml``)."""
    return _html.escape(str(text or ""), quote=False)


def escape_attr(text) -> str:
    """Escape text for a double-quoted attribute (the web app's ``escapeAttr``)."""
    return _html.escape(str(text or ""), quote=True)


def section_id(template_id, section_key: str) -> str:
    """A template id and a section key, as one stable ``data-section-id``.

    Keys are only unique within their template, so a document that ended up with
    two templates' sections must be able to tell them apart. The UI's own
    sections are keyed by the bare key, so both spellings are recognised.
    """
    return f"{template_id}:{section_key}"


def section_html(
    template_id,
    section_key: str,
    heading: str,
    body_html: str = "",
    *,
    status: str = STATUS_EMPTY,
) -> str:
    """One ``templateSection`` node: the heading and a (possibly empty) body.

    ``body_html`` is written verbatim; the caller passes HTML that already came
    from our renderer (or nothing at all).
    """
    return (
        f'<section data-template-section="true" data-template-id="{escape_attr(template_id)}" '
        f'data-section-id="{escape_attr(section_id(template_id, section_key))}" '
        f'data-status="{escape_attr(status)}">'
        f"<h2>{escape_html(heading)}</h2>{body_html or '<p></p>'}</section>"
    )


def skeleton_html(template) -> str:
    """A whole template as empty ``templateSection`` nodes, in template order.

    This is the server twin of ``templateSectionsToHtml``: the same attributes in
    the same order, the same heading (trimmed) and an empty paragraph body.
    """
    parts = []
    for section in template.sections.all().order_by("order", "created_at"):
        heading = (section.heading or "").strip()
        parts.append(section_html(template.id, section.key, heading))
    return "".join(parts)


# ---------------------------------------------------------------------------
# Locating a section inside a document
# ---------------------------------------------------------------------------


def _attr(open_tag: str, name: str) -> Optional[str]:
    """One attribute's unescaped value from an opening tag, or ``None``."""
    match = re.search(rf'\b{re.escape(name)}\s*=\s*"([^"]*)"', open_tag, re.IGNORECASE)
    if match is None:
        match = re.search(rf"\b{re.escape(name)}\s*=\s*'([^']*)'", open_tag, re.IGNORECASE)
    if match is None:
        return None
    return _html.unescape(match.group(1))


def _matching_close(html: str, start: int) -> Optional[int]:
    """The index of the ``</section>`` matching the ``<section`` at ``start``.

    Counts nesting of the same tag, skipping void elements, so a section that
    contains another section is replaced as a whole. Returns ``None`` when the
    tag is never closed (a half-written description).
    """
    depth = 0
    for match in _TAG_NAME.finditer(html, start):
        closing, name = match.group(1) == "/", match.group(2).lower()
        if name in _VOID:
            continue
        if name == "section":
            if closing:
                depth -= 1
                if depth == 0:
                    end = html.find(">", match.end() - 1)
                    return None if end == -1 else end + 1
            else:
                depth += 1
    return None


def find_section_spans(html: str, template_id, section_keys: Iterable[str]) -> dict[str, tuple[int, int]]:
    """``{section_key: (start, end)}`` for every node of this template in ``html``.

    Matches both the Copilot's ``<template-id>:<key>`` ids and the UI's bare-key
    ids, and only inside nodes that carry ``data-template-section``. When a key
    appears more than once, the first occurrence wins.
    """
    spans: dict[str, tuple[int, int]] = {}
    if not html:
        return spans
    keys = {str(key) for key in section_keys if key}
    wanted = {section_id(template_id, key): key for key in keys}
    for key in keys:
        wanted.setdefault(key, key)

    for match in _SECTION_OPEN.finditer(html):
        open_tag = match.group(0)
        if _attr(open_tag, "data-template-section") is None:
            continue
        raw_id = _attr(open_tag, ATTR_SECTION_ID)
        if raw_id is None:
            continue
        key = wanted.get(raw_id)
        if key is None or key in spans:
            continue
        end = _matching_close(html, match.start())
        if end is None:
            continue
        spans[key] = (match.start(), end)
    return spans


def section_bodies(html: str, template_id, section_keys: Iterable[str]) -> dict[str, str]:
    """``{section_key: body_html}`` — each section's HTML with its ``<h2>`` removed.

    The body is everything after the node's first heading; for an untouched
    skeleton that is ``<p></p>``.
    """
    bodies: dict[str, str] = {}
    for key, (start, end) in find_section_spans(html, template_id, section_keys).items():
        bodies[key] = _body_of(html[start:end])
    return bodies


def _body_of(node_html: str) -> str:
    """A section node's inner HTML without its leading heading."""
    open_end = node_html.find(">")
    close_start = node_html.rfind("</section>")
    if open_end == -1 or close_start == -1:
        return ""
    inner = node_html[open_end + 1 : close_start]
    heading = re.match(r"\s*<h2\b[^>]*>.*?</h2>", inner, re.IGNORECASE | re.DOTALL)
    return inner[heading.end() :] if heading else inner


def splice_sections(
    html: str,
    template_id,
    rendered: dict[str, str],
    headings: dict[str, str],
) -> tuple[str, list[str], list[str]]:
    """Write rendered sections into ``html`` in place.

    ``rendered`` is ``{section_key: node_html}``; ``headings`` the plain heading
    per key. Each key already in the document replaces that node where it stands;
    the missing ones are appended in the order ``rendered`` was given. Returns
    ``(html, replaced_keys, appended_keys)``.
    """
    spans = find_section_spans(html, template_id, rendered.keys())
    replaced = [key for key in rendered if key in spans]
    appended = [key for key in rendered if key not in spans]
    out = html or ""
    for key in sorted(replaced, key=lambda k: spans[k][0], reverse=True):
        start, end = spans[key]
        out = out[:start] + rendered[key] + out[end:]
    if appended:
        out = out + "".join(rendered[key] for key in appended)
    return out, replaced, appended


def is_untouched(html: Optional[str]) -> bool:
    """Whether a description is empty — the same three spellings the UI accepts."""
    return not html or html == "" or html == "<p></p>"


def merge(html: Optional[str], addition: str, mode: str) -> str:
    """Add ``addition`` to ``html``: ``replace`` it, or ``append`` it."""
    if mode == "replace":
        return addition
    return f"{html or ''}{addition}"

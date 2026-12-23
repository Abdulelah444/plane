# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The one renderer for the Copilot's visuals: Mermaid, charts and HTML documents.

A visual is a ProseMirror data block. Its source lives in the node's
``data-block-data`` attribute (JSON); its *readable* form is the node's children,
which is all a reader outside the editor is ever shown (see card 1/8 and the
editor's ``dataBlockToHtml``). Three surfaces write a visual — the
``insert_visual`` tool, the template renderer and the chat's "place" action — and
they must all emit the exact same bytes, or a block written by one will not open
as the same block in another. So every one of them calls
:func:`render_visual_block`; nothing else builds the markup.

The shape (kept byte-compatible with the editor, ``types.ts``)::

    <div data-block="true" data-block-kind="mermaid" data-block-id="blk-…"
         data-block-data="{html-escaped JSON}">…fallback…</div>

``data-block-data`` is ``html.escape(json.dumps(payload), quote=True)``. nh3 has
no ``data-*`` wildcard, so that attribute and its ``div`` are on the
:mod:`plane.utils.content_validator` allowlist; changing the escaping here would
break the round trip through the sanitizer and the editor.
"""

from __future__ import annotations

import html as _html
import json
import re
import uuid
from typing import Optional

from plane.utils.copilot import document_storage

#: The three contents a visual can hold. ``mermaid`` and ``chart`` are their own
#: block kinds; ``html`` is stored as the editor's ``htmlBlock`` payload with its
#: document kind made explicit (``kindOf: "html"``).
KINDS = ("mermaid", "chart", "html")

#: The surfaces a visual can be written into (``insert_visual``'s ``target``).
#: ``comment`` and ``template_section`` are their own targets; ``work_item`` and
#: ``page`` write a document body. ``vault`` stores an HTML document in the
#: project Vault and writes no document at all, which is what the chat's "Save to
#: Vault" uses.
VISUAL_TARGETS = ("work_item", "page", "comment", "template_section", "vault")

#: ``insert_visual``'s ``mode`` for the chat's "place" action: build the block and
#: return it, writing nothing. The client then writes the description the way
#: the app writes it (through its own issue store), using this exact block — one
#: builder, so a placed visual is byte-identical to a written one.
PREPARE_MODE = "prepare"

#: The block's ``data-block-kind`` per visual kind.
_KIND_ATTR = {"mermaid": "mermaid", "chart": "chart", "html": "htmlBlock"}

#: The label the editor gives each visual kind when it has no caption (see
#: ``VISUAL_FALLBACK_LABEL`` in the editor's ``types.ts``).
_FALLBACK_LABEL = {
    "mermaid": "A Mermaid diagram",
    "chart": "A chart",
    "html": "An interactive HTML document",
}

#: Block ids are short stable handles (``blk-`` + hex), the same shape the
#: editor mints, so locating a block by id works the same on both sides.
BLOCK_ID_PREFIX = "blk-"

#: A diagram or a chart is kilobytes, not megabytes. A multi-megabyte payload is
#: a bug, so it is refused rather than stored where it would bloat every save,
#: search hit and export. An HTML *document* is exempt: above
#: :data:`document_storage.INLINE_DOCUMENT_LIMIT` it is written to the Vault and
#: the block holds a reference instead (see
#: :func:`plane.utils.copilot.document_storage.store_document`), so however large
#: the document, the block itself stays small.
MAX_VISUAL_BYTES = 512 * 1024

#: The statement a Mermaid source may start with. The renderer fails on anything
#: else, so the tool refuses it here with a message that names the alternatives.
MERMAID_KEYWORDS = (
    "graph",
    "flowchart",
    "sequenceDiagram",
    "classDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "erDiagram",
    "gantt",
    "pie",
    "journey",
    "mindmap",
    "timeline",
    "quadrantChart",
    "requirementDiagram",
    "gitGraph",
    "C4Context",
    "sankey-beta",
    "xychart-beta",
    "block-beta",
    "packet-beta",
    "architecture-beta",
)

#: The chart kinds ``TCopilotChart`` allows (``packages/types/src/charts/copilot.ts``).
CHART_KINDS = ("bar", "line", "pie", "burndown")

# Mermaid ignores blank lines and ``%%`` comments, so the keyword check skips them
# before looking at the first real line.
_MERMAID_SKIP = re.compile(r"^\s*(%%.*)?$")


class VisualError(ValueError):
    """A visual payload the editor could not render; the message is user-facing."""


def new_block_id() -> str:
    """A fresh ``blk-…`` id, matching the shape the editor writes."""
    return f"{BLOCK_ID_PREFIX}{uuid.uuid4().hex[:10]}"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _first_mermaid_statement(source: str) -> str:
    for line in source.splitlines():
        if _MERMAID_SKIP.match(line):
            continue
        return line.strip()
    return ""


def validate_mermaid(source: str) -> str:
    """Return the trimmed Mermaid source, or raise :class:`VisualError`.

    Only the first meaningful keyword is checked. The server never parses
    Mermaid (it needs the editor's DOM); this catches the common mistake — prose,
    or a diagram pasted without its ``flowchart``/``sequenceDiagram`` header —
    before it is stored and renders as a red error box.
    """
    text = (source or "").strip()
    if not text:
        raise VisualError("There is no Mermaid source to draw.")
    first = _first_mermaid_statement(text)
    keyword = first.split()[0] if first else ""
    if keyword not in MERMAID_KEYWORDS:
        shown = f"“{keyword}”" if keyword else "nothing"
        raise VisualError(
            f"A Mermaid diagram must start with a diagram keyword, but the source starts with {shown}. "
            "Begin it with one of: " + ", ".join(MERMAID_KEYWORDS[:11]) + ", … "
            "(e.g. “flowchart TD” followed by the nodes)."
        )
    return text


def _require_str(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VisualError(f"`{field}` must be a non-empty string.")
    return value.strip()


def _require_points(points, label: str) -> list[dict]:
    if not isinstance(points, list) or not points:
        raise VisualError(f"`{label}` must be a non-empty list of points.")
    cleaned = []
    for point in points:
        if not isinstance(point, dict):
            raise VisualError(f"Each point in `{label}` must be an object with `key`, `name` and `value`.")
        name = point.get("name")
        if not isinstance(name, str) or not name.strip():
            raise VisualError(f"Each point in `{label}` needs a `name`.")
        value = point.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise VisualError(f"Point “{name}” in `{label}` needs a numeric `value`.")
        entry = {"key": str(point.get("key") or name), "name": name, "value": value}
        ideal = point.get("ideal")
        if isinstance(ideal, (int, float)) and not isinstance(ideal, bool):
            entry["ideal"] = ideal
        cleaned.append(entry)
    return cleaned


def validate_chart(chart) -> dict:
    """Return a chart spec reduced to ``TCopilotChart``, or raise :class:`VisualError`.

    A chart the model hands over can carry anything; the block must hold exactly
    the spec the editor's chart view and the app's chart components read, so the
    shape is rebuilt here rather than trusted.
    """
    if not isinstance(chart, dict):
        raise VisualError("A chart must be an object: {kind, title, metricLabel, points}.")
    kind = str(chart.get("kind") or "").strip()
    if kind not in CHART_KINDS:
        raise VisualError(f"`kind` must be one of: {', '.join(CHART_KINDS)} (got “{kind or 'nothing'}”).")
    title = _require_str(chart.get("title"), "title")
    metric = str(chart.get("metricLabel") or "").strip()
    points = _require_points(chart.get("points"), "points")
    spec: dict = {"kind": kind, "title": title, "metricLabel": metric, "points": points}

    comparison = chart.get("comparison")
    if comparison is not None:
        if not isinstance(comparison, dict):
            raise VisualError("`comparison` must be an object with a `label` and `points`.")
        spec["comparison"] = {
            "label": _require_str(comparison.get("label"), "comparison.label"),
            "points": _require_points(comparison.get("points"), "comparison.points"),
        }

    summary = chart.get("summary")
    if summary is not None:
        if not isinstance(summary, dict):
            raise VisualError("`summary` must be an object with `total`, `completed` and `remaining`.")
        cleaned = {}
        for field in ("total", "completed", "remaining"):
            value = summary.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise VisualError(f"`summary.{field}` must be a number.")
            cleaned[field] = value
        spec["summary"] = cleaned
    return spec


def build_payload(
    kind: str,
    *,
    mermaid: Optional[str] = None,
    chart=None,
    html: Optional[str] = None,
    caption: str = "",
    title: str = "",
    ref: Optional[str] = None,
) -> dict:
    """The ``data-block-data`` payload for one visual, validated and normalised.

    Exactly one source is required and it must match ``kind``. The payload is the
    editor's payload shape (``TMermaidBlockData`` / ``TChartBlockData`` /
    ``THtmlBlockData``), never a wrapper of our own.

    An HTML document may arrive as ``html`` (its source) or as ``ref`` (a Vault
    reference, which is what a large document is stored as). A reference is only
    accepted for ``html``, and only in the exact shape
    :func:`plane.utils.copilot.document_storage.vault_ref` writes.
    """
    kind = (kind or "").strip().lower()
    if kind not in KINDS:
        raise VisualError(f"`kind` must be one of: {', '.join(KINDS)} (got “{kind or 'nothing'}”).")

    supplied = {
        "mermaid": mermaid is not None,
        "chart": chart is not None,
        "html": html is not None,
    }
    if ref is not None and kind != "html":
        raise VisualError(f"`ref` is only for `html` documents; a {kind} is stored in the block itself.")
    if kind == "html" and ref is not None:
        if html is not None:
            raise VisualError("Pass either `html` (the document's source) or `ref` (a Vault reference), not both.")
        file_id = document_storage.parse_ref(ref)
        if file_id is None:
            raise VisualError("`ref` must be a Vault reference of the form `vault:<file id>`.")
        supplied["html"] = True
    given = [name for name, present in supplied.items() if present]
    if given != [kind]:
        if not given:
            raise VisualError(f"`kind` is “{kind}”, so pass `{kind}`.")
        raise VisualError(
            f"`kind` is “{kind}”, but the source given is {', '.join(f'`{g}`' for g in given)}. "
            f"Pass exactly one source, `{kind}`."
        )

    caption = (caption or "").strip()
    title = (title or "").strip()
    if kind == "mermaid":
        payload: dict = {"kind": "mermaid", "diagram": validate_mermaid(mermaid)}
        if caption:
            payload["caption"] = caption
        if title:
            payload["title"] = title
        return payload
    if kind == "chart":
        payload = {"kind": "chart", "spec": validate_chart(chart)}
        if caption:
            payload["caption"] = caption
        return payload

    if ref is not None:
        payload = {
            "kind": "htmlBlock",
            "kindOf": "html",
            "ref": document_storage.vault_ref(document_storage.parse_ref(ref)),
        }
    else:
        payload = {"kind": "htmlBlock", "kindOf": "html", "html": _require_str(html, "html")}
    if caption:
        payload["caption"] = caption
    if title:
        payload["title"] = title
    return payload


def split_large_document(payload: dict, *, block_id: str, project, user) -> dict:
    """Return ``payload`` with a document too large to inline written to the Vault.

    The one decision the block makes about storage (see
    :mod:`plane.utils.copilot.document_storage`): up to the inline limit the
    document stays in the block as ``html``; above it the source is saved to the
    project's Vault and the block carries ``ref: "vault:<file id>"`` instead.

    A payload that is already a reference, or that is not an HTML document, is
    returned unchanged. So is one with no ``project`` / ``user`` to save into (a
    caller outside a request): nothing is stored under a guessed identity. Such a
    document then fails :func:`_check_size`, which is the honest answer — a
    caller with a project must split it, and one without cannot store it at all.

    Raises :class:`VisualError` when the document must be vaulted and could not
    be, so a failed save can never be mistaken for a successful write.
    """
    if not isinstance(payload, dict) or visual_kind_of_payload(payload) != "html":
        return payload
    source = payload.get("html")
    if not isinstance(source, str) or document_storage.is_inline(source):
        return payload
    if project is None or user is None:
        return payload

    stored = document_storage.store_document(
        project,
        source,
        title=str(payload.get("caption") or payload.get("title") or f"Visual {block_id}"),
        user=user,
    )
    if "error" in stored:
        raise VisualError(
            f"This document is larger than {document_storage.INLINE_DOCUMENT_LIMIT // 1024} KB, "
            f"so it belongs in the project Vault, and it could not be saved there: {stored['error']}"
        )

    vaulted = {key: value for key, value in payload.items() if key != "html"}
    vaulted["ref"] = stored["ref"]
    return vaulted


def _payload_bytes(payload: dict) -> int:
    return len(json.dumps(payload).encode("utf-8"))


def _check_size(payload: dict, kind: str) -> None:
    if kind == "html":
        # A document is stored by where it lives, not by the size limit: one that
        # is too large to inline is a reference to the Vault (see
        # `split_large_document`), and a reference is always small. Reaching this
        # with source means either the split was skipped by a caller without a
        # project, or it did not happen — either way, say what to do.
        source = payload.get("html")
        if isinstance(source, str) and not document_storage.is_inline(source):
            raise VisualError(
                f"This document is {document_storage.document_bytes(source) // 1024} KB, over the "
                f"{document_storage.INLINE_DOCUMENT_LIMIT // 1024} KB a block holds inline. "
                "Save it to the project Vault and reference it instead."
            )
        return
    size = _payload_bytes(payload)
    if size > MAX_VISUAL_BYTES:
        raise VisualError(
            f"This {kind} is {size // 1024} KB, over the {MAX_VISUAL_BYTES // 1024} KB limit for a visual "
            "written into a document. A visual should be kilobytes: shorten it, or save the file to the "
            "project Vault and link to it instead of embedding it."
        )


# ---------------------------------------------------------------------------
# The block
# ---------------------------------------------------------------------------


def _escape(value) -> str:
    return _html.escape(str(value or ""), quote=True)


def _rows_table(columns: list[str], rows: list[list[str]]) -> str:
    head = "<tr>" + "".join(f"<th>{_escape(label)}</th>" for label in columns) + "</tr>"
    body = "".join("<tr>" + "".join(f"<td>{_escape(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead>{head}</thead><tbody>{body}</tbody></table>"


def _chart_summary(payload: dict) -> str:
    """A chart's one line: its caption, else its title and metric (editor parity)."""
    caption = str(payload.get("caption") or "").strip()
    if caption:
        return caption
    spec = payload.get("spec") or {}
    title = str(spec.get("title") or "").strip()
    metric = str(spec.get("metricLabel") or "").strip()
    if title and metric:
        return f"{title} ({metric})"
    return title or metric


def _mermaid_summary(payload: dict) -> str:
    return str(payload.get("caption") or payload.get("title") or "").strip()


def _html_summary(payload: dict) -> str:
    return str(payload.get("caption") or payload.get("title") or "").strip()


#: The frame settings a template block adds to a visual payload (see THE VISUAL
#: BLOCK CONTRACT in ``plane.utils.template_blocks``). They belong to the block,
#: not to what it shows, so they are stripped before a document is drawn — the
#: editor's payloads are fixed shapes, and they must behave identically whether
#: they came from a template or from ``insert_visual``.
FRAME_FIELDS = ("minHeight", "frame")


def visual_payload(visual) -> dict:
    """A stored visual payload with the block's frame settings removed."""
    if not isinstance(visual, dict):
        raise VisualError("A visual payload must be an object.")
    return {key: value for key, value in visual.items() if key not in FRAME_FIELDS}


def frame_of(payload) -> dict:
    """The frame settings a template block asked for.

    ``allowApi`` is closed unless the block turned it on — a block is the only
    place that grants it, and a payload without a ``frame`` was never written by
    a template block.
    """
    frame = (payload or {}).get("frame") if isinstance(payload, dict) else None
    frame = frame if isinstance(frame, dict) else {}
    return {"allowApi": bool(frame.get("allowApi"))}


def min_height_of(payload) -> Optional[int]:
    """The frame height a payload asks for, in px, or ``None``."""
    value = (payload or {}).get("minHeight") if isinstance(payload, dict) else None
    return value if isinstance(value, int) and value > 0 else None


def fallback_html(kind: str, payload: dict) -> str:
    """The block's readable children — what every reader outside the editor sees.

    Mirrors ``dataBlockToHtml`` in the editor: the html block shows its caption
    only (empty with none); mermaid and chart show a small "Visual / Caption"
    table with a neutral label when there is no caption. The source is never
    emitted, so a plain-HTML reader never gets a wall of markup.

    A template block's payload also carries its frame settings (``minHeight``,
    ``allowScripts``, ``allowApi``); those are attributes of the block, never
    reader-facing text, so they are not part of the fallback.
    """
    if kind == "html":
        label = _html_summary(payload)
        return f"<p>{_html.escape(label)}</p>" if label else ""
    summary = _mermaid_summary(payload) if kind == "mermaid" else _chart_summary(payload)
    return _rows_table(["Visual", "Caption"], [[_FALLBACK_LABEL[kind], summary or "—"]])


def render_visual_block(payload, *, block_id: Optional[str] = None, project=None, user=None) -> str:
    """Render one visual payload as the ``<div data-block>`` the editor writes.

    ``payload`` is the block's data (see :func:`build_payload`); ``block_id`` is
    any existing ``blk-…`` when replacing in place, a fresh one otherwise. This
    is the single builder every visual writer goes through.

    ``project`` / ``user`` are what an HTML document too large to inline is saved
    to the Vault with (:func:`split_large_document`). Omit them only where there
    is nothing to save into — an export, a test helper — and pass an inline-sized
    document; a large one raises :class:`VisualError` rather than being stored
    where it would bloat every save.
    """
    if not isinstance(payload, dict):
        raise VisualError("A visual payload must be an object.")
    kind = str(payload.get("kind") or "")
    visual_kind = "html" if kind == "htmlBlock" else kind
    if visual_kind not in KINDS:
        raise VisualError(f"Unsupported visual kind: “{kind or 'nothing'}”.")
    payload = split_large_document(payload, block_id=block_id or new_block_id(), project=project, user=user)
    _check_size(payload, visual_kind)
    # Frame settings stay in `data-block-data`: the editor drops the key it does
    # not know, while the preview (which reads the block before any editor) can
    # tell whether this document may scripts and call the API (plan 2e).
    height = min_height_of(payload)
    if visual_kind == "html":
        payload.setdefault("frame", frame_of(payload))

    data = _html.escape(json.dumps(payload), quote=True)
    block_kind = _KIND_ATTR[visual_kind]
    block = block_id if block_id and block_id.startswith(BLOCK_ID_PREFIX) else new_block_id()
    height_attr = f' data-block-min-height="{height}"' if height else ""
    return (
        f'<div data-block="true" data-block-kind="{block_kind}" '
        f'data-block-id="{_escape(block)}"{height_attr} data-block-data="{data}">'
        f"{fallback_html(visual_kind, payload)}</div>"
    )


def visual_kind_of_payload(payload) -> str:
    """The visual kind a stored payload holds (back-compat: ``html`` by default)."""
    if not isinstance(payload, dict):
        return ""
    kind = payload.get("kind")
    if kind == "mermaid" or kind == "chart":
        return kind
    if kind == "htmlBlock":
        kind_of = payload.get("kindOf")
        return kind_of if kind_of in KINDS else "html"
    return ""


def kind_of_visual(payload) -> str:
    """The visual kind (``mermaid`` / ``chart`` / ``html``) a payload holds.

    The public name for :func:`visual_kind_of_payload`; kept beside it so a
    caller reading a tool's result does not have to know the payload shapes.
    """
    return visual_kind_of_payload(payload)


def summary_of_payload(payload) -> str:
    """One line about a visual, for an approval card or an activity log."""
    kind = visual_kind_of_payload(payload)
    if kind == "mermaid":
        return _mermaid_summary(payload) or "a Mermaid diagram"
    if kind == "chart":
        return _chart_summary(payload) or "a chart"
    if kind == "html":
        return _html_summary(payload) or "an interactive HTML document"
    return "a visual"


#: A ``data-block`` opening tag, for locating a block inside stored HTML.
_BLOCK_ID_RE = re.compile(r'data-block-id\s*=\s*"([^"]*)"', re.IGNORECASE)
_DIV_TOKEN = re.compile(r"<div\b|</div>", re.IGNORECASE)


def block_end_index(html: str, block_id: str) -> Optional[int]:
    """Index just past the ``</div>`` closing the block with ``block_id``, or ``None``.

    Counts nested ``<div>``/``</div>`` from the block's opening tag so a block
    that contains other divs is closed at the right place (a data block's
    fallback is a table or a paragraph, but a stored document may nest divs).
    """
    if not html or not block_id:
        return None
    for opener in re.finditer(r"<div\b[^>]*>", html, re.IGNORECASE):
        ids = _BLOCK_ID_RE.findall(opener.group(0))
        if not ids or ids[0] != block_id:
            continue
        depth = 0
        for token in _DIV_TOKEN.finditer(html, opener.start()):
            if token.group(0).startswith("</"):
                depth -= 1
                if depth == 0:
                    return token.end()
            else:
                depth += 1
        return None
    return None

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Typed template-section blocks: our renderer, not the model's.

The model never authors HTML or Markdown structure. It returns structured JSON
matching a section's ``blocks`` schema; this module validates it leniently, then
renders it to editor HTML we control (real tables, task lists, callouts, cards).
Cross-section ``ref`` resolution and the ``open_items`` collector also live here
(both are deterministic, done by code, never by the model).

DATA CONTRACT (one entry per declared block, in order):
    html / mermaid / chart
              -> the visual's own payload (see THE VISUAL BLOCK CONTRACT below)
    prose     -> {"paragraphs": ["...", ...]}
    list      -> {"items": ["...", ...]}
    checklist -> {"items": ["...", ...]}          (fixed_items prepended by us)
    table     -> {"rows": [{"<colkey>": text, ...}, ...]}
    cards     -> {"cards": [{"title": text, "<fieldkey>": value, ...}]}
                 text field -> string; list field -> list; table field -> rows
Any leaf text value may instead be {"open": "question"} (rendered as an OPEN
callout, never as loose prose).
"""

from __future__ import annotations

import html as _html
import json
import re

ALLOWED_BLOCK_TYPES = (
    "prose",
    "list",
    "checklist",
    "table",
    "cards",
    "coverage",
    "relations",
    "open_items",
    "checks",
    "html",
    "mermaid",
    "chart",
)
# NOTE: this list is not ``DATA_BLOCK_TYPES`` in the editor
# (``packages/editor/src/extensions/data-block/types.ts``). This one names the
# kinds a *template section* may declare and have filled; that one names the
# kinds a *data block node* can be in a document. They overlap but serve
# different contracts — do not derive either from the other.
#
# ``mermaid`` and ``chart`` were added here so a template may ask for them and a
# document holding them validates. The server never draws either — Mermaid needs
# the editor's DOM and theme, a chart the app's chart components — so both are
# emitted as a ``data-block`` the editor draws, with a caption-only fallback for
# every reader outside it (see ``_render_visual_block``).
#
# THE VISUAL BLOCK CONTRACT (the ``html`` block, plus ``mermaid`` and ``chart``):
#
#     type          "html" | "mermaid" | "chart"
#     title         optional heading for the block
#     kind          "mermaid" | "chart" | "html" — what the visual actually is.
#                   On an ``html`` block this is what the model is asked for; a
#                   ``mermaid``/``chart`` block's kind is fixed by its type.
#     prompt        what the visual must show, in the author's words. This is the
#                   instruction the model gets; without it the model has a block
#                   shape and nothing to put in it.
#     allow_scripts default TRUE for ``kind: html``: the document may run its own
#                   scripts (it always runs in the sandboxed, never-same-origin
#                   frame). ``false`` only marks a document that needs none.
#     allow_api     default FALSE: the document may call Plane's API, READ ONLY,
#                   under the short-lived preview token (see ``preview_token``
#                   and card 2e). Never a write path.
#     min_height    the frame's minimum height in px (the block grows past it).
#     enabled       kept for templates authored before ``kind`` existed: an html
#                   block that names a ``kind`` or ``prompt`` is meant even when
#                   this is absent or false.
#
# The model's output for these blocks is never a bare string. It is the visual's
# own payload shape — ``{"diagram": …}`` for mermaid, a chart spec for chart, a
# complete HTML *document* for html — and our renderer turns it into the same
# ``<div data-block>`` the editor writes (``copilot.visuals.render_visual_block``).

#: The visual kinds an ``html`` block may name (``copilot.visuals.KINDS``).
VISUAL_KINDS = ("mermaid", "chart", "html")

#: The block types that hold a visual, on both sides of the contract.
VISUAL_BLOCK_TYPES = ("html", "mermaid", "chart")

# NOTE: a visual block is *not* in ``CODE_BUILT_BLOCK_TYPES`` below. It was added
# there when the server could only summarise one from its caption; now it emits
# the editor's block from the model's own output, so the model — not code — is
# what fills it.

#: The client-side frame height a generated document gets when it names none.
DEFAULT_MIN_HEIGHT = 320

#: What each visual kind's value must be, for the validation message that tells
#: a model its answer was the wrong shape (the full description is the one the
#: model is sent: ``template_generation.VISUAL_OUTPUT_SHAPES``).
VISUAL_OUTPUT_HINTS = {
    "mermaid": '{"diagram": "<mermaid source>"}',
    "chart": '{"kind": "bar", "title": "…", "metricLabel": "…", "points": [{"key": "…", "name": "…", "value": 0}]}',
    "html": '{"html": "<!doctype html> …</html>"} — a complete, self-contained document',
}

_FENCE = re.compile(r"^\s*(?:```|~~~)(?:json)?\s*", re.I)


def parse_model_json(text: str) -> dict | list | None:
    """Parse model output leniently: strip a fenced block, then tolerate the
    common faults (trailing commas)."""
    if text is None:
        return None
    stripped = str(text).strip()
    if not stripped:
        return None

    candidates = [stripped]
    fence = _FENCE.match(stripped)
    if fence:
        inner = stripped[fence.end() :]
        inner = re.sub(r"\s*(?:```|~~~)\s*$", "", inner).strip()
        candidates.insert(0, inner)

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass
        fixed = re.sub(r",\s*([}\]])", r"\1", candidate)  # trailing commas
        if fixed != candidate:
            try:
                return json.loads(fixed)
            except json.JSONDecodeError:
                continue
    return None


def is_open(value) -> bool:
    return isinstance(value, dict) and "open" in value


def open_question(value) -> str:
    if is_open(value):
        return str(value.get("open", ""))
    return ""


def inline(text: str) -> str:
    """Inline emphasis only: bold, code, links. Everything else is escaped."""
    text = _html.escape(str(text or ""))

    def _link(match):
        label = _html.escape(match.group(1))
        href = _html.escape(match.group(2), quote=True)
        return f'<a href="{href}">{label}</a>'

    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", _link, text)
    return text


def leaf(value, default: str = "") -> str:
    if value is None:
        return default
    if is_open(value):
        return f'<span data-open="true"><strong>OPEN</strong> — {_html.escape(open_question(value))}</span>'
    if isinstance(value, (dict, list)):
        return _html.escape(json.dumps(value, default=str))
    return inline(value)


def _render_table(table: dict) -> str:
    columns = [c for c in (table.get("columns") or []) if isinstance(c, dict)]
    rows = table.get("rows") or []
    row_id_prefix = table.get("row_id_prefix")

    head_cells = [f"<th>{_html.escape(str(c.get('label') or c.get('key') or ''))}</th>" for c in columns]
    if row_id_prefix:
        head_cells.insert(0, '<th class="row-id"></th>')

    body_rows = []
    for index, row in enumerate(rows):
        # A row id is assigned by code (never the model) and is the stable
        # identity a comment anchor can point at: it survives regeneration
        # exactly when the row does, so an anchored `data-row-id` is the anchor
        # target an editor re-locates by id rather than by text.
        row_id = f"{row_id_prefix}{index + 1}"
        tr_attrs = f' data-row-id="{_html.escape(row_id, quote=True)}"' if row_id_prefix else ""
        cells = []
        if row_id_prefix:
            cells.append(f"<td>{_html.escape(row_id)}</td>")
        for column in columns:
            value = row.get(column.get("key"), "") if isinstance(row, dict) else ""
            cells.append(f"<td>{leaf(value)}</td>")
        body_rows.append(f"<tr{tr_attrs}>" + "".join(cells) + "</tr>")

    return "<table><thead><tr>" + "".join(head_cells) + "</tr></thead><tbody>" + "".join(body_rows) + "</tbody></table>"


def _render_cards(card_block: dict, payload: dict) -> str:
    cards = payload.get("cards") or []
    id_prefix = card_block.get("id_prefix", "R")
    title_label = card_block.get("title_label", "Name")
    fields = [f for f in (card_block.get("fields") or []) if isinstance(f, dict)]

    out = []
    for index, card in enumerate(cards):
        if not isinstance(card, dict):
            card = {}
        card_id = f"{id_prefix}{index + 1}"
        title = card.get("title") or card.get(title_label) or f"{id_prefix}{index + 1}"
        # The card id is the stable anchor target: a comment can point at "R3"
        # or at one field of "R3" ("R3 — Refused when"), and the editor
        # re-locates the anchor by this id, not by its text.
        out.append(
            f'<h3 data-card-id="{_html.escape(card_id, quote=True)}">'
            f"{_html.escape(card_id)}. {_html.escape(str(title))}</h3>"
        )

        rows = []
        for field in fields:
            key = field.get("key")
            label = field.get("label") or key or ""
            value = card.get(key, "")
            kind = field.get("kind", "text")
            field_key_attr = f' data-field-key="{_html.escape(str(key), quote=True)}"' if key else ""
            if kind == "list":
                items = value if isinstance(value, list) else ([] if is_open(value) else [value])
                cell = "<ul>" + "".join(f"<li>{leaf(item)}</li>" for item in items) + "</ul>"
            elif kind == "table":
                cell = _render_table(
                    {"columns": field.get("columns") or [], "rows": value if isinstance(value, list) else []}
                )
            else:
                cell = leaf(value)
            rows.append(
                f"<tr{field_key_attr}><th>{_html.escape(str(label))}</th><td>{cell}</td></tr>"
            )
        out.append("<table><tbody>" + "".join(rows) + "</tbody></table>")
    return "".join(out)


def visual_kind_of_block(block: dict) -> str:
    """The visual kind a block describes: its ``kind``, else its own type.

    A ``mermaid``/``chart`` block is that kind by definition. An ``html`` block
    holds whichever of the three an author named (an interactive document by
    default), and the same field tells the model what to write.
    """
    stated = str((block or {}).get("kind") or "").strip().lower()
    if stated in VISUAL_KINDS:
        return stated
    btype = str((block or {}).get("type") or "").strip().lower()
    return "html" if btype not in VISUAL_KINDS else btype


def build_visual_payload(kind: str, raw, *, title: str = "") -> dict:
    """One block's model output as the visual payload the editor draws.

    ``raw`` is what the model returned for the block — the documented shape for
    the kind (``{"diagram": …}``, a chart spec, a document string) — and this
    reduces it to the editor's payload (``copilot.visuals.build_payload``), whose
    validation is the only validator that matters: a payload it refuses would
    not open in the editor either. A payload that is already a reference (a
    document too large to inline, stored by the run before rendering) is kept as
    one.

    Raises :class:`~plane.utils.copilot.visuals.VisualError` when the output is
    not a usable visual; the caller decides whether that is a reader fallback.
    """
    from plane.utils.copilot import visuals

    payload = raw if isinstance(raw, dict) else {}
    caption = str(payload.get("caption") or (raw.get("title") if isinstance(raw, dict) else "") or title or "").strip()
    if kind == "mermaid":
        source = payload.get("diagram") if isinstance(payload, dict) else None
        if source is None and isinstance(raw, str):
            source = raw
        return visuals.build_payload("mermaid", mermaid=source, caption=caption)
    if kind == "chart":
        # A chart spec may be the payload's ``spec`` or the payload itself.
        spec = payload.get("spec")
        if not isinstance(spec, dict):
            spec = {key: value for key, value in payload.items() if key not in ("caption", "spec")}
        return visuals.build_payload("chart", chart=spec, caption=caption)

    if payload.get("ref"):
        return visuals.build_payload("html", ref=payload.get("ref"), caption=caption)
    if isinstance(raw, str):
        # A bare string payload is the document itself (the pre-contract shape).
        return visuals.build_payload("html", html=raw, caption=caption)
    document = payload.get("html")
    return visuals.build_payload("html", html=document if isinstance(document, str) else "", caption=caption)


def _render_html_block(block: dict, payload) -> str:
    """A visual block's output as the ``data-block`` the editor draws.

    The output is turned into the editor's visual payload and rendered by the
    one builder every visual writer uses
    (:func:`plane.utils.copilot.visuals.render_visual_block`), so a template's
    document is byte-identical to one ``insert_visual`` wrote. The block's
    document is never emitted here: ``render_visual_block`` stores it inline, or
    in the project Vault above the inline limit, and emits the editor's
    caption-only fallback for readers outside the editor — never a ``<pre><code>``
    wall of source.

    The frame height is ``min_height`` (or the default) and the block's
    ``allow_scripts`` / ``allow_api`` flags ride in the payload, so the frame and
    the preview token policy read the author's intent from the block itself.
    """
    from plane.utils.copilot.visuals import VisualError, render_visual_block

    kind = visual_kind_of_block(block)
    min_height = block.get("min_height")
    if not isinstance(min_height, int) or min_height <= 0:
        min_height = DEFAULT_MIN_HEIGHT
    try:
        visual = build_visual_payload(kind, payload, title=str(block.get("title") or ""))
    except VisualError:
        # Output that would not open in the editor is not shown as markup or as
        # source: the reader is told, in words, that a visual belongs here. A
        # block with no output at all says so.
        raw = payload if isinstance(payload, (dict, str)) else ""
        if not raw or (isinstance(raw, dict) and not any(raw.get(key) for key in ("html", "ref", "diagram", "spec"))):
            return "<p>None.</p>"
        return _render_visual_block(kind, raw)

    # `minHeight` is a number the editor may ignore; the two switches ride in the
    # `frame` key it does not know and drops, so the frame and the token policy
    # read the author's intent while the document decides nothing itself.
    visual["minHeight"] = min_height
    if kind == "html":
        # `allow_scripts` is the author's note on what the document needs; the
        # frame itself always runs with `allow-scripts` and never with
        # `allow-same-origin` (see the editor's sandbox module), so this never
        # widens what a document may do. `allow_api` is the one real grant, and
        # the preview CSP and the token mint both read it.
        visual["frame"] = {"allowApi": bool(block.get("allow_api"))}
    return render_visual_block(visual)


def _render_visual_block(kind: str, raw) -> str:
    """The reader-facing fallback for a visual whose output could not be drawn.

    A server-side renderer emits **text only** — the block's caption/title — and
    never the source: a reader outside the editor gets a sentence naming the
    visual and what it should show, not a wall of markup. This is the answer for
    output the editor would refuse (a diagram with no keyword, an empty
    document), so the section still says a visual belongs there.
    """
    placeholder = {"mermaid": "a Mermaid diagram", "chart": "a chart"}.get(kind, "an embedded HTML visual")
    if isinstance(raw, dict):
        caption = str(raw.get("caption") or raw.get("title") or "").strip()
        if not caption and kind == "chart":
            spec = raw.get("spec")
            if isinstance(spec, dict):
                caption = str(spec.get("title") or "").strip()
        return f"<p>{_html.escape(caption)}</p>" if caption else f"<p>{placeholder}</p>"
    if isinstance(raw, str) and raw.strip():
        # A bare definition or spec has no caption: show the placeholder, never
        # the source.
        return f"<p>{placeholder}</p>"
    return "<p>None.</p>"


def _render_open_items(rows) -> str:
    """The open-questions panel's plain form: a numbered list, or "None."."""
    if not isinstance(rows, list) or not rows:
        return "<p>None.</p>"
    items = []
    for index, row in enumerate(rows):
        if isinstance(row, dict):
            question = row.get("question") or ""
            section = row.get("section") or ""
        else:
            question, section = str(row), ""
        suffix = f" ({_html.escape(str(section))})" if section else ""
        items.append(f"<li>{index + 1}. {_html.escape(str(question))}{suffix}</li>")
    return "<ul>" + "".join(items) + "</ul>"


def _task_item(text: str) -> str:
    return (
        '<li data-type="taskItem" data-checked="false">'
        '<label><input type="checkbox"><span></span></label>'
        f'<div><p>{leaf(text)}</p></div></li>'
    )


def render_blocks(schema_blocks: list, data: dict) -> str:
    """Render a section's validated ``data`` against its ``blocks`` schema to HTML.

    ``data`` may be keyed by block index (``{"0": {...}, "1": {...}}``) or may
    already be a list of per-block payloads.
    """
    entries = [b for b in (schema_blocks or []) if isinstance(b, dict)]
    out: list[str] = []

    def payload_for(index: int):
        return (
            data.get(str(index))
            if isinstance(data, dict)
            else (data[index] if isinstance(data, list) and index < len(data) else {})
        )

    for index, block in enumerate(entries):
        payload = payload_for(index) or {}
        if not isinstance(payload, dict):
            payload = {}
        btype = block.get("type")

        if btype == "prose":
            paragraphs = payload.get("paragraphs") or payload.get("text") or []
            for paragraph in paragraphs if isinstance(paragraphs, list) else []:
                out.append(f"<p>{leaf(paragraph)}</p>")
        elif btype == "list":
            items = payload.get("items") if isinstance(payload.get("items"), list) else []
            out.append("<ul>" + "".join(f"<li>{leaf(item)}</li>" for item in items) + "</ul>")
        elif btype == "checklist":
            items = payload.get("items") if isinstance(payload.get("items"), list) else []
            fixed = [f for f in (block.get("fixed_items") or []) if isinstance(f, str)]
            all_items = fixed + items
            out.append(
                "<ul data-type=\"taskList\">" + "".join(_task_item(item) for item in all_items) + "</ul>"
            )
        elif btype == "table":
            rows = (
                payload.get("rows")
                if isinstance(payload.get("rows"), list)
                else (payload if isinstance(payload, list) else [])
            )
            out.append(_render_table({**block, "rows": rows}))
        elif btype == "cards":
            out.append(_render_cards(block, payload))
        elif btype == "coverage":
            from plane.utils.template_coverage import render_coverage

            out.append(render_coverage(block, payload if isinstance(payload, dict) else {}))
        elif btype == "relations":
            payload = payload if isinstance(payload, dict) else {}
            edges = payload.get("edges") or []
            if not edges:
                out.append("<p>No links.</p>")
            else:
                items = "".join(
                    f"<li>{_html.escape(str(e.get('from')))} → {_html.escape(str(e.get('to')))}"
                    + (f": {_html.escape(str(e.get('label')))}" if e.get("label") else "")
                    + "</li>"
                    for e in edges
                    if isinstance(e, dict)
                )
                out.append("<ul>" + items + "</ul>")
        elif btype in VISUAL_BLOCK_TYPES:
            # The model may write a visual only here, and only when the template
            # asked for this block. It is never executed by our renderer: the
            # block carries it and the editor shows it in the sandboxed frame.
            # The block's own caption/title covers output the editor would refuse.
            if isinstance(payload, dict) and block.get("title") and not payload.get("caption"):
                payload = {**payload, "title": block.get("title")}
            out.append(_render_html_block(block, payload))

        elif btype == "open_items":
            from plane.utils.template_coverage import render_coverage  # noqa: F401

            items = payload.get("rows") if isinstance(payload, dict) else []
            out.append(_render_open_items(items))
        else:
            continue

    return "".join(out)


# Blocks our code fills (from refs or the rest of the document). The model is
# never asked for them, so they must not be validated as model output. Visual
# blocks (``html``, ``mermaid``, ``chart``) are deliberately absent: the
# model's output for them is the visual's own payload, reduced and validated by
# ``copilot.visuals.build_payload`` — a validator with a message the model can
# act on — and rendered as the editor's ``data-block`` (see
# ``_render_html_block``).
CODE_BUILT_BLOCK_TYPES = ("coverage", "relations", "open_items", "checks")


def is_code_built(block) -> bool:
    return isinstance(block, dict) and block.get("type") in CODE_BUILT_BLOCK_TYPES


def validate_blocks(schema_blocks: list, data: dict) -> list[str]:
    """Return human-oriented validation errors against the schema (no ref rules).

    Code-built blocks are skipped: expecting model output for them would fail a
    section on a block the model was never told to write.
    """
    errors: list[str] = []
    entries = [b for b in (schema_blocks or []) if isinstance(b, dict)]

    def payload_for(index: int):
        return (
            data.get(str(index))
            if isinstance(data, dict)
            else (data[index] if isinstance(data, list) and index < len(data) else None)
        )

    for index, block in enumerate(entries):
        if is_code_built(block):
            continue
        payload = payload_for(index)
        if payload is None:
            errors.append(f"Block {index + 1} ({block.get('type')}) is missing output.")
            continue
        if block.get("type") in VISUAL_BLOCK_TYPES:
            # A visual's output is checked by the one validator that matters — the
            # editor's payload builder — so a malformed diagram, a chart with no
            # points or an empty document is rejected with its own message. The
            # value itself must be the block's shape (the object the schema asks
            # for), never a bare string: that was what the old contract produced.
            if not isinstance(payload, dict):
                errors.append(
                    f"Block {index + 1} ({block.get('type')}) must be an object — "
                    + VISUAL_OUTPUT_HINTS.get(visual_kind_of_block(block), "")
                )
                continue
            try:
                build_visual_payload(visual_kind_of_block(block), payload)
            except Exception as error:  # noqa: BLE001 — the message is what the model gets
                errors.append(f"Block {index + 1} ({block.get('type')}): {error}")
            continue
        if not isinstance(payload, dict):
            errors.append(f"Block {index + 1} ({block.get('type')}) must be an object.")
            continue
        btype = block.get("type")
        if btype in ("prose", "list"):
            items_key = "paragraphs" if btype == "prose" else "items"
            if not isinstance(payload.get(items_key), list):
                errors.append(f"Block {index + 1} ({btype}) needs {items_key} as a list.")
        elif btype == "checklist":
            extras = payload.get("items", [])
            if not isinstance(extras, list):
                errors.append(f"Block {index + 1} (checklist) needs items as a list.")
        elif btype == "table":
            if not isinstance(payload.get("rows"), list):
                errors.append(f"Block {index + 1} (table) needs rows as a list.")
            min_rows = block.get("min_rows")
            if isinstance(min_rows, int) and len(payload.get("rows") or []) < min_rows:
                errors.append(f"Block {index + 1} (table) has fewer rows than min_rows {min_rows}.")
        elif btype == "cards":
            if not isinstance(payload.get("cards"), list):
                errors.append(f"Block {index + 1} (cards) needs cards as a list.")

    return errors


def collect_open_items(data: dict) -> list[str]:
    """Collect every OPEN question anywhere in a section's data, uniquely."""
    found: list[str] = []
    seen: set[str] = set()

    def walk(value):
        if is_open(value):
            question = open_question(value).strip()
            if question and question not in seen:
                seen.add(question)
                found.append(question)
        elif isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
        elif isinstance(value, str):
            for match in re.finditer(r"\bOPEN:\s*(.+)", value):
                token = match.group(1).strip()
                if token and token not in seen:
                    seen.add(token)
                    found.append(token)

    walk(data)
    return found


def collect_open_items_across(sections: list[dict], data_by_key: dict) -> list[dict]:
    """Open items across ALL sections, tagged with the section that raised them."""
    rows: list[dict] = []
    seen: set[str] = set()
    for section in sections:
        key = str(section.get("key", ""))
        heading = section.get("heading") or key
        for question in collect_open_items(data_by_key.get(key, {})):
            if question in seen:
                continue
            seen.add(question)
            rows.append({"question": question, "section": heading})
    return rows


def resolve_ref(ref: str, data_by_key: dict, key_map: dict) -> dict:
    """Resolve a ``ref`` like "tests.name". Returns {section, field, values, missing}."""
    if not ref or "." not in ref:
        return {"section": None, "field": None, "values": [], "missing": [ref] if ref else []}
    section_key, field_key = ref.split(".", 1)
    section_key = section_key.strip()
    field_key = field_key.strip()
    section_data = data_by_key.get(section_key)
    if not isinstance(section_data, dict):
        return {"section": section_key, "field": field_key, "values": [], "missing": [ref]}

    values: list[str] = []
    missing: list[str] = []
    # field_key references a cards "id" or table column named field_key; we scan
    # cards/rows heuristically for that field.
    def collect(value):
        if isinstance(value, dict):
            # a table row or card: gather the field at field_key or "id"
            if field_key in value:
                v = value[field_key]
                if isinstance(v, str):
                    values.append(v)
                elif isinstance(v, list):
                    values.extend(str(x) for x in v)
            if "id" in value and field_key == "id":
                values.append(str(value["id"]))
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(section_data)
    if not values:
        missing = [ref]
    return {"section": section_key, "field": field_key, "values": list(dict.fromkeys(values)), "missing": missing}


def block_names(sections: list[dict]) -> dict[str, str]:
    """Map section key -> heading for ref/collector reporting."""
    return {str(s.get("key")): str(s.get("heading") or s.get("key") or "") for s in sections if s.get("key")}


def check_sections(sections: list[dict], data_by_key: dict) -> list[dict]:
    """Deterministic Checks-strip checks over a generated document.

    Returns problems as ``{"section": heading, "message": ...}``: unresolved
    ``ref``s and unmet min_rows/min_items. Warns; does not block saving.
    (The natural-language coverage DSL is layered on separately.)
    """
    problems: list[dict] = []
    names = block_names(sections)

    for section in sections:
        key = section.get("key")
        data = data_by_key.get(key)
        heading_label = section.get("heading") or key
        blocks = section.get("blocks") or []

        for block in blocks:
            if not isinstance(block, dict):
                continue
            refs: list[str] = []
            for column in block.get("columns") or []:
                if isinstance(column, dict) and column.get("ref"):
                    refs.append(column["ref"])
            for field in block.get("fields") or []:
                if isinstance(field, dict) and field.get("ref"):
                    refs.append(field["ref"])
            for ref in refs:
                resolved = resolve_ref(ref, data_by_key, names)
                if resolved["missing"]:
                    problems.append(
                        {
                            "section": heading_label,
                            "message": f'Ref "{ref}" does not resolve '
                            f"(nothing in {resolved['section']}.{resolved['field']}).",
                        }
                    )

        if isinstance(data, dict):
            for index, block in enumerate(blocks):
                errors = validate_blocks([block], {str(index): data.get(str(index))})
                for error in errors:
                    problems.append({"section": heading_label, "message": error})

    return problems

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
# document holding them validates. The server never renders either: Mermaid is
# rendered by the editor only, and both are emitted as a caption only (see
# ``_render_visual_block``).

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


def _render_html_block(raw) -> str:
    """The html block's reader-facing fallback: its caption/title, never its source.

    A server-side renderer must never emit executable markup into an exported
    document, and it must never dump the source either: escaped source reaches
    every reader as one wall of ``<div class=…>``, which is exactly what makes an
    exported or re-read document look broken. What is emitted here is **text** —
    the block's caption or title if it has one, otherwise a neutral placeholder.
    The real picture is the block's snapshot, added separately; this is the
    fallback for a reader that has none.
    """
    if isinstance(raw, dict):
        source = raw.get("html")
        has_source = isinstance(source, str) and source.strip()
        caption = str(raw.get("caption") or raw.get("title") or "").strip()
        if not has_source and not caption:
            return "<p>None.</p>"
        return f"<p>{_html.escape(caption)}</p>" if caption else "<p>an embedded HTML visual</p>"
    if isinstance(raw, str) and raw.strip():
        # A bare string payload has no caption to show, only source. Show the
        # placeholder: the source itself is never reader-facing text.
        return "<p>an embedded HTML visual</p>"
    return "<p>None.</p>"


def _render_visual_block(kind: str, raw) -> str:
    """The reader-facing fallback for a ``mermaid`` or ``chart`` block.

    Same rule as the html block: a server-side renderer emits **text only**, the
    block's caption/title, and never the source. The server never draws either
    kind — Mermaid needs the editor's DOM and theme, and a chart needs the app's
    chart components — so a summary is all it can honestly say. With no caption
    there is still a neutral label: a reader should know a visual is there.
    """
    placeholder = "a Mermaid diagram" if kind == "mermaid" else "a chart"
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
        elif btype == "html":
            # The model may write HTML only here, and only when the template
            # asked for this block. It is never executed by our renderer: the
            # block stores it and the editor shows it in a sandboxed iframe.
            # A payload may be the bare source (the model's contract) or the
            # block shape with a caption; only the caption is reader-facing.
            if isinstance(payload, dict):
                raw = {
                    "html": payload.get("html"),
                    "caption": payload.get("caption"),
                    "title": payload.get("title") or block.get("title"),
                }
            else:
                raw = payload
            out.append(_render_html_block(raw))

        elif btype in ("mermaid", "chart"):
            # Never rendered by the server: a summary only (see _render_visual_block).
            out.append(_render_visual_block(btype, payload))

        elif btype == "open_items":
            from plane.utils.template_coverage import render_coverage  # noqa: F401

            items = payload.get("rows") if isinstance(payload, dict) else []
            out.append(_render_open_items(items))
        else:
            continue

    return "".join(out)


# Blocks our code fills (from refs or the rest of the document). The model is
# never asked for them, so they must not be validated as model output.
#
# `mermaid` and `chart` are here for a different reason: the payload the model
# would have to write (a valid Mermaid definition, a chart spec) cannot be
# rendered or checked by the server, so a section that declares one gets its
# caption only. Treating them as code-built keeps the model from being asked for
# output we never render.
CODE_BUILT_BLOCK_TYPES = ("coverage", "relations", "open_items", "checks", "html", "mermaid", "chart")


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

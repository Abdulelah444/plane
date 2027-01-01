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

from plane.utils.copilot.visuals import VisualError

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
# WHICH VISUAL BLOCKS ARE OFFERED (one rule: ``visual_offer`` below). A block is
# offered when the author meant it; it is turned off when he did not, and a block
# that is off is never sent to the model, never required of it and never drawn.
# A ``mermaid``/``chart`` block is meant by its type; an ``html`` block is meant
# when it names its ``kind``, says what it shows (its own ``prompt``), is
# ``enabled``, or its section sets ``allow_html``. A bare block (none of those)
# follows its section: the section's own ``prompt`` ("Visual document") is its
# instruction, and a section that says nothing keeps it off. ``enabled: false``
# on a block with neither a ``kind`` nor a ``prompt`` turns it off outright — the
# author said no. This replaced an older, stricter rule ("a bare block is always
# off") because it made an author's own "Visual document" section fail every
# time, with nothing said about why (see DECISIONS.md and template fill 5/9).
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


def _value_present(value) -> bool:
    """Whether a value counts as filled (not blank).

    A value is present when it is non-blank text, a non-empty list with at least
    one non-blank entry, a non-empty table, or an open question with a non-blank
    question. ``{"open": ""}`` is blank.
    """
    if value is None:
        return False
    if is_open(value):
        return bool(open_question(value).strip())
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(_value_present(item) for item in value)
    if isinstance(value, dict):
        if "rows" in value:
            return _value_present(value.get("rows"))
        return bool(value)
    return True


def _row_id_column(block: dict) -> dict | None:
    """The declared column that repeats the row's code-made id, if any.

    A column whose label is ``#`` or ``<prefix>#`` (e.g. ``J#``) is filled by our
    code with the row id, so a blank value there is not a model error.
    """
    prefix = str(block.get("row_id_prefix") or "").strip()
    if not prefix:
        return None
    for column in block.get("columns") or []:
        if not isinstance(column, dict):
            continue
        label = str(column.get("label") or "").strip()
        if label in ("#", f"{prefix}#"):
            return column
    return None


def _repeats_fixed(row, fixed_rows: list[dict]) -> bool:
    """Whether a model row repeats a fixed first row (so it is dropped)."""
    if not isinstance(row, dict):
        return False
    row_values = {key: value for key, value in row.items() if not _is_empty(value)}
    for fixed in fixed_rows:
        fixed_values = {key: value for key, value in fixed.items() if not _is_empty(value)}
        if row_values == fixed_values:
            return True
    return False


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
    row_id_column = _row_id_column(table)
    fixed = [r for r in (table.get("fixed_first_rows") or []) if isinstance(r, dict)]
    if fixed:
        # Fixed first rows are always present, first, exactly once: a model row
        # that repeats one is dropped.
        rows = [r for r in rows if not _repeats_fixed(r, fixed)]
        rows = fixed + rows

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
            is_row_id = row_id_column is not None and column.get("key") == row_id_column.get("key")
            if is_row_id and not _value_present(value):
                # A column that only repeats the row's code-made id is filled by
                # code when the model left it blank.
                value = row_id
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
            rows.append(f"<tr{field_key_attr}><th>{_html.escape(str(label))}</th><td>{cell}</td></tr>")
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


#: What a section says when its only block is a visual that is turned off.
#: Fixed sentence, safe to show and to store.
VISUAL_OFF_REASON = (
    "This visual block is turned off in the template, so nothing was drawn for this section. "
    "Turn it on (or give it a kind), or write instructions for the section."
)


def visual_offer(block: dict, section: dict | None = None) -> dict:
    """Whether one visual block is meant, and the instruction the model gets for it.

    The one rule for every step — the schema (``template_generation._offered_blocks``),
    the example answer, ``validate_blocks``, ``render_blocks`` and the section that
    has nothing else to fill — so a block can never be hidden from the model and
    demanded of it at the same time.

    Returns ``{"offered": bool, "reason": str, "instruction": str}``. ``instruction``
    is the block's own ``prompt``, else the section's (a bare block on a section
    that says "Visual document" shows that visual). ``reason`` is the fixed
    sentence a section with nothing else to fill reports when the block is off.
    """
    block = block if isinstance(block, dict) else {}
    section = section if isinstance(section, dict) else {}
    own_prompt = str(block.get("prompt") or "").strip()
    stated_kind = str(block.get("kind") or "").strip().lower()
    section_prompt = str(section.get("prompt") or "").strip()
    instruction = own_prompt or section_prompt

    if block.get("enabled") is False and not stated_kind and not own_prompt:
        # The author said no, and the block says nothing about what it is for: it
        # is off. (`enabled: false` beside a kind or a prompt is the old
        # templates' stray flag — the block is named, so it is meant.)
        return {"offered": False, "reason": VISUAL_OFF_REASON, "instruction": instruction}
    if stated_kind or own_prompt or block.get("enabled") or section.get("allow_html"):
        # The block itself says what it is for, is turned on, or its section
        # allows html.
        return {"offered": True, "reason": "", "instruction": instruction}
    if section_prompt:
        # A bare visual block follows its section's own instructions: an author
        # who wrote "Visual document" and added the block wants the visual. This
        # holds for an `html` block and for a `mermaid`/`chart` block alike.
        return {"offered": True, "reason": "", "instruction": instruction}
    return {"offered": False, "reason": VISUAL_OFF_REASON, "instruction": instruction}


def is_visual_off(block: dict, section: dict | None = None) -> bool:
    """``True`` for a visual block the author did not mean (see ``visual_offer``)."""
    return (
        isinstance(block, dict)
        and block.get("type") in VISUAL_BLOCK_TYPES
        and not visual_offer(block, section)["offered"]
    )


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


def _render_html_block(block: dict, payload, *, project=None, user=None) -> str:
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

    ``project`` / ``user`` are passed on to ``render_visual_block`` for a document
    too large to inline that the shared storage step did not store (see
    ``template_generation.store_large_documents``).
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
    return render_visual_block(visual, project=project, user=user)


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


def _render_checks(problems) -> str:
    """The Checks strip's plain form: one line per problem, or "No flags."."""
    if not isinstance(problems, list) or not problems:
        return "<p>No flags.</p>"
    items = []
    for problem in problems:
        if isinstance(problem, dict):
            section = problem.get("section") or ""
            message = problem.get("message") or ""
        else:
            section, message = "", str(problem)
        prefix = f"{_html.escape(str(section))}: " if section else ""
        items.append(f"<li>{prefix}{_html.escape(str(message))}</li>")
    return "<ul>" + "".join(items) + "</ul>"


def _task_item(text: str) -> str:
    return (
        '<li data-type="taskItem" data-checked="false">'
        '<label><input type="checkbox"><span></span></label>'
        f"<div><p>{leaf(text)}</p></div></li>"
    )


def render_blocks(
    schema_blocks: list,
    data: dict,
    *,
    section: dict | None = None,
    errors: list | None = None,
    project=None,
    user=None,
) -> str:
    """Render a section's validated ``data`` against its ``blocks`` schema to HTML.

    ``data`` may be keyed by block index (``{"0": {...}, "1": {...}}``) or may
    already be a list of per-block payloads.

    ``section`` is the section the blocks belong to, when there is one: it is what
    decides whether a bare visual block is meant (``visual_offer``). ``project``
    and ``user`` are where an HTML document too large to inline is stored (the
    Vault) when it was not stored before rendering. A visual that cannot be drawn
    never stops the document: a ``VisualError`` — a document over the inline limit
    that nobody stored, a diagram the editor would refuse — is caught here, the
    reader gets the "a visual belongs here" text, and the reason is appended to
    ``errors`` when a list is passed, so the section can still be marked failed
    rather than silently done.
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
            # A blank fixed item (an old template's stray first row) would render
            # as an empty checkbox; skip it.
            fixed = [f for f in (block.get("fixed_items") or []) if isinstance(f, str) and f.strip()]
            all_items = fixed + items
            out.append('<ul data-type="taskList">' + "".join(_task_item(item) for item in all_items) + "</ul>")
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
            # A block the author did not mean draws nothing (one rule:
            # ``visual_offer``).
            if section is not None and is_visual_off(block, section):
                continue
            # The block's own caption/title covers output the editor would refuse.
            if isinstance(payload, dict) and block.get("title") and not payload.get("caption"):
                payload = {**payload, "title": block.get("title")}
            try:
                out.append(_render_html_block(block, payload, project=project, user=user))
            except VisualError as error:
                # A visual that cannot be drawn never stops the document: the
                # reader gets the "a visual belongs here" text (never the
                # source), and the caller is told why it could not be drawn, so
                # the section can still be marked failed rather than done.
                out.append(_render_visual_block(visual_kind_of_block(block), payload))
                if errors is not None:
                    errors.append(str(error))

        elif btype == "open_items":
            from plane.utils.template_coverage import render_coverage  # noqa: F401

            items = payload.get("rows") if isinstance(payload, dict) else []
            out.append(_render_open_items(items))
        elif btype == "checks":
            problems = payload.get("problems") if isinstance(payload, dict) else []
            out.append(_render_checks(problems))
        else:
            continue

    return "".join(out)


def render_section(section: dict, data: dict, *, project=None, user=None) -> tuple[str, list[str]]:
    """One section's HTML and the reasons any visual in it could not be drawn.

    The one way a caller turns a section's data into a document body, so a visual
    that cannot be drawn never escapes as an exception: the document is still
    written (with the "a visual belongs here" text where the visual would be), and
    a non-empty second value is what makes the section failed rather than done.

    ``project`` and ``user`` are where an HTML document too large to inline is
    stored (the Vault). The shared storage step (``template_generation.store_large_documents``)
    already stores one, so these are a safety net for a caller that did not.
    """
    blocks = [block for block in (section.get("blocks") or []) if isinstance(block, dict)]
    errors: list[str] = []
    html = render_blocks(blocks, data, section=section, errors=errors, project=project, user=user)
    return html, errors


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


# ---------------------------------------------------------------------------
# Normalising the model's answer into our layout
# ---------------------------------------------------------------------------
#
# A model returns *correct content in a slightly different layout*: the fields
# of a card nested under ``fields``, keys written as labels, table rows as plain
# lists, a bare ``{"blocks": [...]}`` instead of keys by position. The renderer
# reads exactly one layout, so the answer is converted to it here — once, before
# it is validated, stored or drawn. This is why ``_render_cards`` never guesses:
# by the time it runs, the data is in our layout.
#
# A value the model wrote must never vanish. Anything that cannot be placed (an
# unknown key, an ambiguous label, a row of the wrong width) is **reported**, so
# the caller can ask the model again, and is also **kept** in the stored data.

#: A card's own keys, never fields: the documented ``title`` and the ``name``
#: and ``label`` a model uses for it.
_CARD_META_KEYS = ("title", "name", "label")

#: The names a ``{key, value}`` field entry may use on each side.
_ENTRY_KEY_NAMES = ("key", "name", "label", "field")
_ENTRY_VALUE_NAMES = ("value", "text", "content")

_NOT_A_WRAPPER = "not a wrapper"


def _relaxed(text) -> str:
    """A key or label reduced to its letters and digits, for a relaxed match.

    Case, spaces, underscores, hyphens and punctuation are ignored, so
    "Who may call", "who_may_call" and "Who-may-call" are the same word.
    """
    return re.sub(r"[\W_]+", "", str(text or "").lower())


def _field_entries(block: dict) -> list[dict]:
    return [f for f in (block.get("fields") or []) if isinstance(f, dict) and (f.get("key") or f.get("label"))]


def _column_entries(block: dict) -> list[dict]:
    return [c for c in (block.get("columns") or []) if isinstance(c, dict) and (c.get("key") or c.get("label"))]


def _match_entry(key, entries: list[dict]) -> tuple[dict | None, bool]:
    """Match ``key`` to a declared field or column. Returns ``(entry, ambiguous)``.

    Order: exact key, exact label, then a relaxed comparison of key or label.
    An ambiguous relaxed match fits two or more distinct entries and is never
    guessed.
    """
    if not isinstance(key, str) or not key:
        return None, False
    for entry in entries:
        if entry.get("key") == key:
            return entry, False
    for entry in entries:
        if entry.get("label") == key:
            return entry, False
    relaxed = _relaxed(key)
    if not relaxed:
        return None, False
    fits = [entry for entry in entries if relaxed in (_relaxed(entry.get("key")), _relaxed(entry.get("label")))]
    if len({entry.get("key") or entry.get("label") for entry in fits}) > 1:
        return None, True
    return (fits[0], False) if fits else (None, False)


def _is_position(key, entries) -> bool:
    """Whether ``key`` names a block of this section (``"0"``, ``0``, …)."""
    index = int(key) if isinstance(key, str) and key.strip().isdigit() else key
    return isinstance(index, int) and 0 <= index < len(entries)


def _describe(value) -> str:
    """A short, quoted rendering of a value, for a message the model can act on."""
    text = str(value)
    return text if len(text) <= 80 else text[:77] + "…"


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _put(target: dict, key: str, value) -> None:
    """Place ``value`` at ``key`` without overwriting a filled value.

    An empty value never replaces a filled one; a filled value never replaces a
    different filled one (the first placement wins).
    """
    if key not in target or _is_empty(target[key]):
        target[key] = value


def _entry_value(entry: dict):
    """The value side of a ``{key, value}`` field entry, under any of its names."""
    for name in _ENTRY_VALUE_NAMES:
        if name in entry:
            return entry[name]
    return None


def _fields_wrapper(card: dict, block_fields: list[dict]) -> dict | list | str | None:
    """What a card's ``fields`` key is, if it is a wrapper at all.

    Returns the mapping or the ``{key, value}`` list to read fields from,
    :data:`_NOT_A_WRAPPER` when ``fields`` is a real field's value, or ``None``
    when the card has no ``fields`` key.

    ``fields`` is a *real field* of the Records block (``kind: table``), so it is
    only a wrapper when its contents name declared fields. A value that fits a
    declared ``fields`` field — a list of rows using its column keys — is left
    alone.
    """
    if "fields" not in card:
        return None
    value = card.get("fields")
    if isinstance(value, dict) and is_open(value):
        # A question is never a wrapper.
        return _NOT_A_WRAPPER
    declared, _ = _match_entry("fields", block_fields)

    if isinstance(value, dict):
        if not value:
            return _NOT_A_WRAPPER
        # A table field takes rows, never an object: an object is a wrapper,
        # unless it is that field's own row wrapper.
        if declared is not None and _unwrap_rows(value) is not value:
            return _NOT_A_WRAPPER
        return value

    if isinstance(value, list):
        if not value:
            return _NOT_A_WRAPPER
        looks_like_entries = all(
            isinstance(item, dict) and any(name in item for name in _ENTRY_KEY_NAMES) for item in value
        )
        if not looks_like_entries:
            return _NOT_A_WRAPPER
        if declared is not None:
            # A table field given as rows that use its column keys is its value.
            columns = _column_entries(declared)
            rows_using_columns = bool(columns) and all(
                isinstance(row, dict) and row and all(_match_entry(name, columns)[0] is not None for name in row)
                for row in value
            )
            if rows_using_columns:
                return _NOT_A_WRAPPER
        return value

    return _NOT_A_WRAPPER


def _normalise_rows(rows, columns: list[dict], where: str, leftover: list) -> list[dict]:
    """Table rows in our column keys: dicts by key or label, or plain lists.

    A plain list is a row only when it has one value per column; otherwise it is
    reported and not placed (a shifted row would read as wrong data).
    """
    placed: list[dict] = []
    for position, row in enumerate(rows if isinstance(rows, list) else []):
        at = f"{where}, row {position + 1}"
        if isinstance(row, dict):
            out: dict = {}
            for name, value in row.items():
                column, ambiguous = _match_entry(name, columns)
                if column is not None:
                    _put(out, column.get("key") or column.get("label"), value)
                elif ambiguous:
                    leftover.append(
                        f"{at}: column {_describe(name)} fits more than one column; use one of {_names(columns)}."
                    )
                else:
                    _put(out, name, value)
                    leftover.append(f"{at}: unknown column {_describe(name)} ({_describe(value)}).")
            placed.append(out)
        elif isinstance(row, list):
            if columns and len(row) == len(columns):
                placed.append({column.get("key") or column.get("label"): value for column, value in zip(columns, row)})
            else:
                leftover.append(
                    f"{at}: {len(row)} values but the table has {len(columns)} columns; "
                    "give a row as an object keyed by column."
                )
        else:
            leftover.append(f"{at}: {_describe(row)} is not a row.")
    return placed


def _names(entries: list[dict]) -> str:
    keys = [str(entry.get("key") or entry.get("label")) for entry in entries]
    return ", ".join(repr(key) for key in keys) or "no keys"


def _unwrap_rows(value):
    """A card table field given as ``{"rows": [...]}`` (its bare list is the value)."""
    if isinstance(value, dict) and not is_open(value) and isinstance(value.get("rows"), list):
        return value["rows"]
    return value


def _normalise_cell(value, field: dict, where: str, leftover: list):
    """One card field's value in the shape its ``kind`` declares."""
    if is_open(value):
        return value
    kind = field.get("kind", "text")
    if kind == "table":
        value = _unwrap_rows(value)
        if isinstance(value, list):
            return _normalise_rows(value, _column_entries(field), where, leftover)
        return value
    if kind == "list":
        if isinstance(value, list):
            return value
        # A question belongs to one item of the list, not to the field.
        return [] if _is_empty(value) else [value]
    return value


def _normalise_card(card, block: dict, index: int, leftover: list) -> dict:
    """One card in our layout: ``{"title": ..., "<fieldkey>": value, ...}``.

    Every key of the model's card is placed once; unknown keys are kept and
    reported. Fields may sit on the card itself or inside a ``fields`` wrapper
    (an object, or a list of ``{key, value}`` entries).
    """
    block_fields = _field_entries(block)
    title_label = str(block.get("title_label") or "")
    where = f"Card {block.get('id_prefix', 'R')}{index + 1}"

    if not isinstance(card, dict):
        leftover.append(f"{where}: {_describe(card)} is not a card.")
        return {}

    # A local copy: normalising rewrites this card's values, never the input.
    card = dict(card)
    out: dict = {}
    placed: set[str] = set()

    # A card's table field may be given as ``{"rows": [...]}``: take its rows
    # before matching, so the field's contents (not its wrapper) are read.
    for name, value in card.items():
        field, _ = _match_entry(name, block_fields)
        if field is not None and field.get("kind") == "table":
            card[name] = _unwrap_rows(value)

    def place(name, value) -> None:
        field, ambiguous = _match_entry(name, block_fields)
        if field is not None:
            _put(out, field.get("key") or field.get("label"), _normalise_cell(value, field, where, leftover))
        elif ambiguous:
            # Reported and kept, never guessed into one of the candidate fields.
            _put(out, name, value)
            leftover.append(f"{where}: {_describe(name)} fits more than one field; use one of {_names(block_fields)}.")
        else:
            _put(out, name, value)
            if name not in _CARD_META_KEYS and name != title_label:
                leftover.append(f"{where}: unknown field {_describe(name)} ({_describe(value)}).")
        placed.add(name)

    # The title: ``title`` first, then the block's ``title_label``, then ``name``
    # (which a Records card often uses for its record's name).
    for name in ("title", title_label, "name"):
        if name and name in card and name not in placed:
            if not _is_empty(card[name]):
                out.setdefault("title", card[name])
            placed.add(name)

    wrapper = _fields_wrapper(card, block_fields)
    if isinstance(wrapper, dict):
        # Keys the block does not declare stay in a ``fields`` object, exactly
        # as the model wrote them (``place`` reports each one).
        unplaced: dict = {}
        for name, value in wrapper.items():
            field, ambiguous = _match_entry(name, block_fields)
            if field is None and not ambiguous:
                unplaced[name] = value
            place(name, value)
        placed.add("fields")
        if unplaced:
            out["fields"] = unplaced
    elif isinstance(wrapper, list):
        # Entries name declared fields, so the list was a wrapper, not data.
        for entry in wrapper:
            name = next((entry.get(n) for n in _ENTRY_KEY_NAMES if entry.get(n)), None)
            place(name, _entry_value(entry))
        placed.add("fields")

    for name, value in card.items():
        if name not in placed and not (name == "fields" and isinstance(wrapper, (dict, list))):
            place(name, value)

    # Keep anything a placement did not carry over, unchanged: an unknown key,
    # an ambiguous one, or a wrapper ``fields`` holding such keys. A key that
    # named a declared field is in ``out`` under that field's key already.
    for name, value in card.items():
        if name in out or (name in placed and _match_entry(name, block_fields)[0] is not None):
            continue
        if name == "fields" and isinstance(wrapper, (dict, list)):
            continue
        if name in _CARD_META_KEYS or name == title_label:
            continue
        out[name] = value
    return out


def _normalise_cards(block: dict, payload, leftover: list):
    """A cards block's payload: ``{"cards": [...]}``, a bare list, or one card."""
    if isinstance(payload, list):
        cards = payload
        rest: dict = {}
    elif isinstance(payload, dict) and isinstance(payload.get("cards"), list):
        cards = payload["cards"]
        rest = dict(payload)
    elif isinstance(payload, dict) and not is_open(payload):
        cards = [payload]
        rest = {}
    else:
        return payload
    rest["cards"] = [_normalise_card(card, block, index, leftover) for index, card in enumerate(cards)]
    return rest


def _normalise_table(block: dict, payload, leftover: list):
    """A table block's payload: ``{"rows": [...]}`` or a bare list of rows."""
    columns = _column_entries(block)
    if isinstance(payload, list):
        rows = payload
        rest: dict = {}
    elif isinstance(payload, dict):
        rows = payload.get("rows")
        rest = dict(payload)
        if not isinstance(rows, list):
            return payload
    else:
        return payload
    rest["rows"] = _normalise_rows(rows, columns, "Table", leftover)
    return rest


def _normalise_payload(block: dict, payload, leftover: list):
    """One block's payload, in our layout."""
    btype = block.get("type")
    if btype == "cards":
        return _normalise_cards(block, payload, leftover)
    if btype == "table":
        return _normalise_table(block, payload, leftover)
    if btype in ("list", "checklist") and isinstance(payload, list):
        return {"items": payload}
    if btype == "prose" and isinstance(payload, list):
        return {"paragraphs": payload}
    return payload


def normalize_blocks_data(blocks: list, data, section: dict | None = None) -> tuple[dict, list[str]]:
    """Convert a model's answer to our layout. Returns ``(data, leftover)``.

    ``data`` is always ``{"<block index>": payload}`` keyed like the schema, and
    the input is never changed. ``section`` is the section the blocks belong to,
    when known: a visual block the author did not mean is never placed, because it
    was never sent (``visual_offer``). What is converted, in every case a real model
    was seen producing (the layouts named here are the ones OWNIT-132 produced):

    * ``{"blocks": [...]}`` is unwrapped to keys by position, and a bare list is
      keyed the same way;
    * a cards, table or list block accepts a bare list as its value;
    * a card's ``fields`` may be an object or a list of ``{key, value}`` entries
      — unless ``fields`` is a real field of the block (Records), in which case
      its own value is left alone;
    * a card's title may arrive as ``title``, as the block's ``title_label``, or
      as ``name``;
    * names match a declared key, then its label, then a relaxed form of
      either; an ambiguous relaxed match is reported, never guessed;
    * a table row may be a plain list with one value per column, and a card's
      table field may be given as ``{"rows": [...]}``;
    * ``{"open": ...}`` values are kept as they are, everywhere.

    ``leftover`` names everything that could not be placed, so the caller can
    ask the model again; those values are still kept in the returned data.
    """
    entries = [block if isinstance(block, dict) else {} for block in (blocks if isinstance(blocks, list) else [])]
    leftover: list[str] = []

    if isinstance(data, dict) and isinstance(data.get("blocks"), list):
        nested = data["blocks"]
        data = {str(position): payload for position, payload in enumerate(nested)}
        leftover.append('Answer wrapped in "blocks"; return one entry per block index instead.')
    elif isinstance(data, list):
        data = {str(position): payload for position, payload in enumerate(data)}
    elif isinstance(data, dict):
        data = dict(data)
    else:
        data = {}

    if len(entries) == 1 and not any(_is_position(key, entries) for key in data):
        # A one-block section may be answered with that block's value alone:
        # ``{"cards": [...]}``, a bare list, or one object with no wrapper.
        block = entries[0]
        if block.get("type") in ("cards", "table", "list", "checklist", "prose"):
            # Not reported: with one block there is nothing to be ambiguous
            # about, and the section's only block takes what it is given.
            return {"0": _normalise_payload(block, data, leftover)}, leftover

    out: dict = {}
    for position, payload in data.items():
        if not _is_position(position, entries):
            out[str(position)] = payload
            leftover.append(f'Answer keyed "{position}" does not name a block of this section.')
            continue
        index = int(position) if isinstance(position, str) else position
        if section is not None and is_visual_off(entries[index], section):
            # Never sent, so an answer to it is not the section's data.
            continue
        out[str(index)] = _normalise_payload(entries[index], payload, leftover)
    return out, leftover


def _structural_errors(schema_blocks: list, data: dict, section: dict | None = None) -> list[str]:
    """Errors that mean the data is not usable at all (wrong shape), not just blank.

    These are the checks that decide ``failed`` vs ``partial``: a missing block, a
    payload of the wrong type, or a list where a list is required. A blank value
    inside a correctly-shaped payload is *not* structural. A visual block the
    author did not mean is not required (``visual_offer``).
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
        if section is not None and is_visual_off(block, section):
            # A block the author did not mean is never sent, so it is never
            # required either — otherwise the model is asked for an answer to
            # something it was never shown (template fill 5/9).
            continue
        payload = payload_for(index)
        if payload is None:
            errors.append(f"Block {index + 1} ({block.get('type')}) is missing output.")
            continue
        if block.get("type") in VISUAL_BLOCK_TYPES:
            if not isinstance(payload, dict):
                errors.append(
                    f"Block {index + 1} ({block.get('type')}) must be an object — "
                    + VISUAL_OUTPUT_HINTS.get(visual_kind_of_block(block), "")
                )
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
            if not isinstance(payload.get("items"), list):
                errors.append(f"Block {index + 1} (checklist) needs items as a list.")
        elif btype == "table":
            if not isinstance(payload.get("rows"), list):
                errors.append(f"Block {index + 1} (table) needs rows as a list.")
        elif btype == "cards":
            if not isinstance(payload.get("cards"), list):
                errors.append(f"Block {index + 1} (cards) needs cards as a list.")
    return errors


def _validate_table(block: dict, payload: dict, index: int, errors: list[str]) -> None:
    """Blank-value checks for one table block's payload."""
    columns = _column_entries(block)
    rows = payload.get("rows") if isinstance(payload.get("rows"), list) else []
    row_id_prefix = block.get("row_id_prefix")
    row_id_column = _row_id_column(block)

    min_rows = block.get("min_rows")
    if isinstance(min_rows, int) and len(rows) < min_rows:
        errors.append(f"Block {index + 1} (table) has fewer rows than min_rows {min_rows}.")

    for row_index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        row_id = f"{row_id_prefix}{row_index + 1}" if row_id_prefix else f"row {row_index + 1}"
        for column in columns:
            key = column.get("key")
            label = column.get("label") or key or ""
            if column.get("optional"):
                continue
            if row_id_column is not None and key == row_id_column.get("key"):
                continue
            if not _value_present(row.get(key)):
                errors.append(
                    f'Row {row_id} is missing "{key}" ({label}). Write a value, or {{"open": "your question"}}.'
                )


def _validate_cards(block: dict, payload: dict, index: int, errors: list[str]) -> None:
    """Blank-value checks for one cards block's payload."""
    cards = payload.get("cards") if isinstance(payload.get("cards"), list) else []
    id_prefix = block.get("id_prefix", "R")
    title_label = block.get("title_label", "Name")
    fields = _field_entries(block)

    minimum = block.get("min_cards") or block.get("min_items") or 1
    if isinstance(minimum, int) and len(cards) < minimum:
        errors.append(f"Block {index + 1} (cards) needs at least {minimum} card(s); it has {len(cards)}.")

    for card_index, card in enumerate(cards):
        if not isinstance(card, dict):
            continue
        card_id = f"{id_prefix}{card_index + 1}"
        title = card.get("title") or card.get(title_label) or ""
        if not _value_present(title):
            errors.append(f"Card {card_id} is missing a title. Write a name for it.")
            continue
        for field in fields:
            key = field.get("key")
            label = field.get("label") or key or ""
            if field.get("optional"):
                continue
            value = card.get(key)
            if not _value_present(value):
                errors.append(
                    f'Card {card_id} ("{title}") is missing "{key}" ({label}). '
                    'Write a value, or {"open": "your question"}.'
                )
                continue
            min_items = field.get("min_items")
            if (
                isinstance(min_items, int)
                and field.get("kind") == "list"
                and isinstance(value, list)
                and len(value) < min_items
            ):
                errors.append(f'Card {card_id} ("{title}") field "{key}" ({label}) needs at least {min_items} item(s).')


def validate_blocks(schema_blocks: list, data: dict, section: dict | None = None) -> list[str]:
    """Return human-oriented validation errors against the schema (no ref rules).

    Code-built blocks are skipped: expecting model output for them would fail a
    section on a block the model was never told to write. So is a visual block the
    author did not mean (``visual_offer``): it is never sent, so it is never
    required. A blank required value is an error; a value counts as present when
    it is non-blank text, a non-empty list, a non-empty table, or an open question
    with a non-blank question.
    """
    errors = _structural_errors(schema_blocks, data, section)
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
            continue
        if block.get("type") in VISUAL_BLOCK_TYPES:
            # A visual's output is checked by the one validator that matters — the
            # editor's payload builder — so a malformed diagram, a chart with no
            # points or an empty document is rejected with its own message.
            if not isinstance(payload, dict):
                continue
            try:
                build_visual_payload(visual_kind_of_block(block), payload)
            except Exception as error:  # noqa: BLE001 — the message is what the model gets
                errors.append(f"Block {index + 1} ({block.get('type')}): {error}")
            continue
        if not isinstance(payload, dict):
            continue
        btype = block.get("type")
        if btype == "prose":
            exact = block.get("exact_lines")
            paragraphs = payload.get("paragraphs") if isinstance(payload.get("paragraphs"), list) else []
            if isinstance(exact, int) and len(paragraphs) != exact:
                errors.append(
                    f"Block {index + 1} (prose) needs exactly {exact} paragraphs (exact_lines); "
                    f"it has {len(paragraphs)}."
                )
        elif btype == "list":
            min_items = block.get("min_items")
            items = payload.get("items") if isinstance(payload.get("items"), list) else []
            if isinstance(min_items, int) and len(items) < min_items:
                errors.append(f"Block {index + 1} (list) has fewer items than min_items {min_items}.")
        elif btype == "checklist":
            # fixed_items are added by code; the model's items are extras and may be empty.
            continue
        elif btype == "table":
            _validate_table(block, payload, index, errors)
        elif btype == "cards":
            _validate_cards(block, payload, index, errors)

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
                errors = validate_blocks([block], {"0": data.get(str(index))})
                for error in errors:
                    problems.append({"section": heading_label, "message": error})

    return problems

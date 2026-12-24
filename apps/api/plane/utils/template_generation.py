# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Structured template generation.

One section at a time, in template order. Each model call receives the template
``rules``, the section ``prompt`` (the author's own instructions for that
section), the section's block schema — each block tagged with its original
position — a concrete example of the JSON answer, the source, and the
*structured data* of the sections already generated (not their HTML), so later
sections can agree with earlier ones. The model returns typed JSON that is
validated against the block schema and retried with the exact errors on failure.

The schema lists only the blocks the model fills; ``coverage``, ``relations``,
``open_items`` and ``checks`` are built by our code, so they are left out of the
schema and example but keep their positions. The answer is keyed by the block's
*original* index (``"0"``, ``"2"``, …), never by a running count of the sent
blocks, so a section like ``[table, coverage, table]`` answers ``"0"`` and
``"2"``.

``source: collected`` sections are built by code at the end (see
``collected_open_items``); the model never fills them.
"""

from __future__ import annotations

import json
import re

from openai import OpenAI

from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.exception_logger import log_exception
from plane.utils.markdown_free_text import markdown_to_editor_html
from plane.utils.template_blocks import (
    VISUAL_BLOCK_TYPES,
    _structural_errors,
    collect_open_items_across,
    normalize_blocks_data,
    parse_model_json,
    render_blocks,
    validate_blocks,
)

MAX_SOURCE_CHARS = 60_000
MAX_RETRIES = 2
#: The previous answer is sent back on a retry so the model can correct it; a
#: visual document can be far longer than a model needs to see, so the copy is
#: shortened past this many characters (and the model is told it was).
MAX_ANSWER_CHARS = 20_000


def _client(provider: ResolvedAIProvider) -> OpenAI:
    return OpenAI(api_key=provider.api_key, base_url=provider.base_url, timeout=180)


#: What the model must return for each visual kind, in the words it is sent.
#: The shapes are the editor's own payloads (see THE VISUAL BLOCK CONTRACT in
#: ``template_blocks``), so what the model writes is what the frame draws.
VISUAL_OUTPUT_SHAPES = {
    "mermaid": (
        '{"diagram": "<mermaid source>"} — one complete Mermaid definition, starting with its '
        'keyword ("flowchart TD", "sequenceDiagram", …). No fences, no prose around it.'
    ),
    "chart": (
        '{"kind": "bar" | "line" | "pie" | "burndown", "title": "…", '
        '"metricLabel": "…", "points": [{"key": "…", "name": "…", "value": 0}], '
        '"comparison"?: {"label": "…", "points": [...]}, "summary"?: {"total": 0, "completed": 0, '
        '"remaining": 0}} — one chart spec, the same shape the app draws in a chat.'
    ),
    "html": (
        '{"html": "<!doctype html> …</html>"} — a COMPLETE, self-contained HTML document: start it '
        "with <!doctype html>, put its styles in its own <style> element and its behaviour in its "
        "own <script> element, and implement any navigation between its views in-frame (show and "
        "hide its own sections). It runs in an isolated frame: no imports from the page, no "
        "external scripts or stylesheets, no images from the network. Never a fragment, never a "
        "code fence, never Markdown."
    ),
}


def _visual_block_for_model(block: dict) -> dict:
    """The block as the model sees it: its shape plus what to put in it."""
    from plane.utils.template_blocks import VISUAL_KINDS, visual_kind_of_block

    kind = visual_kind_of_block(block)
    described = {"type": block.get("type"), "kind": kind}
    for field in ("title", "prompt", "caption"):
        value = str(block.get(field) or "").strip()
        if value:
            described[field] = value
    if kind == "html":
        described["allow_scripts"] = True if block.get("allow_scripts") is None else bool(block.get("allow_scripts"))
        described["allow_api"] = bool(block.get("allow_api"))
    described["return"] = VISUAL_OUTPUT_SHAPES[kind if kind in VISUAL_KINDS else "html"]
    return described


def _offered_blocks(section: dict) -> list[dict]:
    """The blocks the model fills, each tagged with its original position.

    Only the blocks the model writes are listed; ``coverage``, ``relations``,
    ``open_items`` and ``checks`` are filled by our code and are left out — but
    each listed block keeps its *original* ``index``, so the answer's keys line
    up with the schema positions the validation and renderer use.

    An ``html`` block authored without a ``kind`` or a ``prompt`` is off by
    default: unless the template marks the block ``enabled`` (or the section sets
    ``allow_html``), it is dropped, so the model is never invited to write HTML
    for a document that did not ask for it. A block that names its ``kind`` or
    says what the visual must show is meant — its author added it — so it is
    always offered, with the kind, the prompt and the exact output shape.
    """
    from plane.utils.template_blocks import is_code_built

    offered = []
    for index, block in enumerate(section.get("blocks") or []):
        if not isinstance(block, dict):
            continue
        if block.get("type") in VISUAL_BLOCK_TYPES:
            stated = str(block.get("kind") or "").strip() or str(block.get("prompt") or "").strip()
            if not (stated or block.get("enabled") or section.get("allow_html")):
                continue
            offered.append({"index": str(index), **_visual_block_for_model(block)})
            continue
        # Code-built blocks are filled from refs or the rest of the document,
        # so the model is never asked for them.
        if is_code_built(block):
            continue
        offered.append({"index": str(index), **block})
    return offered


def _schema_for_model(section: dict) -> str:
    """The offered blocks as JSON, each with its original ``index``."""
    return json.dumps(_offered_blocks(section), indent=2, ensure_ascii=False)


def _placeholder(text: str) -> str:
    """A placeholder the model cannot mistake for real content."""
    label = str(text or "").strip() or "…"
    return f"<{label}>"


def _card_example(block: dict) -> dict:
    """One example card with each field's *key* directly on the card.

    A ``text`` field is a string, a ``list`` field a list of strings, and a
    ``table`` field a list of row objects using that field's own column keys.
    The example never nests a value under ``fields`` and never uses the label as
    the key.
    """
    card: dict = {"title": _placeholder(block.get("title_label") or "Card title")}
    for field in block.get("fields") or []:
        if not isinstance(field, dict):
            continue
        key = field.get("key")
        if not key:
            continue
        kind = field.get("kind", "text")
        if kind == "list":
            card[key] = [_placeholder(field.get("label") or key)]
        elif kind == "table":
            card[key] = [
                {
                    column.get("key"): _placeholder(column.get("label") or column.get("key"))
                    for column in field.get("columns") or []
                    if isinstance(column, dict) and column.get("key")
                }
            ]
        else:
            card[key] = _placeholder(field.get("label") or key)
    return card


def _block_example(block: dict) -> dict:
    """The example answer for one block, in the renderer's own shape."""
    from plane.utils.template_blocks import visual_kind_of_block

    btype = block.get("type")
    if btype == "prose":
        return {"paragraphs": [_placeholder("First paragraph")]}
    if btype in ("list", "checklist"):
        # A checklist's ``fixed_items`` are added by our code; the model never
        # repeats them, so the example holds only the extra items.
        return {"items": [_placeholder("First item")]}
    if btype == "table":
        row = {
            column.get("key"): _placeholder(column.get("label") or column.get("key"))
            for column in block.get("columns") or []
            if isinstance(column, dict) and column.get("key")
        }
        return {"rows": [row]}
    if btype == "cards":
        return {"cards": [_card_example(block)]}
    if btype in VISUAL_BLOCK_TYPES:
        kind = visual_kind_of_block(block)
        return {
            "mermaid": {"diagram": "<mermaid source>"},
            "chart": {
                "kind": "bar",
                "title": "<chart title>",
                "metricLabel": "<metric>",
                "points": [{"key": "<key>", "name": "<name>", "value": 0}],
            },
            "html": {"html": "<!doctype html> … </html>"},
        }[kind if kind in VISUAL_OUTPUT_SHAPES else "html"]
    return {}


def example_answers(blocks: list) -> dict:
    """A concrete example of the JSON answer for a section's blocks.

    ``blocks`` may be the section's full block list (as stored) or the offered
    list from ``_offered_blocks``; each block is keyed by its *original*
    position (``"0"``, ``"2"``, …), matching the indices the model is sent and
    the positions ``validate_blocks`` and ``render_blocks`` read. An offered
    block carries its ``index``; a raw block takes its position in the list.
    Values use the section's real field, column and card keys, with
    ``<angle-bracket>`` placeholders that cannot be read as content. Code-built
    blocks are skipped, exactly as the schema skips them.
    """
    from plane.utils.template_blocks import is_code_built

    def _position(index: int, block: dict) -> str:
        return str(block.get("index", index)) if "index" in block else str(index)

    example: dict = {}
    for index, block in enumerate(blocks or []):
        if not isinstance(block, dict):
            continue
        # Offered blocks are already filtered; a raw list still has code-built
        # blocks in it, which the model never answers.
        if is_code_built(block):
            continue
        example[_position(index, block)] = _block_example(block)
    return example


def _modifier_notes(offered: list[dict]) -> str:
    """Spell out each block's limits and fixed items in words.

    A block may carry ``min_rows``, ``min_items``, ``exact_lines`` and
    ``fixed_items``; the schema shows them as raw fields, so the model is told in
    plain words what they ask for. ``fixed_items`` are added by our code, so the
    model must not repeat them.
    """
    notes: list[str] = []
    for block in offered:
        index = block.get("index")
        btype = block.get("type")
        where = f"Block {index} ({btype})"
        if isinstance(block.get("min_rows"), int):
            notes.append(f"- {where}: write at least {block['min_rows']} rows (min_rows).")
        if isinstance(block.get("min_items"), int):
            notes.append(f"- {where}: write at least {block['min_items']} items (min_items).")
        if isinstance(block.get("min_cards"), int):
            notes.append(f"- {where}: write at least {block['min_cards']} cards (min_cards).")
        if isinstance(block.get("exact_lines"), int):
            notes.append(f"- {where}: write exactly {block['exact_lines']} (exact_lines).")
        fixed = [f for f in (block.get("fixed_items") or []) if isinstance(f, str)]
        if fixed:
            notes.append(
                f"- {where}: do not repeat these fixed items ({'; '.join(fixed)}) — our code adds "
                "them for you (fixed_items). Write only the extra items."
            )
        first_rows = [r for r in (block.get("fixed_first_rows") or []) if isinstance(r, dict)]
        if first_rows:
            notes.append(
                f"- {where}: these rows are already present ({len(first_rows)} fixed_first_rows) — "
                "our code puts them first for you. Do not repeat them; write only the extra rows."
            )
    return "\n".join(notes)


def _answer_rules_text() -> str:
    """The one shape every answer takes, regardless of the author's wording."""
    return (
        "How to answer: the instructions above decide the CONTENT of this section — what it "
        "says, which facts belong in it. They never decide the FORMAT. Whatever the "
        "instructions describe (a table, a checklist, a list), the answer format is always the "
        "JSON described here. Put each field directly on the card under its key — never inside "
        "`fields`, and never use the label as the key. Every field and every column must be "
        'present. Any single value may be {"open": "question"} instead of content.\n'
    )


def build_messages(rules: str, section: dict, source: str, earlier: dict | None) -> list[dict]:
    """The exact messages for one typed section generation."""
    heading = section.get("heading") or section.get("key") or "Section"
    offered = _offered_blocks(section)
    schema_json = json.dumps(offered, indent=2, ensure_ascii=False)
    example_json = json.dumps(example_answers(offered), indent=2, ensure_ascii=False)
    keys = [block.get("index") for block in offered]

    system = (
        "You write ONE section of a design document. Return ONLY JSON that matches the "
        "section's schema. Do not write Markdown headings, prose, or explanations outside "
        "the JSON. Any fact you are unsure about must be an open marker: "
        '{"open": "your question"} instead of inventing.\n'
        f"Section: {heading}\n"
    )
    prompt = str(section.get("prompt") or "").strip()
    if prompt:
        system += f"\nInstructions for this section:\n{prompt}\n"
    system += _answer_rules_text()
    system += f"\nSchema (the blocks to fill, each with its original `index`):\n{schema_json}\n"
    system += (
        f"\nExample answer (copy this shape, with the real content — the placeholders in "
        f"<angle brackets> are not content):\n{example_json}\n"
    )

    declared = section.get("blocks") or []
    if any(isinstance(block, dict) and block.get("type") in VISUAL_BLOCK_TYPES for block in declared):
        # A visual's value carries an exact shape; a bare string is not one. Say
        # all three shapes once, explicitly, so the model never guesses (and
        # never wraps a document in a code fence).
        system += (
            "\nVisual blocks in the schema declare `kind` and `return`. Return the value in "
            "exactly that shape — an object, never a bare string, never a code fence:\n"
            + "".join(f"- {kind}: {shape}\n" for kind, shape in VISUAL_OUTPUT_SHAPES.items())
            + "Follow the block's `prompt` for what the visual must show, and take every fact in "
            "it from the source document.\n"
        )
    notes = _modifier_notes(offered)
    if notes:
        system += f"\nLimits for these blocks:\n{notes}\n"
    if rules:
        system += f"\nTemplate rules (apply to this section too):\n{rules}\n"

    expected = ", ".join(f'"{key}"' for key in keys) if keys else ""
    user = f"Source document:\n{source}\n"
    if earlier:
        user += (
            "\nSections already written (as structured JSON — you MUST reference these "
            "exactly, never rename or renumber them):\n" + json.dumps(earlier, ensure_ascii=False, default=str) + "\n"
        )
    user += (
        f"Return a JSON object whose keys are exactly {expected} — one entry per block sent "
        "above, keyed by that block's `index`."
        if expected
        else "Return a JSON object (no blocks were left for you to fill)."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _raw_completion(client: OpenAI, model: str, messages: list[dict]) -> str:
    try:
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
            response_format={"type": "json_object"},
        )
    except Exception:
        # Weak/local providers may not accept response_format; retry without it.
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
        )
    return completion.choices[0].message.content or ""


def _shorten_answer(raw: str) -> str:
    """The previous answer as an assistant message, shortened if it is very long."""
    text = str(raw or "")
    if len(text) <= MAX_ANSWER_CHARS:
        return text
    return (
        text[:MAX_ANSWER_CHARS]
        + f"\n… (answer truncated to {MAX_ANSWER_CHARS} characters; the rest was unchanged)"
    )


def _retry_prompt(errors: list[str]) -> str:
    """The user message that asks the model to correct its previous answer."""
    shown = errors[:20]
    suffix = f"\n… and {len(errors) - 20} more errors." if len(errors) > 20 else ""
    return (
        "Validation failed:\n"
        + "\n".join(shown)
        + suffix
        + "\nReturn the whole corrected section as JSON, keeping the parts that were already right."
    )


def generate_section(
    provider: ResolvedAIProvider,
    section: dict,
    source: str,
    earlier: dict | None = None,
) -> dict:
    """Generate and validate ONE section.

    Returns ``{"data", "error", "attempts", "status"}`` where ``status`` is
    ``"done"`` (no errors), ``"partial"`` (usable data with remaining errors) or
    ``"failed"`` (no usable data). ``data``, ``error`` and ``attempts`` keep their
    existing meaning for callers that predate ``status``.
    """
    client = _client(provider)
    base_messages = build_messages(section.get("rules") or "", section or {}, source or "", earlier)
    blocks = (section or {}).get("blocks") or []

    last_errors: list[str] = []
    last_answer: str | None = None
    best: tuple[int, dict, list[str]] | None = None  # (error count, data, errors)

    for attempt in range(1, MAX_RETRIES + 2):
        messages = list(base_messages)
        if last_errors:
            # Send the previous answer back as an assistant message, then the exact
            # rejection, so the model corrects what it wrote rather than starting over.
            messages.append({"role": "assistant", "content": _shorten_answer(last_answer or "")})
            messages.append({"role": "user", "content": _retry_prompt(last_errors)})

        raw = _raw_completion(client, provider.model, messages)
        data = parse_model_json(raw)
        if isinstance(data, (dict, list)):
            # The model's answer is converted to our layout BEFORE it is checked,
            # so a correct answer in a slightly different layout (fields nested
            # under `fields`, keys written as labels, rows as plain lists, a bare
            # `{"blocks": [...]}`) is kept rather than drawn blank. What could not
            # be placed is named, so the model can correct it.
            data, leftover = normalize_blocks_data(blocks, data)
            errors = [f"Could not place {item}" for item in leftover] + validate_blocks(blocks, data)
            if not errors:
                return {"data": data, "error": None, "attempts": attempt, "status": "done"}
            last_errors = errors
            last_answer = raw
            # A usable answer (right shape, some blank values) is kept as the best
            # attempt; a structurally wrong one is not usable at all.
            if not _structural_errors(blocks, data):
                if best is None or len(errors) < best[0]:
                    best = (len(errors), data, errors)
        else:
            last_errors = [f"Expected a JSON object, got {type(data).__name__}"]
            last_answer = raw

    if best is not None:
        return {"data": best[1], "error": best[2], "attempts": MAX_RETRIES + 1, "status": "partial"}
    return {
        "data": None,
        "error": last_errors or ["No valid output"],
        "attempts": MAX_RETRIES + 1,
        "status": "failed",
    }


def build_free_text_messages(rules: str, section: dict, source: str, earlier: dict | None) -> list[dict]:
    """Messages for a section with no typed blocks: the model writes Markdown."""
    heading = section.get("heading") or section.get("key") or "Section"
    system = (
        f"You write ONE section of a design document: {heading}.\n"
        "Answer in plain Markdown only: no preamble, no wrapping code fence, and do not repeat "
        "the section heading. Use GFM tables for tabular facts, and '- [ ]' for checklists. "
        "Never invent a decision, tool, name or number; if the source does not settle something, "
        'write it as a list item beginning "OPEN: " followed by the question.'
    )
    if rules:
        system += f"\n\nTemplate rules (apply here too):\n{rules}"
    if section.get("prompt"):
        system += f"\n\nInstructions for this section:\n{section['prompt']}"

    user = f"Source document:\n{source}\n"
    if earlier:
        user += "\nSections already written (structured). Use the same names and ids exactly:\n" + json.dumps(
            earlier, ensure_ascii=False, default=str
        )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def generate_free_text(
    provider: ResolvedAIProvider,
    section: dict,
    source: str,
    earlier: dict | None = None,
) -> dict:
    """Generate one free-text section. Returns {"markdown", "error"}."""
    client = _client(provider)
    messages = build_free_text_messages(section.get("rules") or "", section or {}, source or "", earlier)
    try:
        completion = client.chat.completions.create(model=provider.model, messages=messages)
        content = completion.choices[0].message.content or ""
    except Exception as e:  # provider failure is per-section, never fatal to the batch
        log_exception(e)
        return {"markdown": None, "error": f"Generation failed: {e.__class__.__name__}"}

    markdown = content.strip()
    # Strip an accidental wrapping fence around the whole answer.
    if markdown.startswith("```") and markdown.endswith("```") and markdown.count("```") == 2:
        markdown = re.sub(r"^```[\w+-]*\n?", "", markdown)
        markdown = re.sub(r"\n?```$", "", markdown).strip()
    if not markdown:
        return {"markdown": None, "error": "The model returned an empty section."}
    return {"markdown": markdown, "error": None}


def _attach_relations(blocks: list[dict], data: dict, self_name: str = "") -> dict:
    """Build a relations diagram from a needs/gives table, by code.

    The table names other modules; this turns those names into nodes and the
    direction of each row into an edge. The model never draws the diagram.
    """
    out = dict(data)
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") != "relations":
            continue
        source_key = str(block.get("source_block", 0))
        source_payload = out.get(source_key)
        needs_field = block.get("needs_column", "from")
        gives_field = block.get("gives_column", "to")
        what_field = block.get("what_column", "what")
        self_label = block.get("self") or self_name or "This module"

        nodes: list[dict] = [{"id": self_label, "label": self_label}]
        edges: list[dict] = []
        seen = {self_label}

        def add_node(label: str) -> None:
            if label and label not in seen:
                seen.add(label)
                nodes.append({"id": label, "label": label})

        rows = source_payload.get("rows") if isinstance(source_payload, dict) else None
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            # A row that names the module we need from is an incoming edge.
            need_from = row.get(needs_field)
            # A module cannot need something from itself: that would draw a loop.
            if isinstance(need_from, str) and need_from.strip() and need_from.strip() != self_label:
                add_node(need_from.strip())
                edges.append(
                    {
                        "from": need_from.strip(),
                        "to": self_label,
                        "label": str(row.get(what_field) or "needs"),
                    }
                )
            # A row that names the module we give to is an outgoing edge.
            give_to = row.get(gives_field)
            if isinstance(give_to, str) and give_to.strip() and give_to.strip() != self_label:
                add_node(give_to.strip())
                edges.append(
                    {
                        "from": self_label,
                        "to": give_to.strip(),
                        "label": str(row.get(what_field) or "gives"),
                    }
                )

        out[str(index)] = {"kind": "relations", "nodes": nodes, "edges": edges}
    return out


def _attach_coverage(blocks: list[dict], data: dict) -> dict:
    """Fill each coverage block from the ref column of a sibling table.

    A coverage block declares ``from_column`` (the column whose values are rows)
    and ``to_column`` (the column whose values are columns); the pairs come from
    rows that carry both, which is exactly how a Test row names a request.
    """
    from plane.utils.template_coverage import build_coverage

    out = dict(data)
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") != "coverage":
            continue
        source_key = str(block.get("source_block", 0))
        source_payload = out.get(source_key)
        rows_field = block.get("from_column")
        columns_field = block.get("to_column")
        if not isinstance(source_payload, dict) or not rows_field or not columns_field:
            out[str(index)] = {
                "kind": "coverage",
                "rows": [],
                "columns": [],
                "filled": [],
                "gaps": [],
            }
            continue

        pairs: list[tuple[str, str]] = []
        new_rows: list[str] = []
        new_columns: list[str] = []
        for row in source_payload.get("rows") or []:
            if not isinstance(row, dict):
                continue
            left = row.get(rows_field)
            right = row.get(columns_field)
            if isinstance(left, str) and left.strip() and left not in new_rows:
                new_rows.append(left)
            if isinstance(right, str) and right.strip() and right not in new_columns:
                new_columns.append(right)
            if isinstance(left, str) and isinstance(right, str) and left.strip() and right.strip():
                pairs.append((left, right))

        payload = build_coverage(
            new_rows,
            new_columns,
            pairs,
            rows_label=block.get("rows_label") or "Rows",
            columns_label=block.get("columns_label") or "Columns",
        )
        out[str(index)] = payload
    return out


def hydrate_sections(template) -> list[dict]:
    """Template sections as plain dicts, ordered, generated before collected."""
    sections = [
        {
            "key": s.key,
            "heading": s.heading,
            "placeholder": s.placeholder,
            "prompt": s.prompt,
            "blocks": s.blocks or [],
            "source": s.source,
            "order": s.order,
        }
        for s in template.sections.all()
    ]
    generated = [s for s in sections if s["source"] != "collected"]
    collected = [s for s in sections if s["source"] == "collected"]
    return generated + collected


def generate_document(provider: ResolvedAIProvider, template, source: str, only=None) -> dict:
    """Run the full pipeline for a template + source.

    ``only`` (a set of section keys) fills just those sections — the empty ones
    when a skeleton is filled in place. A section left out is not sent to the
    model at all and its result is marked ``skipped``, so the caller can keep
    what the document already says.

    Returns {"sections": {key: {"data", "html", "error"}}, "checks": [...],
    "open_items": [...], "source_truncated": bool}.
    """
    source_truncated = len(source or "") > MAX_SOURCE_CHARS
    source = (source or "")[:MAX_SOURCE_CHARS]
    selected = {str(key) for key in only} if only is not None else None

    sections = hydrate_sections(template)
    data_by_key: dict = {}
    results: dict = {}

    for section in sections:
        key = section["key"]
        earlier = {k: data_by_key[k] for k in data_by_key}
        declared_blocks = section.get("blocks") or []
        error = None

        if selected is not None and key not in selected:
            results[key] = {"data": None, "markdown": "", "html": "", "error": None, "skipped": True}
            continue

        if section["source"] == "collected":
            rows = collect_open_items_across(sections, data_by_key)
            # collected open_items: a table of number/question/section/owner.
            data = {
                "0": {
                    "rows": [
                        {"q": str(i + 1), "question": r["question"], "section": r["section"], "owner": ""}
                        for i, r in enumerate(rows)
                    ]
                }
            }
            blocks = [
                {
                    "type": "table",
                    "columns": [
                        {"key": "q", "label": "#"},
                        {"key": "question", "label": "Question"},
                        {"key": "section", "label": "Section"},
                        {"key": "owner", "label": "Who decides"},
                    ],
                }
            ]
        elif not declared_blocks:
            # Free-text section: the model writes Markdown, which we convert to
            # real editor nodes (GFM tables, task lists) rather than storing it raw.
            outcome = generate_free_text(
                provider, {**section, "rules": getattr(template, "rules", "")}, source, earlier
            )
            markdown = outcome["markdown"]
            if markdown is None:
                results[key] = {"data": None, "markdown": "", "html": "", "error": "Generation failed"}
                continue
            results[key] = {
                "data": None,
                "markdown": markdown,
                "html": markdown_to_editor_html(markdown, section.get("heading")),
                "error": None,
            }
            # Free text still contributes to later sections as plain text.
            data_by_key[key] = {"0": {"paragraphs": [markdown]}}
            continue
        else:
            outcome = generate_section(provider, {**section, "rules": getattr(template, "rules", "")}, source, earlier)
            data = outcome["data"]
            error = outcome.get("error")
            blocks = declared_blocks
            # Coverage blocks are built by code from refs the model just wrote,
            # never asked of it, so the grid can only contain real ids.
            if data is not None:
                data = _attach_coverage(blocks, data)
                data = _attach_relations(blocks, data, section.get("heading") or "")

        if data is None:
            results[key] = {"data": None, "markdown": "", "html": "", "error": "Generation failed"}
            continue
        data_by_key[key] = data
        results[key] = {
            "data": data,
            "markdown": "",
            "html": render_blocks(blocks, data),
            # A partial section keeps its data and stores the remaining errors, so
            # the caller never drops good work or calls it a plain success.
            "error": error,
        }

    open_rows = collect_open_items_across(sections, data_by_key)
    return {
        "sections": results,
        "open_items": open_rows,
        "checks": [],  # ref/coverage checks are layered on by the caller
        "source_truncated": source_truncated,
    }

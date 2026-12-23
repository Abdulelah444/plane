# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Structured template generation.

One section at a time, in template order. Each model call receives the template
``rules``, the section ``prompt``, the section's block schema, the source, and
the *structured data* of the sections already generated (not their HTML), so
later sections can agree with earlier ones. The model returns typed JSON that is
validated against the block schema and retried with the exact errors on failure.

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
    collect_open_items_across,
    parse_model_json,
    render_blocks,
    validate_blocks,
)

MAX_SOURCE_CHARS = 60_000
MAX_RETRIES = 2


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
        "{\"kind\": \"bar\" | \"line\" | \"pie\" | \"burndown\", \"title\": \"…\", "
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


def _schema_for_model(section: dict) -> str:
    """A short, concrete description of the section's blocks, sent to the model.

    An ``html`` block authored without a ``kind`` or a ``prompt`` is off by
    default: unless the template marks the block ``enabled`` (or the section sets
    ``allow_html``), it is dropped, so the model is never invited to write HTML
    for a document that did not ask for it. A block that names its ``kind`` or
    says what the visual must show is meant — its author added it — so it is
    always offered, with the kind, the prompt and the exact output shape.
    """
    from plane.utils.template_blocks import VISUAL_BLOCK_TYPES, is_code_built

    blocks = []
    for block in section.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") in VISUAL_BLOCK_TYPES:
            stated = str(block.get("kind") or "").strip() or str(block.get("prompt") or "").strip()
            if not (stated or block.get("enabled") or section.get("allow_html")):
                continue
            blocks.append(_visual_block_for_model(block))
            continue
        # Code-built blocks are filled from refs or the rest of the document,
        # so the model is never asked for them.
        if is_code_built(block):
            continue
        blocks.append(block)
    return json.dumps(blocks, indent=2, ensure_ascii=False)


def build_messages(rules: str, section: dict, source: str, earlier: dict | None) -> list[dict]:
    """The exact messages for one section generation."""
    heading = section.get("heading") or section.get("key") or "Section"
    schema_json = _schema_for_model(section)

    system = (
        "You write ONE section of a design document. Return ONLY JSON that matches the "
        "section's schema. Do not write Markdown headings, prose, or explanations outside "
        "the JSON. Any fact you are unsure about must be an open marker: "
        '{"open": "your question"} instead of inventing.\n'
        f"Section: {heading}\nSchema (a list of blocks):\n{schema_json}\n"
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
    if rules:
        system += f"\nTemplate rules (apply to this section too):\n{rules}\n"

    user = f"Source document:\n{source}\n"
    if earlier:
        user += (
            "\nSections already written (as structured JSON — you MUST reference these "
            "exactly, never rename or renumber them):\n" + json.dumps(earlier, ensure_ascii=False, default=str) + "\n"
        )
    user += 'Return a JSON object keyed by block index ("0", "1", ...), one entry per schema block, in order.'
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


def generate_section(
    provider: ResolvedAIProvider,
    section: dict,
    source: str,
    earlier: dict | None = None,
) -> dict:
    """Generate and validate ONE section. Returns {"data", "error", "attempts"}."""
    client = _client(provider)
    base_messages = build_messages(section.get("rules") or "", section or {}, source or "", earlier)

    last_errors: list[str] = []
    for attempt in range(1, MAX_RETRIES + 2):
        messages = list(base_messages)
        if last_errors:
            # Send the exact rejection back so the weak model can correct itself.
            messages.append(
                {
                    "role": "user",
                    "content": "Validation failed:\n" + "\n".join(last_errors) + "\nReturn only corrected JSON.",
                }
            )

        raw = _raw_completion(client, provider.model, messages)
        data = parse_model_json(raw)
        blocks = (section or {}).get("blocks") or []
        if isinstance(data, dict):
            # The model may return {"blocks": [...]} when asked for keyed-by-index.
            inner = data.get("blocks")
            if isinstance(inner, list):
                data = {str(i): item for i, item in enumerate(inner)}
            errors = validate_blocks(blocks, data)
            if not errors:
                return {"data": data, "error": None, "attempts": attempt}
            last_errors = errors
        else:
            last_errors = [f"Expected a JSON object, got {type(data).__name__}"]

    return {"data": None, "error": last_errors or ["No valid output"], "attempts": MAX_RETRIES + 1}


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
            "error": None,
        }

    open_rows = collect_open_items_across(sections, data_by_key)
    return {
        "sections": results,
        "open_items": open_rows,
        "checks": [],  # ref/coverage checks are layered on by the caller
        "source_truncated": source_truncated,
    }

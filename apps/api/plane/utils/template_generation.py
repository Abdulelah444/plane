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
schema and example but keep their positions. ``example_answers`` resolves its
blocks through the same filter, so the example never names a block the schema
does not send — neither a code-built one nor an html block the visual filter
drops as off. The answer is keyed by the block's
*original* index (``"0"``, ``"2"``, …), never by a running count of the sent
blocks, so a section like ``[table, coverage, table]`` answers ``"0"`` and
``"2"``.

``source: collected`` sections are built by code at the end (see
``collected_open_items``); the model never fills them.
"""

from __future__ import annotations

import json
import re
import time

from openai import OpenAI

from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot_resilience import is_retryable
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
#: What a section says when the provider cut the answer off at its token limit.
CUT_OFF_MESSAGE = "The answer was cut off because it was too long"
#: The retry sentence that asks for an answer that fits this time.
SHORTER_ANSWER_PROMPT = (
    "The answer was cut off because it was too long. Return the whole section again, shorter: "
    "keep every field and row, but write each value in a few words, and keep any embedded "
    "document to a minimum."
)


def _client(provider: ResolvedAIProvider) -> OpenAI:
    return OpenAI(api_key=provider.api_key, base_url=provider.base_url, timeout=180)


def _friendly_error(error: BaseException) -> tuple[str, str]:
    """``(reason, kind)`` for a provider exception, safe to show and to store.

    Only fixed sentences and the exception's class name are returned — never its
    message, which can echo the API key, the request or a stack trace. ``kind``
    is ``"auth"`` when the provider rejected the credentials (retrying the next
    section would fail the same way), ``"timeout"``, ``"connection"``,
    ``"rate_limit"`` or ``"provider"``.
    """
    name = type(error).__name__
    status = getattr(error, "status_code", None)
    if name in ("AuthenticationError", "PermissionDeniedError") or status in (401, 403):
        return ("The AI provider rejected the API key, so the rest of this run was stopped."), "auth"
    if name in ("APITimeoutError", "TimeoutException", "TimeoutError", "ReadTimeout") or "Timeout" in name:
        return "The AI provider timed out.", "timeout"
    if name in ("APIConnectionError", "ConnectionError") or "Connection" in name:
        return "The AI provider could not be reached.", "connection"
    if name == "RateLimitError" or status == 429:
        return "The AI provider is rate limited right now.", "rate_limit"
    if status is not None:
        return f"The AI provider returned an error (HTTP {status}).", "provider"
    return f"The AI provider failed ({name}).", "provider"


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
        "code fence, never Markdown. Keep a self-contained document under 64 KB where you can; a "
        "larger one is still accepted and kept in the project's Vault."
    ),
}


def _visual_block_for_model(block: dict, section: dict | None = None) -> dict:
    """The block as the model sees it: its shape plus what to put in it.

    A bare block carries no instruction of its own, so the section's (the one the
    author wrote for it, "Visual document") is passed as the block's prompt.
    """
    from plane.utils.template_blocks import VISUAL_KINDS, visual_kind_of_block, visual_offer

    kind = visual_kind_of_block(block)
    described = {"type": block.get("type"), "kind": kind}
    instruction = visual_offer(block, section)["instruction"]
    if instruction and not str(block.get("prompt") or "").strip():
        described["prompt"] = instruction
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

    A visual block is offered when the author meant it — one rule, shared with
    validation and the renderer: ``template_blocks.visual_offer``. In short, an
    ``html`` block that names its ``kind`` or says what it shows, or is
    ``enabled``, or whose section sets ``allow_html``, is offered; a bare block
    follows its section's own prompt ("Visual document"), and a section that says
    nothing (or a block turned off) keeps it off.
    """
    from plane.utils.template_blocks import is_code_built, visual_offer

    offered = []
    for index, block in enumerate(section.get("blocks") or []):
        if not isinstance(block, dict):
            continue
        if block.get("type") in VISUAL_BLOCK_TYPES:
            if not visual_offer(block, section)["offered"]:
                continue
            offered.append({"index": str(index), **_visual_block_for_model(block, section)})
            continue
        # Code-built blocks are filled from refs or the rest of the document,
        # so the model is never asked for them.
        if is_code_built(block):
            continue
        offered.append({"index": str(index), **block})
    return offered


def nothing_to_fill(section: dict) -> str | None:
    """The reason this section was not sent to the model, or ``None``.

    A section whose only blocks are visual blocks the author did not mean has
    nothing to fill: sending it would ask the model for an answer to the block it
    was never shown, which can only fail. It says so, in words, instead.
    """
    from plane.utils.template_blocks import VISUAL_BLOCK_TYPES, visual_offer

    blocks = [block for block in (section.get("blocks") or []) if isinstance(block, dict)]
    if not blocks or _offered_blocks(section):
        return None
    for block in blocks:
        if block.get("type") in VISUAL_BLOCK_TYPES:
            return visual_offer(block, section)["reason"]
    return None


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


def example_answers(section: dict | list) -> dict:
    """A concrete example of the JSON answer for one section.

    ``section`` is the section (as stored, or any {"blocks": …} mapping) or the
    offered list from ``_offered_blocks``. Either way the blocks are resolved
    through ``_offered_blocks``, so the example lists exactly the blocks the
    model is asked to fill — the same set ``_schema_for_model`` sends — and never
    one the visual rule turned off (see ``template_blocks.visual_offer``), nor a
    code-built block (``coverage``, ``relations``, ``open_items``, ``checks``).

    Each block is keyed by its *original* position (``"0"``, ``"2"``, …), the
    indices the model is sent and the positions ``validate_blocks`` and
    ``render_blocks`` read. Values use the section's real field, column and card
    keys, with ``<angle-bracket>`` placeholders that cannot be read as content.
    """
    if isinstance(section, dict):
        blocks = section
    else:
        # A bare block list carries no section settings, so it is judged as a
        # section that sets nothing: the same rule, with a bare html block off.
        blocks = {"blocks": list(section or [])}

    example: dict = {}
    for block in _offered_blocks(blocks):
        block = dict(block)
        position = str(block.pop("index"))
        example[position] = _block_example(block)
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
        'present. Any single value may be {"open": "question"} instead of content. '
        "When the source has too few facts for a minimum the instructions ask for (at least five "
        'rows, three cards, …), never invent one: return a shorter list and ask about the gap '
        'with {"open": "question"}. A made-up row reads like a fact.'
    )


def build_messages(rules: str, section: dict, source: str, earlier: dict | None) -> list[dict]:
    """The exact messages for one typed section generation."""
    heading = section.get("heading") or section.get("key") or "Section"
    offered = _offered_blocks(section)
    schema_json = json.dumps(offered, indent=2, ensure_ascii=False)
    example_json = json.dumps(example_answers(section), indent=2, ensure_ascii=False)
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


class ProviderFailure(Exception):
    """The provider could not answer at all; ``reason`` is a sentence safe to show."""

    def __init__(self, reason: str, kind: str = "provider") -> None:
        super().__init__(reason)
        self.reason = reason
        self.kind = kind


def _raw_completion(client: OpenAI, model: str, messages: list[dict]) -> tuple[str, str | None]:
    """``(content, finish_reason)`` for one call.

    A provider error surface is wrapped in :class:`ProviderFailure` with a plain
    sentence: its own message can carry the API key or the request, and this
    sentence is what the user ends up reading. A transient error (a rate limit,
    a 5xx, a dropped connection) is tried once more, because it often clears.
    """
    try:
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=messages,
                response_format={"type": "json_object"},
            )
        except Exception as first:
            reason, kind = _friendly_error(first)
            if kind == "auth":
                log_exception(first)
                raise ProviderFailure(reason, kind) from first
            if is_retryable(first):
                log_exception(first)
                try:
                    completion = client.chat.completions.create(
                        model=model,
                        messages=messages,
                        response_format={"type": "json_object"},
                    )
                except Exception as second:
                    log_exception(second)
                    reason, kind = _friendly_error(second)
                    raise ProviderFailure(reason, kind) from second
            else:
                # Weak/local providers may not accept response_format; retry without it.
                completion = client.chat.completions.create(
                    model=model,
                    messages=messages,
                )
    except ProviderFailure:
        raise
    except Exception as error:
        log_exception(error)
        reason, kind = _friendly_error(error)
        raise ProviderFailure(reason, kind) from error
    choice = completion.choices[0]
    return (choice.message.content or ""), getattr(choice, "finish_reason", None)


def _shorten_answer(raw: str) -> str:
    """The previous answer as an assistant message, shortened if it is very long."""
    text = str(raw or "")
    if len(text) <= MAX_ANSWER_CHARS:
        return text
    return text[:MAX_ANSWER_CHARS] + f"\n… (answer truncated to {MAX_ANSWER_CHARS} characters; the rest was unchanged)"


def _retry_prompt(errors: list[str]) -> str:
    """The user message that asks the model to correct its previous answer."""
    shown = errors[:20]
    suffix = f"\n… and {len(errors) - 20} more errors." if len(errors) > 20 else ""
    return (
        "Validation failed:\n"
        + "\n".join(shown)
        + suffix
        + "\nReturn the whole corrected section as JSON, keeping the parts that were already right."
        + (f"\n{SHORTER_ANSWER_PROMPT}" if CUT_OFF_MESSAGE in errors else "")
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

    A provider failure never escapes: it is retried once when transient, then
    raised as :class:`ProviderFailure` so a caller running many sections can fail
    just this one (and stop early on rejected credentials). An answer the
    provider cut off at its token limit is reported as such, and the retry asks
    for a shorter one.
    """
    client = _client(provider)
    broken = nothing_to_fill(section or {})
    if broken:
        # Nothing was offered, so asking would only ever fail: the section says
        # why, without a model call (template fill 5/9).
        return {"data": None, "error": [broken], "attempts": 0, "status": "failed"}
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

        raw, finish_reason = _raw_completion(client, provider.model, messages)
        data = parse_model_json(raw)
        if finish_reason == "length":
            # The provider stopped at its token limit: what came back is cut off,
            # and saying "got NoneType" would hide why.
            if CUT_OFF_MESSAGE not in last_errors:
                last_errors = last_errors + [CUT_OFF_MESSAGE]
            last_answer = raw
            continue
        if isinstance(data, (dict, list)):
            # The model's answer is converted to our layout BEFORE it is checked,
            # so a correct answer in a slightly different layout (fields nested
            # under `fields`, keys written as labels, rows as plain lists, a bare
            # `{"blocks": [...]}`) is kept rather than drawn blank. What could not
            # be placed is named, so the model can correct it.
            data, leftover = normalize_blocks_data(blocks, data, section)
            errors = [f"Could not place {item}" for item in leftover] + validate_blocks(blocks, data, section)
            if not errors:
                return {"data": data, "error": None, "attempts": attempt, "status": "done"}
            last_errors = errors
            last_answer = raw
            # A usable answer (right shape, some blank values) is kept as the best
            # attempt; a structurally wrong one is not usable at all.
            if not _structural_errors(blocks, data, section):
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
    except Exception as e:  # provider failure is per-section, never fatal to the batch
        log_exception(e)
        reason, kind = _friendly_error(e)
        raise ProviderFailure(reason, kind) from e
    content = completion.choices[0].message.content or ""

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

    ``source_block`` names one sibling table; when it is unset, every table
    *above* the relations block is read, so a section with a "needs" table and a
    "gives" table draws both (the starter's shape).
    """
    out = dict(data)
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") != "relations":
            continue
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

        def read_rows(source_payload) -> None:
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

        if isinstance(block.get("source_block"), int):
            read_rows(out.get(str(block["source_block"])))
        else:
            # No table named: read every table above this block.
            for above in range(index):
                if isinstance(blocks[above], dict) and blocks[above].get("type") == "table":
                    read_rows(out.get(str(above)))

        out[str(index)] = {"kind": "relations", "nodes": nodes, "edges": edges}
    return out


def _attach_coverage(blocks: list[dict], data: dict) -> dict:
    """Fill each coverage block from the ref column of a sibling table.

    A coverage block declares ``from_column`` (the column whose values are rows)
    and ``to_column`` (the column whose values are columns); the pairs come from
    rows that carry both, which is exactly how a Test row names a request.

    ``source_block`` names one sibling table; when it is unset, the first table
    *above* the coverage block that declares both columns is read, so "the table
    above" works without the author numbering blocks by hand.
    """
    from plane.utils.template_coverage import build_coverage

    out = dict(data)
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") != "coverage":
            continue
        rows_field = block.get("from_column")
        columns_field = block.get("to_column")

        def source_payloads():
            if isinstance(block.get("source_block"), int):
                yield out.get(str(block["source_block"]))
                return
            for above in range(index):
                if isinstance(blocks[above], dict) and blocks[above].get("type") == "table":
                    yield out.get(str(above))

        source_payload = None
        for candidate in source_payloads():
            if not isinstance(candidate, dict):
                continue
            if not rows_field or not columns_field:
                source_payload = candidate
                break
            # Prefer a table that actually carries both columns.
            has_both = any(
                isinstance(row, dict) and rows_field in row and columns_field in row
                for row in (candidate.get("rows") or [])
            )
            if has_both:
                source_payload = candidate
                break
            if source_payload is None:
                source_payload = candidate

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


def section_settings(template) -> dict:
    """The settings every section of a template inherits, in all three paths.

    One helper, so the synchronous fill, the background job and a single-section
    regenerate send the model the same section: its ``allow_html`` is what lets a
    bare html block be offered (see ``template_blocks.visual_offer``).
    """
    return {"allow_html": bool(getattr(template, "allow_html", False))}


def section_for_model(template, section) -> dict:
    """One template section row as the plain dict the generator reads.

    Built here rather than in each caller, so a setting can never reach one path
    and be forgotten in another. ``section`` is a ``ProjectTemplateSection`` (or
    any object with the same attributes).
    """
    return {
        "key": section.key,
        "heading": section.heading,
        "prompt": section.prompt,
        "blocks": section.blocks or [],
        "rules": getattr(template, "rules", "") or "",
        **section_settings(template),
    }


def hydrate_sections(template) -> list[dict]:
    """Template sections as plain dicts, ordered, generated before collected."""
    settings = section_settings(template)
    sections = [
        {
            "key": s.key,
            "heading": s.heading,
            "placeholder": s.placeholder,
            "prompt": s.prompt,
            "blocks": s.blocks or [],
            "source": s.source,
            "order": s.order,
            **settings,
        }
        for s in template.sections.all()
    ]
    generated = [s for s in sections if s["source"] != "collected"]
    collected = [s for s in sections if s["source"] == "collected"]
    return generated + collected


def store_large_documents(data: dict, declared: list, section, *, project, user) -> tuple[dict, list[str], list[str]]:
    """Store a too-large generated document in the Vault, leaving a reference.

    The one step every path uses (synchronous fill, background job, regenerate):
    the section's data is what gets stored, so a large document has to be
    replaced *here* — before it is written — by the reference form
    (:mod:`plane.utils.copilot.document_storage`).

    Returns ``(data, stored, errors)``: the data with each large document replaced
    by its reference, the Vault file ids that were written, and the reasons any
    document could not be stored. A document the Vault refuses is left as source
    and its reason is returned in ``errors``: the caller fails that section with it
    (``render_blocks`` then draws the "a visual belongs here" text rather than
    raising), while every other block of the section is still stored and drawn.

    The rule this keeps: never store a file under a guessed user. ``user`` is the
    acting person and ``project`` the project the document belongs to; with neither,
    nothing is stored — a too-large document then stays as source and the section
    is told, in words, why. ``section`` (a row or ``{"key": "key", "heading": "…"}``)
    names the file.
    """
    from plane.utils.copilot import document_storage, visuals
    from plane.utils.copilot.document_storage import INLINE_DOCUMENT_LIMIT, is_inline

    if not isinstance(data, dict):
        return data, [], []
    out = dict(data)
    stored: list[str] = []
    errors: list[str] = []
    section_key = getattr(section, "key", None) or (section or {}).get("key") or "section"
    section_heading = getattr(section, "heading", None) or (section or {}).get("heading") or ""
    for key, payload in list(out.items()):
        if not isinstance(payload, dict):
            continue
        source = payload.get("html")
        if not isinstance(source, str) or not source.strip():
            continue
        block = declared[int(key)] if key.isdigit() and int(key) < len(declared) else {}
        block = block if isinstance(block, dict) else {}
        if project is None or user is None or getattr(user, "pk", None) is None:
            if not is_inline(source):
                # There is nobody to store the file as: say so, rather than leave
                # a document that can only fail its size check without a reason.
                errors.append(
                    f"{section_heading + ': ' if section_heading else ''}This document is larger than "
                    f"{INLINE_DOCUMENT_LIMIT // 1024} KB, so it belongs in the project Vault, and it was not "
                    "saved there because there is no person or project to store it under."
                )
            continue
        try:
            visual = visuals.build_payload(
                "html",
                html=source,
                caption=str(payload.get("caption") or payload.get("title") or block.get("title") or ""),
            )
            visual = visuals.split_large_document(
                visual,
                block_id=f"{section_key}-{key}",
                project=project,
                user=user,
            )
        except visuals.VisualError as error:
            errors.append(f"{section_heading + ': ' if section_heading else ''}{error}".strip())
            continue
        if "ref" in visual:
            out[key] = {**payload, "ref": visual["ref"]}
            out[key].pop("html", None)
            file_id = document_storage.parse_ref(visual["ref"])
            if file_id:
                stored.append(file_id)
    return out, stored, errors


def discard_stored(file_ids: list[str], *, project, user) -> list[str]:
    """Remove Vault files a failed section was stored as; return the ones that stayed.

    Called when a document was stored and a later step of the same section failed,
    so a failed section does not leave files nobody will ever be shown. It uses the
    Vault's own delete (a soft delete, exactly what the UI does: see
    ``copilot_vault.vault_delete``). A file the Vault could not remove is returned,
    named by its reference, so the caller can say so plainly.
    """
    from plane.utils import copilot_vault
    from plane.utils.copilot import document_storage

    kept: list[str] = []
    if not file_ids or project is None or user is None:
        return [document_storage.vault_ref(file_id) for file_id in file_ids or []]
    for file_id in file_ids:
        path = _vault_path_of(project, file_id)
        result = copilot_vault.vault_delete(project, path, user) if path else {"error": "the file is not there"}
        if "error" in result:
            kept.append(document_storage.vault_ref(file_id))
    return kept


def _vault_path_of(project, file_id: str) -> str:
    """The Vault path of a live file, or ``""`` when it is not there."""
    from plane.db.models import ProjectVaultFile
    from plane.utils.copilot_vault import _folder_path

    file = (
        ProjectVaultFile.objects.filter(project=project, id=file_id, deleted_at__isnull=True)
        .select_related("folder")
        .first()
    )
    if file is None:
        return ""
    return f"{_folder_path(file.folder).rstrip('/')}/{file.name}"


def _error_list(error) -> list[str]:
    """A section error in its list form, whether it was a list or a sentence."""
    if error is None:
        return []
    if isinstance(error, (list, tuple)):
        return [str(item) for item in error if str(item).strip()]
    text = str(error).strip()
    return [text] if text else []


def _section_result(
    data, markdown: str, html: str, error, *, attempts: int = 0, elapsed_ms: int = 0, force_done: bool = False
) -> dict:
    """One section's result, in the shape every caller reads.

    ``error`` keeps its meaning (``None``, a sentence, or the list of validation
    errors), ``error_text`` is always the sentence, and ``status`` says which of
    the three groups the section belongs to: ``done`` (complete), ``partial``
    (usable data still missing something) or ``failed`` (no usable data).
    """
    errors = _error_list(error)
    if data is None and not errors:
        errors = ["Generation failed"]
    if data is None:
        status = "failed"
    elif errors:
        status = "partial"
    else:
        status = "done"
    if force_done:
        # Content written by code, not data the model returned: it is a complete
        # section even though there is nothing in ``data`` to count as values.
        status = "done"
    return {
        "data": data,
        "markdown": markdown,
        "html": html,
        "error": errors if data is None else (errors or None),
        "error_text": "; ".join(errors),
        "status": status,
        "attempts": attempts,
        "elapsed_ms": elapsed_ms,
    }


def _skipped_result(reason: str = "") -> dict:
    """A section that was not sent to the model, with the reason it was left alone."""
    return {
        "data": None,
        "markdown": "",
        "html": "",
        "error": None,
        "error_text": "",
        "status": "skipped",
        "attempts": 0,
        "elapsed_ms": 0,
        "skipped": True,
        "skip_reason": reason,
    }


def _not_attempted_result(reason: str) -> dict:
    """A section the run never reached, with why (e.g. the provider refused the key)."""
    return {
        "data": None,
        "markdown": "",
        "html": "",
        "error": [reason],
        "error_text": reason,
        "status": "failed",
        "attempts": 0,
        "elapsed_ms": 0,
        "skipped": True,
        "skip_reason": reason,
    }


def generate_document(
    provider: ResolvedAIProvider, template, source: str, only=None, *, project=None, user=None
) -> dict:
    """Run the full pipeline for a template + source.

    ``project`` and ``user`` are where a document too large to inline is stored
    (the project Vault, as the acting person — never a guessed user). The
    synchronous path has no stored run yet, so its callers pass them; without
    them a large document is not stored and that section says why.

    ``only`` (a set of section keys) fills just those sections — the empty ones
    when a skeleton is filled in place. A section left out is not sent to the
    model at all and its result is marked ``skipped``, so the caller can keep
    what the document already says.

    One section never costs the others. A provider failure (a timeout, a
    connection drop, a bad request) fails that one section with a plain reason
    and the run continues; only rejected credentials stop it early, because every
    later section would fail the same way — and even then every section already
    written stays in ``sections`` (the rest are marked ``skipped`` with that
    reason, and ``stopped_by`` is ``"provider"``).

    Returns {"sections": {key: {"data", "html", "error", "error_text", "status",
    "attempts", "elapsed_ms"}}, "checks": [...], "open_items": [...],
    "source_truncated": bool, "attempts": int, "elapsed_ms": int,
    "stopped_by": str | None}.
    """
    source_truncated = len(source or "") > MAX_SOURCE_CHARS
    if source_truncated:
        # Tell the model plainly, with the numbers, what was left out of the
        # prompt — never pretend the source is complete.
        _total_source = len(source)
        source = (source or "")[:MAX_SOURCE_CHARS] + (
            f"\n\n[The source document was cut to the first {MAX_SOURCE_CHARS:,} of "
            f"{_total_source:,} characters; the remaining {_total_source - MAX_SOURCE_CHARS:,} "
            f"characters are not shown. Say so plainly in a section if it needs them.]"
        )
    else:
        source = source or ""
    selected = {str(key) for key in only} if only is not None else None

    sections = hydrate_sections(template)
    data_by_key: dict = {}
    results: dict = {}
    stop_reason: str | None = None
    started = time.monotonic()
    # Earlier sections reach a later one as their *structured data*. A free-text
    # section has none, so its Markdown rides along as its paragraphs — without
    # this it reached the next section as a blank entry and left nothing behind.
    earlier_data: dict = {}

    for section in sections:
        key = section["key"]
        earlier = dict(earlier_data)
        declared_blocks = section.get("blocks") or []

        if selected is not None and key not in selected:
            results[key] = _skipped_result("Not selected for this run.")
            continue

        if stop_reason is not None:
            # The provider refused the credentials: do not repeat the same refusal.
            results[key] = _not_attempted_result(stop_reason)
            continue

        section_started = time.monotonic()
        try:
            outcome: dict = {}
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
                    error = outcome.get("error") or "The model returned nothing."
                    results[key] = _section_result(None, "", "", error, attempts=1)
                    continue
                html = markdown_to_editor_html(markdown, section.get("heading"))
                # Stated explicitly rather than derived: a free-text section's
                # "data" is only its paragraphs, and its text lives in the HTML.
                results[key] = {
                    "data": None,
                    "markdown": markdown,
                    "html": html,
                    "error": None,
                    "error_text": "",
                    "status": "done",
                    "attempts": 1,
                    "elapsed_ms": _elapsed_ms(section_started),
                }
                # Free text still contributes to later sections as plain text.
                earlier_data[key] = {"0": {"paragraphs": [markdown]}}
                continue
            else:
                outcome = generate_section(
                    provider, {**section, "rules": getattr(template, "rules", "")}, source, earlier
                )
                data = outcome["data"]
                blocks = declared_blocks
                # Coverage blocks are built by code from refs the model just wrote,
                # never asked of it, so the grid can only contain real ids.
                if data is not None:
                    data = _attach_coverage(blocks, data)
                    data = _attach_relations(blocks, data, section.get("heading") or "")
        except ProviderFailure as failure:
            # One section's failure must never discard the sections already written.
            log_exception(failure)
            results[key] = _section_result(None, "", "", failure.reason, elapsed_ms=_elapsed_ms(section_started))
            if failure.kind == "auth":
                stop_reason = failure.reason
            continue
        except Exception as failure:  # a renderer/model mishap is that section's alone
            log_exception(failure)
            reason = f"This section could not be written ({failure.__class__.__name__})."
            results[key] = _section_result(None, "", "", reason, elapsed_ms=_elapsed_ms(section_started))
            continue

        if key in results:
            # The section is already finished (a free-text answer above); only a
            # typed section falls through here.
            continue
        if data is None:
            # The section's own validation errors, not a catch-all: they are the
            # only way to say why it is empty.
            results[key] = _section_result(
                None,
                outcome.get("markdown") or "",
                "",
                outcome.get("error") or "The model returned nothing.",
                attempts=outcome.get("attempts") or 0,
                elapsed_ms=_elapsed_ms(section_started),
            )
            continue
        # A document too large to inline is stored in the Vault here, the one
        # step every path shares, so what is kept (and written) is a reference.
        data, stored_files, storage_errors = store_large_documents(
            data, declared_blocks, section, project=project, user=user
        )
        render_errors: list[str] = []
        html = render_blocks(blocks, data, section=section, errors=render_errors, project=project, user=user)
        errors = _error_list(outcome.get("error")) + storage_errors
        if render_errors:
            errors += render_errors
            if stored_files:
                # A document was stored, then the section could not be written:
                # remove the file rather than leave one nobody will ever show.
                stuck = discard_stored(stored_files, project=project, user=user)
                if stuck:
                    errors.append(f"Stored documents could not be removed from the Vault: {', '.join(stuck)}.")
            results[key] = _section_result(
                None,
                "",
                html,
                errors or "This section could not be drawn.",
                attempts=outcome.get("attempts") or 0,
                elapsed_ms=_elapsed_ms(section_started),
            )
            continue
        data_by_key[key] = data
        earlier_data[key] = data
        results[key] = _section_result(
            data,
            "",
            html,
            # A partial section keeps its data and stores the remaining errors, so
            # the caller never drops good work or calls it a plain success.
            errors or None,
            attempts=outcome.get("attempts") or 0,
            elapsed_ms=_elapsed_ms(section_started),
            # A collected section is built by code: its data is content even
            # though no model wrote it.
            force_done=section["source"] == "collected",
        )

    open_rows = collect_open_items_across(sections, data_by_key)
    return {
        "sections": results,
        "open_items": open_rows,
        "checks": [],  # ref/coverage checks are layered on by the caller
        "source_truncated": source_truncated,
        # What the whole run cost, so a synchronous run can store it too.
        "attempts": sum(int(result.get("attempts") or 0) for result in results.values()),
        "elapsed_ms": _elapsed_ms(started),
        "stopped_by": "provider" if stop_reason else None,
    }


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)

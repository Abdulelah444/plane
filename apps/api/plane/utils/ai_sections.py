# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Section generation.

Each project can define a document template: named sections, each with its own
system prompt. Given a source document, this module runs one model call per
section so every section prompt gets full attention, and returns both an HTML
and a ProseMirror-JSON rendering of the result.

The two shapes matter: work item descriptions are stored as HTML strings
(``Issue.description_html``) and module descriptions as ProseMirror JSON
(``Module.description_html``).
"""

from __future__ import annotations

import html as html_module
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional

from openai import OpenAI

from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.exception_logger import log_exception

# Keep each request bounded. A larger source document is summarized first
# (see ``_prepare_source``) rather than truncated silently.
MAX_SOURCE_CHARS = 24_000
SUMMARY_CHARS = 8_000
MAX_PARALLEL_REQUESTS = 4
REQUEST_TIMEOUT_SECONDS = 120


class SectionGenerationError(Exception):
    def __init__(self, message: str, code: str = "section_error") -> None:
        super().__init__(message)
        self.code = code


def _client(provider: ResolvedAIProvider) -> OpenAI:
    return OpenAI(
        api_key=provider.api_key,
        base_url=provider.base_url,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )


def _summarize_source(client: OpenAI, model: str, source: str) -> str:
    """Condense an oversized source document.

    Returns the summary, or the truncated original if the model call fails —
    a degraded result beats no result.
    """
    try:
        completion = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Condense the document below into a dense factual brief. Keep names, "
                        "identifiers, endpoints, data shapes and decisions. Drop prose that "
                        "only explains context. Return plain text, no headings."
                    ),
                },
                {"role": "user", "content": f"<document>\n{source[: MAX_SOURCE_CHARS * 4]}\n</document>"},
            ],
        )
        summary = (completion.choices[0].message.content or "").strip()
        return summary[:SUMMARY_CHARS] if summary else source[:SUMMARY_CHARS]
    except Exception as e:
        log_exception(e)
        return source[:SUMMARY_CHARS]


def _prepare_source(client: OpenAI, model: str, source: str) -> tuple[str, bool]:
    """Return ``(source_for_prompt, was_truncated)``."""
    if len(source) <= MAX_SOURCE_CHARS:
        return source, False
    return _summarize_source(client, model, source), True


def _section_system_prompt(section: dict) -> str:
    return (
        "You are writing one section of a structured technical document.\n"
        f"Section: {section['name']}\n"
        "Instructions for this section:\n"
        f"{section['prompt']}\n"
        "Rules:\n"
        "- Write only the body of this section. Do not repeat the section title.\n"
        "- Ground every statement in the source document. If the source does not "
        "support a claim, omit it rather than inventing detail.\n"
        "- Use Markdown and make full use of structure: headings for sub-parts, "
        "bullet lists for unordered points, and task lists (`- [ ] item`, `- [x] item`) "
        "for checklists, acceptance criteria, to-dos and requirements. Use bold for key "
        "terms and inline `code` for identifiers, fields, endpoints and file names.\n"
        "- Do not use tables; use lists instead.\n"
        "- Keep it under 400 words unless the instructions ask for more."
    )


def _generate_one(provider: ResolvedAIProvider, section: dict, source: str) -> dict:
    """Generate a single section. Never raises: failures come back as ``error``."""
    client = _client(provider)
    try:
        completion = client.chat.completions.create(
            model=provider.model,
            messages=[
                {"role": "system", "content": _section_system_prompt(section)},
                {"role": "user", "content": f"<source_document>\n{source}\n</source_document>"},
            ],
        )
        body = (completion.choices[0].message.content or "").strip()
        if not body:
            raise SectionGenerationError("The model returned an empty section")
        return {"key": section["key"], "name": section["name"], "markdown": body}
    except Exception as e:
        log_exception(e)
        return {
            "key": section["key"],
            "name": section["name"],
            "markdown": "",
            "error": f"Could not generate this section: {e.__class__.__name__}",
        }


# ---------------------------------------------------------------------------
# Markdown → HTML / ProseMirror JSON
# ---------------------------------------------------------------------------
# A deliberately small renderer: headings, bold, italic, inline code, code
# blocks, bullet, ordered and task lists (checkboxes), and paragraphs. It covers
# what the section prompts are asked to produce without pulling in a Markdown
# dependency.


def _escape(text: str) -> str:
    return html_module.escape(text, quote=False)


def _inline_html(text: str) -> str:
    escaped = _escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    return escaped


def markdown_to_blocks(markdown: str) -> list[dict]:
    """Split Markdown into a flat list of simple block descriptions."""
    blocks: list[dict] = []
    paragraph: list[str] = []
    list_items: list[str] = []
    list_ordered = False
    task_items: list[dict] = []
    in_code = False
    code_lines: list[str] = []

    def flush_paragraph():
        if paragraph:
            blocks.append({"type": "paragraph", "text": " ".join(paragraph).strip()})
            paragraph.clear()

    def flush_list():
        nonlocal list_items
        if list_items:
            blocks.append({"type": "list", "ordered": list_ordered, "items": list(list_items)})
            list_items = []

    def flush_task_list():
        nonlocal task_items
        if task_items:
            blocks.append({"type": "task_list", "items": list(task_items)})
            task_items = []

    for raw_line in markdown.splitlines():
        line = raw_line.rstrip()

        if line.strip().startswith("```"):
            if in_code:
                blocks.append({"type": "code", "text": "\n".join(code_lines)})
                code_lines.clear()
                in_code = False
            else:
                flush_paragraph()
                flush_list()
                flush_task_list()
                in_code = True
            continue

        if in_code:
            code_lines.append(raw_line)
            continue

        if not line.strip():
            flush_paragraph()
            flush_list()
            flush_task_list()
            continue

        # Accept one or more hashes: a model occasionally emits ####### for a
        # "deeper" heading, which would otherwise become a literal paragraph.
        # The level is clamped when the block is converted.
        heading = re.match(r"^(#{1,})\s+(.*)$", line)
        if heading:
            flush_paragraph()
            flush_list()
            flush_task_list()
            blocks.append({"type": "heading", "level": len(heading.group(1)), "text": heading.group(2).strip()})
            continue

        # A task item must be checked before a plain bullet: "- [ ]" also
        # matches "- " and would otherwise be read as a bullet.
        task = re.match(r"^\s*[-*+]\s+\[([ xX])\]\s+(.*)$", line)
        if task:
            flush_paragraph()
            flush_list()
            task_items.append({"text": task.group(2).strip(), "checked": task.group(1).lower() == "x"})
            continue

        bullet = re.match(r"^\s*[-*+]\s+(.*)$", line)
        ordered = re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if bullet or ordered:
            flush_paragraph()
            flush_task_list()
            is_ordered = ordered is not None
            if list_items and is_ordered != list_ordered:
                flush_list()
            list_ordered = is_ordered
            list_items.append((ordered or bullet).group(1).strip())
            continue

        paragraph.append(line.strip())

    if in_code and code_lines:
        blocks.append({"type": "code", "text": "\n".join(code_lines)})
    flush_paragraph()
    flush_list()
    flush_task_list()
    return blocks


def _blocks_to_html(blocks: Iterable[dict]) -> str:
    output: list[str] = []
    list_open = False
    list_tag = ""

    def close_list():
        nonlocal list_open
        if list_open:
            output.append(f"</{list_tag}>")
            list_open = False

    for block in blocks:
        kind = block["type"]
        if kind == "task_list":
            close_list()
            output.append('<ul data-type="taskList">')
            for item in block["items"]:
                checked = "true" if item.get("checked") else "false"
                checkbox = 'checked="checked"' if item.get("checked") else ""
                output.append(
                    f'<li data-type="taskItem" data-checked="{checked}">'
                    f'<label><input type="checkbox" {checkbox}><span></span></label>'
                    f'<div><p>{_inline_html(item["text"])}</p></div></li>'
                )
            output.append("</ul>")
            continue

        if kind == "list":
            tag = "ol" if block.get("ordered") else "ul"
            if not list_open or tag != list_tag:
                close_list()
                output.append(f"<{tag}>")
                list_tag = tag
                list_open = True
            for item in block["items"]:
                output.append(f"<li><p>{_inline_html(item)}</p></li>")
            continue

        close_list()
        if kind == "heading":
            level = min(max(block["level"], 1), 6)
            output.append(f"<h{level}>{_inline_html(block['text'])}</h{level}>")
        elif kind == "code":
            output.append(f"<pre><code>{_escape(block['text'])}</code></pre>")
        else:
            output.append(f"<p>{_inline_html(block['text'])}</p>")

    close_list()
    return "".join(output)


def _text_node(text: str, marks: Optional[list[dict]] = None) -> dict:
    node: dict = {"type": "text", "text": text}
    if marks:
        node["marks"] = marks
    return node


def _block_to_prosemirror(block: dict) -> dict:
    """Convert one simplified block into a ProseMirror node."""
    kind = block["type"]
    if kind == "heading":
        level = min(max(block["level"], 1), 6)
        return {
            "type": "heading",
            "attrs": {"level": level},
            "content": [_text_node(block["text"])],
        }
    if kind == "code":
        return {"type": "codeBlock", "content": [_text_node(block["text"])]}
    if kind == "task_list":
        return {
            "type": "taskList",
            "content": [
                {
                    "type": "taskItem",
                    "attrs": {"checked": item.get("checked", False)},
                    "content": [{"type": "paragraph", "content": [_text_node(item["text"])]}],
                }
                for item in block["items"]
            ],
        }
    if kind == "list":
        list_type = "orderedList" if block.get("ordered") else "bulletList"
        return {
            "type": list_type,
            "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [_text_node(item)]}]}
                for item in block["items"]
            ],
        }
    return {"type": "paragraph", "content": [_text_node(block["text"])]}


def markdown_to_html(markdown: str) -> str:
    return _blocks_to_html(markdown_to_blocks(markdown))


def markdown_to_prosemirror(markdown: str) -> dict:
    blocks = markdown_to_blocks(markdown)
    return {
        "type": "doc",
        "content": [_block_to_prosemirror(block) for block in blocks] or [{"type": "paragraph"}],
    }


def regenerate_section_body(
    provider: ResolvedAIProvider,
    heading: str,
    prompt: str,
    current_body: str,
) -> tuple[str | None, str | None]:
    """Rewrite one section's body to better satisfy its prompt.

    Unlike ``generate_sections`` this has no source document: it polishes the
    section's own current content. Returns ``(markdown, error)``.
    """
    client = _client(provider)
    system = (
        f"You are refining one section of a technical document: {heading}.\n"
        f"Instructions for this section: {prompt}\n"
        "Rewrite the existing content below so it better satisfies those instructions: "
        "fix structure, expand thin points, and keep any identifiers, endpoints, facts and "
        "dates that are already present. Return only the improved body as Markdown — do not "
        "repeat the heading."
    )
    try:
        completion = client.chat.completions.create(
            model=provider.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": current_body or "(empty section)"},
            ],
        )
        body = (completion.choices[0].message.content or "").strip()
        if not body:
            return None, "The model returned an empty section."
        return body, None
    except Exception as e:
        log_exception(e)
        return None, f"Regeneration failed: {e.__class__.__name__}"


def generate_sections(
    provider: ResolvedAIProvider,
    sections: list[dict],
    source: str,
    *,
    include_html: bool = True,
    include_json: bool = True,
) -> dict:
    """Generate every requested section from ``source``.

    Returns ``{"sections": [...], "source_truncated": bool}``. Each section
    carries ``key``, ``name``, ``markdown``, ``html``, ``json`` and an optional
    ``error`` — a failed section does not fail the batch.
    """
    if not source or not source.strip():
        raise SectionGenerationError("A source document is required", code="empty_source")
    if not sections:
        raise SectionGenerationError("No sections to generate", code="empty_template")

    client = _client(provider)
    prepared, truncated = _prepare_source(client, provider.model, source)

    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_REQUESTS, len(sections))) as pool:
        results = list(pool.map(lambda section: _generate_one(provider, section, prepared), sections))

    # Preserve the template order regardless of completion order.
    order = {section["key"]: index for index, section in enumerate(sections)}
    results.sort(key=lambda item: order.get(item["key"], 0))

    for item in results:
        if item.get("error"):
            item["html"] = ""
            item["json"] = None
            continue
        if include_html:
            item["html"] = markdown_to_html(item["markdown"])
        if include_json:
            item["json"] = markdown_to_prosemirror(item["markdown"])

    return {"sections": results, "source_truncated": truncated}

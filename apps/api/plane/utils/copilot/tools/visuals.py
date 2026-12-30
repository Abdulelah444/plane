# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""visuals Copilot tools: one tool that writes a Mermaid diagram, a chart or an
interactive HTML document into a work item, a page, a comment or a template section.

The tool is ``insert_visual``. It supersedes ``insert_html_block``, which is kept
below as a thin, deprecated alias (``kind: "html"``) so flows saved before the
rename keep working; new flows should call ``insert_visual``. ``insert_html_block``
is deliberately **not** declared by the ``work_items`` area any more — it lives
here beside the tool it aliases, and both are switched off by the same write
switches that govern a visual's targets.

Every write goes through :func:`plane.utils.copilot.visuals.render_visual_block`,
the single builder the template renderer and the chat's place action also use, so
a visual is byte-identical whatever wrote it.
"""

from __future__ import annotations

import html

from plane.utils.copilot.base import Tool, registry
from plane.utils.copilot._helpers import (
    _can_edit_page,
    _issue_identifier,
    _resolve_issue,
    _resolve_page,
)
from plane.utils.copilot.visuals import (
    PREPARE_MODE,
    VISUAL_TARGETS,
    VisualError,
    block_end_index,
    build_payload,
    kind_of_visual,
    render_visual_block,
    summary_of_payload,
)

TARGETS = VISUAL_TARGETS

#: The anchor modes. ``replace`` is explicit (never the default) and, like every
#: visual write, reversible through undo — so a wrong replace is one click back.
_APPEND = "append"
_REPLACE = "replace"
_AFTER_BLOCK = "after_block"


# ---------------------------------------------------------------------------
# Anchors
# ---------------------------------------------------------------------------


def _resolve_anchor(anchor) -> tuple[str, str | None]:
    """``(mode, block_id)`` for the tool's ``anchor`` argument.

    ``None``/``"append"`` appends, ``"replace"`` replaces the whole body, and
    ``{"after_block": "blk-…"}`` (or a bare ``blk-…`` string) inserts just after
    that block. Anything else is refused.
    """
    if anchor is None or anchor == "":
        return _APPEND, None
    if isinstance(anchor, str):
        text = anchor.strip()
        if text in ("", _APPEND):
            return _APPEND, None
        if text == _REPLACE:
            return _REPLACE, None
        if text.startswith("blk-"):
            return _AFTER_BLOCK, text
        raise VisualError('`anchor` must be "append", "replace", or {"after_block": "<blockId>"}.')
    if isinstance(anchor, dict):
        block_id = str(anchor.get("after_block") or "").strip()
        if not block_id:
            raise VisualError('`anchor.after_block` needs the id of an existing block (e.g. "blk-1a2b3c4d5e").')
        return _AFTER_BLOCK, block_id
    raise VisualError('`anchor` must be "append", "replace", or {"after_block": "<blockId>"}.')


def _splice(existing: str, block: str, mode: str, block_id: str | None) -> str:
    """Place ``block`` in ``existing`` per the resolved anchor mode."""
    existing = existing or ""
    if mode == _REPLACE:
        return block
    if mode == _AFTER_BLOCK:
        end = block_end_index(existing, block_id or "")
        if end is None:
            raise VisualError(
                f"There is no block with id “{block_id}” in this document. "
                'Read the document first to find its block ids, or use anchor "append".'
            )
        return f"{existing[:end]}{block}{existing[end:]}"
    return f"{existing}{block}"


# ---------------------------------------------------------------------------
# Target writers
# ---------------------------------------------------------------------------


def _save_issue_visual(issue, block: str, mode: str, block_id: str | None, user) -> None:
    from crum import set_current_user
    from plane.utils.content_validator import validate_html_content

    combined = _splice(issue.description_html, block, mode, block_id)
    is_valid, message, clean_html = validate_html_content(combined)
    if not is_valid:
        raise VisualError(f"The description was rejected: {message}")
    set_current_user(user)
    try:
        issue.description_html = clean_html or combined
        issue.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(None)


def _save_page_visual(page, block: str, mode: str, block_id: str | None, user) -> None:
    from crum import set_current_user
    from plane.utils.content_validator import validate_html_content

    combined = _splice(page.description_html, block, mode, block_id)
    is_valid, message, clean_html = validate_html_content(combined)
    if not is_valid:
        raise VisualError(f"The page body was rejected: {message}")
    set_current_user(user)
    try:
        page.description_html = clean_html or combined
        page.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(None)


def _execute_into_comment(user, slug, args, project, project_id, block: str) -> dict:
    """Write the visual as the whole body of a new comment.

    Reuses the area's own comment writers — the exact handlers ``add_work_item_comment``
    and ``add_page_comment`` run — so authorship, sanitizing, the empty check and
    activity all behave as they do for a plain comment.
    """
    from plane.utils.copilot.tools.comments import _execute_add_work_item_comment
    from plane.utils.copilot.tools.pages import _execute_add_page_comment

    caption = (args.get("caption") or "").strip()
    body = f"{block}<p>{html.escape(caption)}</p>" if caption else block
    page_ref = args.get("page_id")
    if page_ref and not args.get("identifier"):
        page_args = {"project_id": project_id, "page_id": page_ref, "comment_html": body}
        # Every page thread is a range or a spot: a visual has no caret context
        # of its own, so anchor it as a spot at the start of the page (unless
        # the caller named an anchor).
        if not any(args.get(key) for key in ("quoted_text", "prefix", "suffix", "spot")) and args.get("kind") != "spot":
            page = _resolve_page(user, slug, project_id, page_ref)
            if page is not None:
                context = (page.description_stripped or "").strip()
                if context:
                    page_args.update({"kind": "spot", "prefix": "", "suffix": context[:32]})
        return _execute_add_page_comment(user, slug, page_args, project, project_id)
    comment_args = {
        "project_id": project_id,
        "identifier": args.get("identifier") or "",
        "comment_html": body,
        "parent_id": args.get("parent_id"),
    }
    return _execute_add_work_item_comment(user, slug, comment_args, project, project_id)


def _execute_into_template_section(user, slug, args, project, project_id, block: str) -> dict:
    """Splice the visual into a template section inside an existing document.

    A template section is a heading plus a prompt; it has no body of its own until
    it is applied to a document. So this targets the section *as it stands in* a
    document (``identifier`` a work item, ``page_id`` a page, ``template_id`` and
    ``section_id`` naming the node). The new body is written with
    :func:`find_section_spans` so only that section moves.
    """
    from crum import set_current_user
    from plane.utils import copilot_template_admin
    from plane.utils.content_validator import validate_html_content
    from plane.utils.template_sections_html import find_section_spans

    template_ref = args.get("template_id") or args.get("template")
    if not template_ref:
        return {"error": "Name the template (template_id) whose section the visual goes into."}
    template = copilot_template_admin.resolve_template_ref(project, template_ref)
    if template is None:
        return {"error": f"There is no template “{template_ref}” in this project."}
    section_ref = args.get("section_id") or args.get("section")
    if not section_ref:
        return {"error": "Name the section (section_id: its id, key or heading)."}
    section = copilot_template_admin._resolve_section(template, section_ref)
    if section is None:
        return {"error": f"There is no section “{section_ref}” in “{template.name}”."}

    # The document the section lives in: a work item, or a page.
    if args.get("page_id"):
        document = _resolve_page(user, slug, project_id, args.get("page_id") or "")
        if document is None:
            return {"error": "Page not found or access denied"}
        if not _can_edit_page(document, user):
            return {"error": "Only the owner can edit a private page"}
        if document.is_locked:
            return {"error": "Page is locked"}
    else:
        document = _resolve_issue(user, slug, project_id, args.get("identifier") or "")
        if document is None:
            return {"error": "Work item not found or access denied"}

    current = document.description_html or ""
    spans = find_section_spans(current, template.id, [section.key])
    span = spans.get(section.key)
    if span is None:
        return {
            "error": (
                f"This document has no “{section.heading}” section yet. Apply the template to it first, "
                "then place the visual in the section."
            )
        }
    start, end = span
    node = current[start:end]
    body_start = node.find(">")
    body_end = node.rfind("</section>")
    if body_start == -1 or body_end == -1:
        return {"error": "The section is malformed and cannot be edited in place."}
    inner = node[body_start + 1 : body_end]
    close_heading = inner.find("</h2>")
    head = inner[: close_heading + len("</h2>")] if close_heading != -1 else ""
    body = inner[len(head) :]
    # An empty section body is just the skeleton's ``<p></p>``: replace it, so the
    # visual is not preceded by an empty paragraph. A section that already has
    # content keeps it and the visual goes after it.
    if body.strip() in ("", "<p></p>"):
        body = block
    else:
        body = f"{body}{block}"
    updated = f"{current[:start]}{node[: body_start + 1]}{head}{body}</section>{current[end:]}"

    is_valid, message, clean_html = validate_html_content(updated)
    if not is_valid:
        return {"error": f"The document was rejected: {message}"}

    set_current_user(user)
    try:
        document.description_html = clean_html or updated
        document.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(None)
    return {
        "id": str(document.id),
        "template": template.name,
        "section": section.heading,
        "placed": True,
    }


def _resolve_target(args) -> tuple[str, str]:
    """``(target, problem)`` — the target kind, with a message when it is missing."""
    target = str(args.get("target") or "").strip().lower()
    if not target:
        return "", "Name the target: work_item, page, comment or template_section."
    if target not in TARGETS:
        return "", f"`target` must be one of: {', '.join(TARGETS)} (got “{target}”)."
    return target, ""


def _execute_insert_visual(user, slug, args, project, project_id):
    """Write one visual into one of the targets, at the requested anchor.

    With ``mode: "prepare"`` it writes nothing and returns the block instead (see
    ``PREPARE_MODE``); that is the only path that does not touch a document.
    """
    from plane.utils.copilot.document_storage import store_document
    from plane.utils.copilot.tools.templates import _admin_problem

    target, problem = _resolve_target(args)
    if problem:
        return {"error": problem}

    try:
        payload = build_payload(
            args.get("kind"),
            mermaid=args.get("mermaid"),
            chart=args.get("chart"),
            html=args.get("html"),
            caption=args.get("caption") or "",
            title=args.get("title") or "",
        )
        mode, block_id = _resolve_anchor(args.get("anchor"))
        # A document too large to inline is written to this project's Vault here,
        # before the block is built, so the block only ever carries a reference.
        block = render_visual_block(payload, project=project, user=user)
    except VisualError as error:
        return {"error": str(error)}

    summary = summary_of_payload(payload)

    # "place, then know the bytes": the chat's Place action asks for the block and
    # writes it with the app's own issue store, so one builder still produces it.
    if str(args.get("mode") or "").strip().lower() == PREPARE_MODE:
        return {
            "kind": kind_of_visual(payload),
            "block": block,
            "visual": summary,
            "target": target,
            "prepared": True,
        }

    try:
        if target == "vault":
            # The document is already stored when it was too large to inline (see
            # ``render_visual_block`` -> ``split_large_document``). A document small
            # enough to live in its block is stored here, so "Save to Vault" saves
            # it whatever its size — and no block is written anywhere.
            ref = payload.get("ref")
            name = ""
            if not ref:
                if kind_of_visual(payload) != "html":
                    return {"error": "Only an HTML document can be saved to the Vault on its own."}
                stored = store_document(
                    project,
                    str(payload.get("html") or ""),
                    title=str(payload.get("caption") or payload.get("title") or "A visual from the copilot"),
                    user=user,
                )
                if "error" in stored:
                    return {"error": stored["error"]}
                ref, name = stored["ref"], stored.get("name") or ""
            return {
                "ref": ref,
                "name": name,
                "target": "vault",
                "visual": summary,
                "saved": True,
            }

        if target == "work_item":
            issue = _resolve_issue(user, slug, project_id, args.get("target_id") or args.get("identifier") or "")
            if issue is None:
                return {"error": "Work item not found or access denied"}
            _save_issue_visual(issue, block, mode, block_id, user)
            return {
                "id": str(issue.id),
                "identifier": _issue_identifier(issue),
                "target": "work_item",
                "visual": summary,
                "inserted": True,
            }

        if target == "page":
            page = _resolve_page(user, slug, project_id, args.get("target_id") or "")
            if page is None:
                return {"error": "Page not found or access denied"}
            if not _can_edit_page(page, user):
                return {"error": "Only the owner can edit a private page"}
            if page.is_locked:
                return {"error": "Page is locked"}
            _save_page_visual(page, block, mode, block_id, user)
            return {"id": str(page.id), "name": page.name, "target": "page", "visual": summary, "inserted": True}

        if target == "comment":
            page_ref = args.get("page_id")
            if page_ref and not args.get("identifier"):
                if not _resolve_page(user, slug, project_id, page_ref):
                    return {"error": "Page not found or access denied"}
            elif not _resolve_issue(user, slug, project_id, args.get("identifier") or ""):
                return {"error": "Work item not found or access denied"}
            result = _execute_into_comment(user, slug, args, project, project_id, block)
            if "error" in result:
                return result
            result["target"] = "comment"
            result["visual"] = summary
            return result

        # template_section authoring is a template write, so it is admin-gated
        # like the rest of the template area.
        if problem := _admin_problem(user, slug, project_id):
            return {"error": problem}
        result = _execute_into_template_section(user, slug, args, project, project_id, block)
        if "error" not in result:
            result["target"] = "template_section"
            result["visual"] = summary
        return result
    except VisualError as error:
        return {"error": str(error)}


def _execute_insert_html_block(user, slug, args, project, project_id):
    """The deprecated alias: ``insert_visual`` restricted to ``kind: "html"``.

    Older saved flows call ``insert_html_block`` with ``identifier``/``html``/
    ``caption``/``append``; this maps those onto ``insert_visual`` so they write
    the identical block, then go through the same undo snapshot.
    """
    anchor = args.get("anchor")
    if anchor is None:
        # The old boolean: False meant replace the whole description.
        anchor = _REPLACE if args.get("append") is False else _APPEND
    mapped = {
        **args,
        "target": "work_item",
        "target_id": args.get("target_id") or args.get("identifier"),
        "kind": "html",
        "html": args.get("html"),
        "anchor": anchor,
    }
    return _execute_insert_visual(user, slug, mapped, project, project_id)


# ---------------------------------------------------------------------------
# Approval-card descriptions
# ---------------------------------------------------------------------------


def _target_label(args) -> str:
    target = str(args.get("target") or "").strip()
    if target == "vault":
        return "the project Vault"
    if target == "work_item":
        return f"work item {args.get('target_id') or args.get('identifier') or ''}".strip()
    if target == "page":
        return f"page {args.get('target_id') or args.get('page_id') or ''}".strip()
    if target == "comment":
        where = args.get("identifier") or args.get("page_id") or "a work item"
        return f"a comment on {where}"
    if target == "template_section":
        section = args.get("section_id") or args.get("section") or ""
        return f"section “{section}” of a template" if section else "a template section"
    return "a document"


def _visual_kind_label(args) -> str:
    kind = str(args.get("kind") or "html").strip().lower()
    if kind == "mermaid":
        return "A Mermaid diagram"
    if kind == "chart":
        return "A chart"
    return "An HTML visual"


def _describe_insert_visual(user, slug, args):
    if str(args.get("mode") or "").strip().lower() == PREPARE_MODE:
        caption = (args.get("caption") or "").strip()
        what = _visual_kind_label(args)
        return f"Place {what.lower()}{f' “{caption}”' if caption else ''} in {_target_label(args)}"
    caption = (args.get("caption") or "").strip()
    what = _visual_kind_label(args)
    if caption:
        what = f"{what} “{caption}”"
    anchor = _resolve_anchor_safe(args.get("anchor"))
    placed = {"append": "", "replace": " (replacing the content)", "after_block": " after a block"}[anchor[0]]
    return f"{what} into {_target_label(args)}{placed}"


def _resolve_anchor_safe(anchor) -> tuple[str, str | None]:
    try:
        return _resolve_anchor(anchor)
    except VisualError:
        return _APPEND, None


def _describe_insert_html_block(user, slug, args):
    return f"An HTML visual into work item {args.get('identifier') or args.get('target_id') or ''}".strip()


def _activity_insert_visual(args, index, total):
    return f"Placing {_visual_kind_label(args).lower()} in {_target_label(args)}"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

_ANCHOR_SCHEMA = {
    "anyOf": [
        {"type": "string", "enum": ["append", "replace"]},
        {
            "type": "object",
            "properties": {
                "after_block": {
                    "type": "string",
                    "description": "The data-block-id (e.g. blk-1a2b3c4d5e) to insert just after",
                }
            },
            "required": ["after_block"],
        },
    ],
    "description": (
        'Where to place a work_item or page visual: "append" (default), "replace" the whole '
        'body, or {"after_block": "<blockId>"} to insert just after an existing block. '
        "A comment holds only the visual, and a template_section places it in that section's body."
    ),
}

_VISUAL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "insert_visual",
        "description": (
            "Write a visual into a work item, a page, a comment, or a template section. "
            'Pick `target`: "work_item" or "page" write the document body (description_html); '
            '"comment" posts the visual as a new comment (on a work item, or on a page with '
            '`page_id`); "template_section" places it inside one section of a template applied to '
            "a document. Pick `kind` and pass exactly the matching source: "
            '`mermaid` (a Mermaid diagram definition — "flowchart TD", "sequenceDiagram", …), '
            "`chart` (a chart spec the app draws: kind bar/line/pie/burndown, title, points), or "
            "`html` (a full interactive HTML document: its own styles, scripts and layout, shown in "
            "an isolated sandboxed frame, so a complete self-contained document is allowed and "
            "expected — not a snippet to drop into the page). Use it whenever the user asks to "
            "visualise, diagram, chart or embed an interactive document. The visual is stored as an "
            "editable block at the anchor you choose, and the change can be undone. Always pass a "
            "short `caption`: it is what readers who cannot run the visual (exports, search, the "
            "assistant re-reading the document) see instead of the source. Requires approval."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project id (UUID) or identifier"},
                "target": {
                    "type": "string",
                    "enum": list(TARGETS),
                    "description": (
                        "work_item | page | comment | template_section | vault (vault saves an HTML "
                        "document to the project Vault and writes no document)"
                    ),
                },
                "target_id": {
                    "type": "string",
                    "description": (
                        "The document: a work item UUID or PROJ-12, or a page id/name "
                        "(page targets). For comment/template_section see identifier/page_id."
                    ),
                },
                "kind": {"type": "string", "enum": ["mermaid", "chart", "html"]},
                "mermaid": {
                    "type": "string",
                    "description": (
                        'Required for kind "mermaid": the diagram source, starting with a keyword '
                        'such as "flowchart TD".'
                    ),
                },
                "chart": {
                    "type": "object",
                    "description": (
                        'Required for kind "chart": {kind: bar|line|pie|burndown, title, metricLabel, '
                        "points: [{key, name, value}], comparison?, summary?}."
                    ),
                },
                "html": {
                    "type": "string",
                    "description": 'Required for kind "html": a complete, self-contained interactive HTML document.',
                },
                "caption": {
                    "type": "string",
                    "description": "One short line saying what the visual shows (readers see this, never the source).",
                },
                "title": {"type": "string", "description": "Optional heading for the block (mermaid/html)."},
                "anchor": _ANCHOR_SCHEMA,
                "mode": {
                    "type": "string",
                    "enum": [PREPARE_MODE],
                    "description": (
                        "Only for the app's own place action: return the document block and write "
                        "nothing. The model never needs it."
                    ),
                },
                "identifier": {
                    "type": "string",
                    "description": "For target work_item/comment/template_section: the work item UUID or PROJ-12.",
                },
                "page_id": {
                    "type": "string",
                    "description": "For target comment/template_section on a page: the page id.",
                },
                "template_id": {
                    "type": "string",
                    "description": "For target template_section: the template id or name.",
                },
                "section_id": {
                    "type": "string",
                    "description": "For target template_section: the section's id, key or heading.",
                },
                "parent_id": {
                    "type": "string",
                    "description": "Optional, target comment: the comment UUID to reply to.",
                },
            },
            "required": ["project_id", "target", "kind"],
        },
    },
}

_HTML_BLOCK_SCHEMA = {
    "type": "function",
    "function": {
        "name": "insert_html_block",
        "description": (
            'Deprecated: use insert_visual with kind "html" (which also writes Mermaid diagrams '
            "and charts, into pages, comments and template sections). Write an HTML visual into a "
            "work item's description: any self-contained HTML the assistant can produce (a flow "
            "chart, a diagram, a small UI sketch), stored as a sandboxed block so scripts run only "
            "inside an isolated frame. Requires approval."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "identifier": {"type": "string"},
                "html": {"type": "string", "description": "A self-contained HTML fragment"},
                "caption": {
                    "type": "string",
                    "description": "One short line saying what the visual shows; always pass one.",
                },
                "append": {
                    "type": "boolean",
                    "description": "Append to the description (default) or replace it",
                },
                "anchor": _ANCHOR_SCHEMA,
            },
            "required": ["project_id", "identifier", "html"],
        },
    },
}

TOOLS = [
    Tool(
        name="insert_visual",
        tier="mutating",
        area="visuals",
        schema=_VISUAL_SCHEMA,
        execute=_execute_insert_visual,
        describe=_describe_insert_visual,
        activity_line=_activity_insert_visual,
    ),
    Tool(
        name="insert_html_block",
        tier="mutating",
        area="visuals",
        schema=_HTML_BLOCK_SCHEMA,
        execute=_execute_insert_html_block,
        describe=_describe_insert_html_block,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

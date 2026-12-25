# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""documents Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.utils.copilot._helpers import (
    _document_phrase,
    _resolve_issue,
    _resolve_project,
)
from plane.utils.copilot_text import (
    markdown_of_html,
)

def _run_extract_document_structure(user, slug, args):
    from plane.utils.copilot_document_structure import extract_document_structure
    from plane.utils.copilot_tasks_table import read_tasks_block

    # Resolve the document to its Markdown text, from whichever source the
    # caller named: a work item, a vault file, or a chat attachment.
    text = ""
    tasks_block = None
    if args.get("identifier"):
        issue = _resolve_issue(user, slug, args.get("project_id"), args.get("identifier", ""))
        if issue is None:
            return {"error": "Work item not found or access denied"}
        text = markdown_of_html(issue.description_html)
        tasks_block = read_tasks_block(issue)
    elif args.get("path"):
        from plane.utils import copilot_vault

        vault_project = _resolve_project(user, slug, args.get("project_id"))
        if vault_project is None:
            return {"error": "Project not found or access denied"}
        # Read the whole file, not a page: structure needs every heading.
        text = copilot_vault.vault_read_full_text(vault_project, args.get("path") or "") or ""
    elif args.get("attachment_id"):
        from plane.utils import copilot_attachment

        text = (
            copilot_attachment.read_attachment_full_text(
                user, slug, args.get("attachment_id") or ""
            )
            or ""
        )
    else:
        return {"error": "Name a document: `identifier`, `path`, or `attachment_id`."}

    if not text.strip() and not tasks_block:
        return {"error": "The document has no readable text."}

    structure = extract_document_structure(text, tasks_block)
    structure["source"] = {
        "identifier": args.get("identifier"),
        "path": args.get("path"),
        "attachment_id": args.get("attachment_id"),
    }
    return structure


def _run_read_attachment(user, slug, args):
    from plane.utils import copilot_attachment

    return copilot_attachment.read_attachment(
        user,
        slug,
        args.get("attachment_id") or "",
        section=args.get("section"),
        cursor=args.get("cursor"),
        offset=args.get("offset") or 0,
    )


def _describe_extract_document_structure(user, slug, args):
    return "Run extract_document_structure"


def _describe_read_attachment(user, slug, args):
    return "Run read_attachment"


def _activity_extract_document_structure(args, index, total):
    return "Extracting the document's structure"


_attachment_phrase = _document_phrase(name_key="attachment_id", path_key="path")


def _activity_read_attachment(args, index, total):
    return f"Reading {_attachment_phrase(args)}" + (f", part {index} of {total}" if total > 1 else "")


TOOLS = [
    Tool(
        name='extract_document_structure',
        tier="read",
        area='documents',
        schema={
            "type": "function",
            "function": {
                "name": "extract_document_structure",
                "description": (
                    "Reduce a document to the structure the copilot proposes from: "
                    "candidate modules (its headings, nested by level, each with a "
                    "one-line summary) and candidate tasks (the bullets under each "
                    "heading, plus any tasks table). Use this before proposing "
                    "modules or work items from a spec, plan or architecture doc, so "
                    "the proposal follows the document's own structure. Ephemeral: "
                    "nothing is created or saved. The source is a work item "
                    "(`project_id` + `identifier`), a vault file (`project_id` + "
                    "`path`), or a chat attachment (`attachment_id`)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "Project id (UUID) or identifier, e.g. OWNIT"},
                        "identifier": {
                            "type": "string",
                            "description": "A work item to read, e.g. TENANCY-4 or a UUID",
                        },
                        "path": {
                            "type": "string",
                            "description": "A vault file path, e.g. /Specs/Architecture.md",
                        },
                        "attachment_id": {
                            "type": "string",
                            "description": "A file attached to this conversation",
                        },
                    },
                    "required": ["project_id"],
                },
            },
            },
        run=_run_extract_document_structure,
        describe=_describe_extract_document_structure,
        activity_line=_activity_extract_document_structure,
    ),
    Tool(
        name='read_attachment',
        tier="read",
        area='documents',
        schema={
            "type": "function",
            "function": {
                "name": "read_attachment",
                "description": (
                    "Read a file the user dropped into the chat by its attachment "
                    "id, as clean Markdown/plain text (md, txt, html, csv, json, "
                    "pdf, docx). Returns an `outline` of every heading with its id "
                    "and size, and a page of text. When `truncated` is true, pass "
                    "`section` (a heading id or a unique name) or `cursor` to continue; "
                    "never claim something is absent before paging through the whole "
                    "file. `embedded_content` and `visible_text_small` mean the file "
                    "did parse (its detail was in hidden templates, scripts or binary "
                    "data), and `truncated_on_extract` marks a file cut off at the "
                    "extraction limit."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "attachment_id": {"type": "string", "description": "A file attached to this conversation"},
                        "section": {
                            "type": "string",
                            "description": "Optional heading id (h1, h2…) or unique name from the outline",
                        },
                        "cursor": {
                            "type": "string",
                            "description": "Cursor returned by a previous truncated page",
                        },
                        "offset": {"type": "integer", "description": "Character offset to continue from"},
                    },
                    "required": ["attachment_id"],
                },
            },
            },
        run=_run_read_attachment,
        describe=_describe_read_attachment,
        activity_line=_activity_read_attachment,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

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


def _resolve_document(user, slug, args):
    from plane.utils import copilot_documents

    return copilot_documents.resolve_document(user, slug, args.get("doc_id") or "")


def _run_document_outline(user, slug, args):
    from plane.utils import copilot_documents

    doc = _resolve_document(user, slug, args)
    if doc is None:
        return {"error": "That document could not be found in this conversation."}
    return {
        "document": str(doc.id),
        "name": doc.name,
        "size": doc.size,
        "outline": (
            doc.outline
            if isinstance(doc.outline, list) and doc.outline
            else copilot_documents.document_outline(doc.text)
        ),
    }


def _run_document_read(user, slug, args):
    from plane.utils import copilot_documents

    doc = _resolve_document(user, slug, args)
    if doc is None:
        return {"error": "That document could not be found in this conversation."}
    if args.get("cursor"):
        result = copilot_documents.read_cursor(doc.text, args.get("cursor") or "")
    else:
        result = copilot_documents.read_section(doc.text, args.get("section") or "")
    result["document"] = str(doc.id)
    result["name"] = doc.name
    return result


def _run_document_find(user, slug, args):
    from plane.utils import copilot_documents

    doc = _resolve_document(user, slug, args)
    if doc is None:
        return {"error": "That document could not be found in this conversation."}
    result = copilot_documents.find_in_document(doc.text, args.get("query") or "")
    result["document"] = str(doc.id)
    result["name"] = doc.name
    return result


def _run_document_quote(user, slug, args):
    from plane.utils import copilot_documents

    doc = _resolve_document(user, slug, args)
    if doc is None:
        return {"error": "That document could not be found in this conversation."}
    result = copilot_documents.quote_section(doc.text, args.get("section") or "")
    result["document"] = str(doc.id)
    result["name"] = doc.name
    return result


def _describe_document(user, slug, args):
    return {"document": str(args.get("doc_id") or "")}


def _prime_document(user, slug, args):
    """Resolve the document's name once, so the step line can name it."""
    from plane.utils import copilot_documents
    from plane.utils.copilot import _helpers

    if not isinstance(args, dict):
        return
    doc_id = str(args.get("doc_id") or "")
    name = copilot_documents.document_name_by_id(slug, doc_id)
    if name:
        _helpers._active_scope.setdefault("names", {})[("document", doc_id, slug)] = _helpers._clean_step_text(name)


def _document_ref(args):
    from plane.utils.copilot._helpers import _reference_name

    return _reference_name("document", (args or {}).get("doc_id"))


def _section_ref(args):
    from plane.utils.copilot._helpers import _clean_step_text

    section = _clean_step_text((args or {}).get("section"))
    return section[:60]


def _activity_document_outline(args, index, total):
    return f"Listing the outline of {_document_ref(args)}"


def _activity_document_read(args, index, total):
    section = _section_ref(args)
    doc = _document_ref(args)
    if section:
        return f'Reading "{section}" of {doc}'
    return f"Reading {doc}"


def _activity_document_find(args, index, total):
    query = (args or {}).get("query")
    query = str(query)[:60] if isinstance(query, str) else ""
    if query:
        return f'Finding "{query}" in {_document_ref(args)}'
    return f"Finding in {_document_ref(args)}"


def _activity_document_quote(args, index, total):
    section = _section_ref(args)
    if section:
        return f'Extracting "{section}" from {_document_ref(args)}'
    return f"Extracting a verbatim section of {_document_ref(args)}"


def _doc_tool(name, description, run, activity_line):
    return Tool(
        name=name,
        tier="read",
        area="documents",
        schema={
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "doc_id": {
                            "type": "string",
                            "description": "The document id (from the <documents> listing in context)",
                        },
                        "section": {
                            "type": "string",
                            "description": "An outline section id (h1…, s1…) or a unique section name",
                        },
                        "query": {"type": "string", "description": "Text to search the document for"},
                        "cursor": {
                            "type": "string",
                            "description": "A continuation cursor from a truncated `document_read` page",
                        },
                    },
                    "required": ["doc_id"],
                },
            },
        },
        run=run,
        describe=_describe_document,
        activity_line=activity_line,
        prime=_prime_document,
    )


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
    _doc_tool(
        "document_outline",
        "List the navigable sections of one stored document from this "
        "conversation: each has an id (h1… from headings, s1… from blank-line "
        "blocks), a name and a size. Always read a stored document's outline "
        "before reading it; never read front to back.",
        _run_document_outline,
        _activity_document_outline,
    ),
    _doc_tool(
        "document_read",
        "Read the exact text of one section of a stored document, by its outline "
        "id or a unique name. The text is verbatim — never paraphrased. When a "
        "page is truncated, continue with its cursor.",
        _run_document_read,
        _activity_document_read,
    ),
    _doc_tool(
        "document_find",
        "Find passages in a stored document that match a query. Exact-word "
        "matches are reported first; when none match, a meaning match is "
        "reported by word overlap, which is approximate — not semantic search. "
        "Each match carries its section id and a literal excerpt, so you can "
        "then read or quote that section.",
        _run_document_find,
        _activity_document_find,
    ),
    _doc_tool(
        "document_quote",
        "Copy one section of a stored document word for word. The result is "
        "marked verbatim: pass it through unchanged when the user asks you to "
        "copy text exactly, and never retype it from memory.",
        _run_document_quote,
        _activity_document_quote,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

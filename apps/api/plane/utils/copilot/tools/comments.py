# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""comments Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    CommentReaction,
    IssueComment,
    IssueCommentAnchor,
)
from plane.utils.copilot._helpers import (
    _is_project_admin,
    _issue_identifier,
    _resolve_issue,
)
from django.utils import timezone
from uuid import uuid4
from crum import set_current_user

def _execute_add_work_item_comment(user, slug, args, project, project_id):
    from plane.utils.content_validator import validate_html_content

    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {"error": "Work item not found or access denied"}
    is_valid, message, clean_html = validate_html_content(args.get("comment_html") or "")
    if not is_valid:
        return {"error": f"Comment rejected: {message}"}
    if not (clean_html or "").strip() or clean_html in ("<p></p>", ""):
        return {"error": "The comment is empty"}

    parent = None
    if args.get("parent_id"):
        parent = IssueComment.objects.filter(
            pk=args["parent_id"], issue_id=issue.id, deleted_at__isnull=True
        ).first()
        if parent is None:
            return {"error": "Parent comment not found on this work item"}

    set_current_user(user)
    try:
        comment = IssueComment.objects.create(
            project_id=project_id,
            workspace=project.workspace,
            issue=issue,
            comment_html=clean_html,
            actor=user,
            created_by=user,
            updated_by=user,
            parent=parent,
        )
    finally:
        set_current_user(None)
    return {"id": str(comment.id), "identifier": _issue_identifier(issue), "comment": "added"}


def _execute_add_anchored_comment(user, slug, args, project, project_id):
    from plane.utils.comment_mark_update import resolve_mark_update
    from plane.utils.comment_marks import MarkTargetError, parse_mark_targets
    from plane.utils.content_validator import validate_html_content

    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {"error": "Work item not found or access denied"}

    is_valid, message, clean_html = validate_html_content(args.get("comment_html") or "")
    if not is_valid:
        return {"error": f"Comment rejected: {message}"}
    if not (clean_html or "").strip() or clean_html in ("<p></p>", ""):
        return {"error": "The comment is empty"}

    # Build and validate the anchor before touching the database: the quoted
    # text must be present, and an explicit thread_id must be a plain id.
    thread_id = str(args.get("thread_id") or "").strip() or str(uuid4())
    mark = {
        "thread_id": thread_id,
        "quoted_text": args.get("quoted_text"),
        "prefix": args.get("prefix") or "",
        "suffix": args.get("suffix") or "",
        "target": args.get("target"),
    }
    try:
        (target,) = parse_mark_targets([mark])
    except MarkTargetError as error:
        return {"error": str(error)}

    # Place the mark first so a quote that cannot be found fails before any
    # comment is written; an unplaceable target becomes an orphaned thread.
    mark_result = resolve_mark_update(issue.description_html, {"marks": [mark]})
    if mark_result.is_error:
        return {"error": mark_result.error_message or "Could not place the comment"}

    set_current_user(user)
    try:
        comment = IssueComment.objects.create(
            project_id=project_id,
            workspace=project.workspace,
            issue=issue,
            comment_html=clean_html,
            actor=user,
            created_by=user,
            updated_by=user,
        )
        anchor = IssueCommentAnchor.objects.create(
            comment=comment,
            issue=issue,
            project_id=project_id,
            workspace=project.workspace,
            thread_id=target.thread_id,
            quoted_text=target.quoted_text,
            prefix=target.prefix,
            suffix=target.suffix,
            target=target.target,
            created_by=user,
            updated_by=user,
        )
        # A reply to an already-resolved thread inherits the resolve state.
        if target.thread_id:
            resolved_sibling = (
                IssueCommentAnchor.objects.filter(
                    issue_id=issue.id, thread_id=target.thread_id, resolved_at__isnull=False
                )
                .order_by("resolved_at")
                .first()
            )
            if resolved_sibling is not None:
                anchor.resolved_at = resolved_sibling.resolved_at
                anchor.resolved_by = resolved_sibling.resolved_by
                anchor.save(update_fields=["resolved_at", "resolved_by", "updated_at"])
        if mark_result.html is not None and mark_result.html != issue.description_html:
            issue.description_html = mark_result.html
            issue.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(None)

    placed = bool(mark_result.placed) and str(target.thread_id) in mark_result.placed
    return {
        "id": str(comment.id),
        "identifier": _issue_identifier(issue),
        "thread_id": str(target.thread_id),
        "placed": placed,
    }


def _execute_resolve_thread(user, slug, args, project, project_id):
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {"error": "Work item not found or access denied"}
    thread_id = args.get("thread_id")
    try:
        from uuid import UUID

        UUID(str(thread_id))
    except (TypeError, ValueError):
        return {"error": "Thread not found"}

    anchors = IssueCommentAnchor.objects.filter(issue_id=issue.id, thread_id=str(thread_id))
    if not anchors.exists():
        return {"error": "Thread not found"}

    resolve = bool(args.get("resolve", True))
    updated_at = timezone.now()
    anchors.update(
        resolved_at=updated_at if resolve else None,
        resolved_by=user if resolve else None,
        updated_at=updated_at,
    )
    return {
        "identifier": _issue_identifier(issue),
        "thread_id": str(thread_id),
        "resolved": resolve,
        "comment_count": anchors.count(),
    }


def _run_list_threads(user, slug, args):
    issue = _resolve_issue(user, slug, args.get("project_id"), args.get("identifier", ""))
    if issue is None:
        return {"error": "Work item not found or access denied"}
    # Group anchors by thread_id. Anchors are read oldest-first so the first
    # seen in each group is its root comment (the one that carries the quote).
    anchors = list(IssueCommentAnchor.objects.filter(issue_id=issue.id).order_by("created_at"))
    grouped: dict[str, list[IssueCommentAnchor]] = {}
    for anchor in anchors:
        grouped.setdefault(str(anchor.thread_id), []).append(anchor)
    threads = []
    for thread_id, group in grouped.items():
        root = group[0]
        latest = max(group, key=lambda anchor: anchor.created_at)
        threads.append(
            {
                "thread_id": thread_id,
                "quoted_text": root.quoted_text,
                "target": root.target,
                "resolved": any(anchor.resolved_at is not None for anchor in group),
                "comment_count": len(group),
                "last_comment_at": latest.created_at.isoformat(),
            }
        )
    threads.sort(key=lambda thread: thread["last_comment_at"], reverse=True)
    return {"identifier": _issue_identifier(issue), "threads": threads}


def _resolve_comment(user, slug, project_id, identifier, comment_id):
    """A non-deleted comment on the work item, or None."""
    issue = _resolve_issue(user, slug, project_id, identifier)
    if issue is None:
        return None, None
    comment = IssueComment.objects.filter(
        pk=comment_id, issue_id=issue.id, deleted_at__isnull=True
    ).first()
    if comment is None:
        return issue, None
    return issue, comment


def _can_modify_comment(user, slug, project_id, comment):
    """The comment's author or a project admin may edit/delete it."""
    return comment.actor_id == user.id or _is_project_admin(user, slug, project_id)


def _execute_edit_work_item_comment(user, slug, args, project, project_id):
    from plane.utils.content_validator import validate_html_content

    issue, comment = _resolve_comment(user, slug, project_id, args.get("identifier", ""), args.get("comment_id", ""))
    if comment is None:
        return {"error": "Comment not found or access denied"}
    if not _can_modify_comment(user, slug, project_id, comment):
        return {"error": "Only the comment author or a project admin can edit this comment"}

    is_valid, message, clean_html = validate_html_content(args.get("comment_html") or "")
    if not is_valid:
        return {"error": f"Comment rejected: {message}"}
    if not (clean_html or "").strip() or clean_html in ("<p></p>", ""):
        return {"error": "The comment is empty"}

    set_current_user(user)
    try:
        comment.comment_html = clean_html
        comment.edited_at = timezone.now()
        comment.save()
    finally:
        set_current_user(None)
    return {"id": str(comment.id), "identifier": _issue_identifier(issue), "edited": True}


def _execute_delete_work_item_comment(user, slug, args, project, project_id):
    issue, comment = _resolve_comment(user, slug, project_id, args.get("identifier", ""), args.get("comment_id", ""))
    if comment is None:
        return {"error": "Comment not found or access denied"}
    if not _can_modify_comment(user, slug, project_id, comment):
        return {"error": "Only the comment author or a project admin can delete this comment"}

    comment_id = str(comment.id)
    set_current_user(user)
    try:
        comment.delete()
    finally:
        set_current_user(None)
    return {"id": comment_id, "identifier": _issue_identifier(issue), "deleted": True}


def _execute_add_comment_attachment(user, slug, args, project, project_id):
    """Attach a stored file (vault or chat) to a comment, like the comment box does.

    The app's comment box uploads into a ``COMMENT_DESCRIPTION`` asset bound to
    the comment and inserts the file's URL in the body; this links the same
    bytes through the same asset shape, and appends the reference to the
    comment's HTML so anyone reading the comment sees the file.
    """
    from plane.utils import copilot_assets
    from plane.utils.content_validator import validate_html_content

    issue, comment = _resolve_comment(user, slug, project_id, args.get("identifier", ""), args.get("comment_id", ""))
    if comment is None:
        return {"error": "Comment not found or access denied"}
    if not _can_modify_comment(user, slug, project_id, comment):
        return {"error": "Only the comment author or a project admin can attach a file to this comment"}

    info = copilot_assets.resolve_file(
        user,
        slug,
        project,
        args.get("source"),
        vault_path=args.get("vault_path") or "",
        attachment_id=args.get("attachment_id") or "",
    )
    if info.get("error"):
        return info

    set_current_user(user)
    try:
        asset = copilot_assets.comment_attachment(user, project, comment, info)
        reference = copilot_assets.asset_reference(asset)
        # The comment body links the file the way the editor does, then goes
        # through the same sanitizer every comment save uses.
        appended = f'{comment.comment_html or ""}<p><a href="{reference["url"]}">{reference["name"]}</a></p>'
        is_valid, message, clean_html = validate_html_content(appended)
        if not is_valid:
            asset.delete()
            return {"error": f"Comment rejected: {message}"}
        comment.comment_html = clean_html or appended
        comment.edited_at = timezone.now()
        comment.save()
    finally:
        set_current_user(None)

    return {
        "id": str(comment.id),
        "identifier": _issue_identifier(issue),
        "asset_id": reference["asset_id"],
        "url": reference["url"],
        "attached": reference["name"],
    }


def _execute_add_work_item_comment_reaction(user, slug, args, project, project_id):
    issue, comment = _resolve_comment(user, slug, project_id, args.get("identifier", ""), args.get("comment_id", ""))
    if comment is None:
        return {"error": "Comment not found or access denied"}
    reaction = (args.get("reaction") or "").strip()
    if not reaction:
        return {"error": "A reaction is required"}

    set_current_user(user)
    try:
        _, created = CommentReaction.objects.get_or_create(
            comment=comment,
            actor=user,
            reaction=reaction,
            defaults={
                "project_id": project_id,
                "workspace": project.workspace,
                "created_by": user,
                "updated_by": user,
            },
        )
    finally:
        set_current_user(None)
    return {"comment_id": str(comment.id), "reaction": reaction, "created": created}


def _execute_remove_work_item_comment_reaction(user, slug, args, project, project_id):
    issue, comment = _resolve_comment(user, slug, project_id, args.get("identifier", ""), args.get("comment_id", ""))
    if comment is None:
        return {"error": "Comment not found or access denied"}
    reaction = (args.get("reaction") or "").strip()
    removed = CommentReaction.objects.filter(comment_id=comment.id, actor=user, reaction=reaction).delete()
    return {"comment_id": str(comment.id), "reaction": reaction, "removed": removed}


def _describe_edit_work_item_comment(user, slug, args):
    return f"Edit a comment on {args.get('identifier', 'the work item')}"


def _describe_delete_work_item_comment(user, slug, args):
    return f"Delete a comment on {args.get('identifier', 'the work item')} permanently"


def _describe_add_comment_attachment(user, slug, args):
    what = args.get("vault_path") or args.get("attachment_id") or "a file"
    return f"Attach {what} to a comment on {args.get('identifier', 'the work item')}"


def _describe_add_work_item_comment_reaction(user, slug, args):
    return f"React “{args.get('reaction', '')}” to a comment on {args.get('identifier', 'the work item')}"


def _describe_remove_work_item_comment_reaction(user, slug, args):
    reaction = args.get("reaction", "")
    identifier = args.get("identifier", "the work item")
    return f"Remove the “{reaction}” reaction from a comment on {identifier}"


def _describe_add_work_item_comment(user, slug, args):
    return "Run add_work_item_comment"


def _describe_add_anchored_comment(user, slug, args):
    if args.get("thread_id"):
        return f"Reply to a comment thread on {args.get('identifier', 'the work item')}"
    quote = (args.get("quoted_text") or "").strip()
    preview = f" anchored to “{quote[:40]}{'…' if len(quote) > 40 else ''}”" if quote else ""
    return f"Comment on {args.get('identifier', 'the work item')}{preview}"


def _describe_resolve_thread(user, slug, args):
    return f"Resolve a comment thread on {args.get('identifier', 'the work item')}"


def _describe_list_threads(user, slug, args):
    return "Run list_threads"


def _activity_list_threads(args, index, total):
    return "Listing comment threads"


TOOLS = [
    Tool(
        name='add_work_item_comment',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "add_work_item_comment",
                "description": "Add a comment to a work item, or reply to an existing comment. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "comment_html": {"type": "string", "description": "The comment body as HTML"},
                        "parent_id": {
                            "type": "string",
                            "description": "Optional: the UUID of the comment to reply to",
                        },
                    },
                    "required": ["project_id", "identifier", "comment_html"],
                },
            },
            },
        execute=_execute_add_work_item_comment,
        describe=_describe_add_work_item_comment,
    ),
    Tool(
        name='add_anchored_comment',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "add_anchored_comment",
                "description": (
                    "Add a comment anchored to a quoted range of a work item's description. "
                    "Pass quoted_text exactly as it appears in the description, or pass a "
                    "structural target for a templated data block. Omit thread_id to open a "
                    "new thread; pass an existing thread_id to reply into it. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "comment_html": {"type": "string", "description": "The comment body as HTML"},
                        "quoted_text": {"type": "string", "description": "The exact text to anchor to"},
                        "thread_id": {"type": "string", "description": "Optional: reply into an existing thread"},
                        "prefix": {"type": "string", "description": "Optional text just before the quote"},
                        "suffix": {"type": "string", "description": "Optional text just after the quote"},
                        "target": {
                            "type": "object",
                            "description": "Optional structural anchor: {kind: card|row|field, id, fieldKey?}",
                        },
                    },
                    "required": ["project_id", "identifier", "comment_html", "quoted_text"],
                },
            },
            },
        execute=_execute_add_anchored_comment,
        describe=_describe_add_anchored_comment,
    ),
    Tool(
        name='resolve_thread',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "resolve_thread",
                "description": (
                    "Resolve (or reopen) a comment thread on a work item. Resolving marks every "
                    "comment in the thread resolved; reopening clears that. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "thread_id": {"type": "string"},
                        "resolve": {
                            "type": "boolean",
                            "description": "true to resolve, false to reopen (default true)",
                        },
                    },
                    "required": ["project_id", "identifier", "thread_id"],
                },
            },
            },
        execute=_execute_resolve_thread,
        describe=_describe_resolve_thread,
    ),
    Tool(
        name='list_threads',
        tier="read",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "list_threads",
                "description": (
                    "List a work item's comment threads, newest first. A thread groups every "
                    "anchored comment sharing a thread_id; each entry names its quoted text, "
                    "whether it is resolved, and how many comments it has. Threads are returned "
                    "as their own field, never mixed into the document text."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                    },
                    "required": ["project_id", "identifier"],
                },
            },
            },
        run=_run_list_threads,
        describe=_describe_list_threads,
        activity_line=_activity_list_threads,
    ),
    Tool(
        name='edit_work_item_comment',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "edit_work_item_comment",
                "description": (
                    "Edit the body of a work item comment (its comment_html). Only the comment's "
                    "author or a project admin can edit it. Pass the comment's id from "
                    "list_work_item_comments or read_work_item. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string", "description": "The work item UUID or PROJ-12 identifier"},
                        "comment_id": {"type": "string", "description": "The comment UUID"},
                        "comment_html": {"type": "string", "description": "The new comment body as HTML"},
                    },
                    "required": ["project_id", "identifier", "comment_id", "comment_html"],
                },
            },
            },
        execute=_execute_edit_work_item_comment,
        describe=_describe_edit_work_item_comment,
    ),
    Tool(
        name='delete_work_item_comment',
        tier="destructive",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "delete_work_item_comment",
                "description": (
                    "Delete a work item comment permanently (a soft delete). Only the comment's "
                    "author or a project admin can delete it. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "comment_id": {"type": "string"},
                    },
                    "required": ["project_id", "identifier", "comment_id"],
                },
            },
            },
        execute=_execute_delete_work_item_comment,
        describe=_describe_delete_work_item_comment,
    ),
    Tool(
        name='add_comment_attachment',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "add_comment_attachment",
                "description": (
                    "Attach a file to a work item comment, the way the comment box's upload does: "
                    "the file becomes a comment asset and a link to it is added to the comment body. "
                    "The bytes come from the project vault (source 'vault' + vault_path) or from a "
                    "file the user attached to this chat (source 'chat' + attachment_id). Upload it "
                    "to the vault first with vault_save_file when it is only in the chat. Only the "
                    "comment's author or a project admin can attach a file. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string", "description": "The work item UUID or PROJ-12 identifier"},
                        "comment_id": {"type": "string", "description": "The comment UUID"},
                        "source": {"type": "string", "enum": ["vault", "chat"]},
                        "vault_path": {
                            "type": "string",
                            "description": "The vault file path, when source is 'vault'",
                        },
                        "attachment_id": {
                            "type": "string",
                            "description": "The chat attachment id, when source is 'chat'",
                        },
                    },
                    "required": ["project_id", "identifier", "comment_id", "source"],
                },
            },
            },
        execute=_execute_add_comment_attachment,
        describe=_describe_add_comment_attachment,
    ),
    Tool(
        name='add_work_item_comment_reaction',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "add_work_item_comment_reaction",
                "description": "Add a reaction to a work item comment, as the signed-in user. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "comment_id": {"type": "string"},
                        "reaction": {"type": "string", "description": "The emoji or reaction string"},
                    },
                    "required": ["project_id", "identifier", "comment_id", "reaction"],
                },
            },
            },
        execute=_execute_add_work_item_comment_reaction,
        describe=_describe_add_work_item_comment_reaction,
    ),
    Tool(
        name='remove_work_item_comment_reaction',
        tier="mutating",
        area='comments',
        schema={
            "type": "function",
            "function": {
                "name": "remove_work_item_comment_reaction",
                "description": "Remove the signed-in user's reaction from a work item comment. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "comment_id": {"type": "string"},
                        "reaction": {"type": "string"},
                    },
                    "required": ["project_id", "identifier", "comment_id", "reaction"],
                },
            },
            },
        execute=_execute_remove_work_item_comment_reaction,
        describe=_describe_remove_work_item_comment_reaction,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

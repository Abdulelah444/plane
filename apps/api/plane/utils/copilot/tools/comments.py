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
    _resolve_page,
)
from plane.utils.copilot.mentions import (
    MENTION_PROPERTIES,
    append_mentions,
    mentions_clause,
    resolve_mentions,
    validate_mentions,
)
from django.utils import timezone
from uuid import uuid4
from crum import set_current_user


def _with_mentions(user, slug, project_id, args, clean_html):
    """``(html, error)``: the sanitised body plus the mention chips the call names."""
    mention_ids, error = resolve_mentions(slug, project_id, args)
    if error:
        return None, error
    if not mention_ids:
        return clean_html, None
    from plane.utils.content_validator import validate_html_content

    with_chips = append_mentions(clean_html, mention_ids)
    is_valid, message, sanitised = validate_html_content(with_chips)
    if not is_valid:
        return None, f"Comment rejected: {message}"
    if "<mention-component" not in (sanitised or ""):
        return None, "The mention could not be kept in the comment"
    return sanitised or with_chips, None


def _queue_issue_comment_activity(user, project, issue, comment, activity_type, current_instance=None):
    """Queue the app's own comment activity + notification task (never inline)."""
    import json

    from django.conf import settings

    from plane.bgtasks.issue_activities_task import issue_activity

    origin = getattr(settings, "WEB_URL", None) or getattr(settings, "APP_BASE_URL", None)
    issue_activity.delay(
        type=activity_type,
        requested_data=json.dumps({"id": str(comment.id), "comment_html": comment.comment_html or ""}, default=str),
        current_instance=current_instance,
        actor_id=str(user.id),
        issue_id=str(issue.id),
        project_id=str(project.id),
        epoch=int(timezone.now().timestamp()),
        subscriber=True,
        notification=True,
        origin=origin,
    )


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

    clean_html, error = _with_mentions(user, slug, project_id, args, clean_html)
    if error:
        return {"error": error}

    parent = None
    if args.get("parent_id"):
        parent = IssueComment.objects.filter(pk=args["parent_id"], issue_id=issue.id, deleted_at__isnull=True).first()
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
    _queue_issue_comment_activity(user, project, issue, comment, "comment.activity.created")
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

    clean_html, error = _with_mentions(user, slug, project_id, args, clean_html)
    if error:
        return {"error": error}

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

    _queue_issue_comment_activity(user, project, issue, comment, "comment.activity.created")
    placed = bool(mark_result.placed) and str(target.thread_id) in mark_result.placed
    return {
        "id": str(comment.id),
        "identifier": _issue_identifier(issue),
        "thread_id": str(target.thread_id),
        "placed": placed,
    }


def _target_kind(args) -> str:
    kind = str((args or {}).get("target_kind") or "work_item").strip().lower()
    return "page" if kind in ("page", "pages") else "work_item"


def _page_for_threads(user, slug, project_id, args):
    return _resolve_page(user, slug, project_id, args.get("page_id") or "")


def _page_thread_entries(page):
    """Every page thread group: ``{thread_id: {comments, quoted_text, anchored, spot, resolved}}``.

    A thread groups every comment sharing ``thread_id`` — the flat primary
    anchor/general thread, or one of the comment's ``extra_anchors``. Grouping
    mirrors the app's thread-resolve route (views/page/comment.py).
    """
    from plane.db.models import PageComment

    groups: dict[str, dict] = {}
    comments = (
        PageComment.objects.filter(page_id=page.id, deleted_at__isnull=True)
        .select_related("actor")
        .order_by("created_at")
    )
    for comment in comments:
        anchors = []
        first_kind = getattr(comment, "anchor_kind", None)
        if comment.thread_id and (comment.quoted_text or first_kind == "spot"):
            anchors.append(
                {
                    "thread_id": comment.thread_id,
                    "kind": first_kind or "range",
                    "quoted_text": comment.quoted_text,
                    "resolved_at": comment.resolved_at,
                }
            )
        for extra in comment.extra_anchors or []:
            if isinstance(extra, dict) and extra.get("thread_id"):
                anchors.append(
                    {
                        "thread_id": extra.get("thread_id"),
                        "kind": extra.get("kind") or "range",
                        "quoted_text": extra.get("quoted_text") or "",
                        "resolved_at": extra.get("resolved_at"),
                    }
                )
        if comment.thread_id and not anchors:
            # A legacy general discussion comment: its own thread id, no anchor.
            anchors.append(
                {
                    "thread_id": comment.thread_id,
                    "kind": None,
                    "quoted_text": "",
                    "resolved_at": comment.resolved_at,
                }
            )
        for anchor in anchors:
            thread_id = str(anchor["thread_id"])
            group = groups.setdefault(
                thread_id,
                {"comments": [], "quoted_text": "", "anchored": False, "spot": False, "resolved": False},
            )
            if comment not in group["comments"]:
                group["comments"].append(comment)
            kind = anchor.get("kind")
            if kind in ("range", "spot") or anchor.get("quoted_text"):
                group["anchored"] = True
                if kind == "spot":
                    group["spot"] = True
                elif anchor.get("quoted_text") and not group["quoted_text"]:
                    group["quoted_text"] = anchor["quoted_text"]
            if anchor.get("resolved_at") or comment.resolved_at:
                group["resolved"] = True
    return groups


def _page_thread_summary(thread_id, group):
    comments = group["comments"]
    latest = max(comments, key=lambda comment: comment.created_at)
    authors = []
    for comment in comments:
        actor = getattr(comment, "actor", None)
        name = (getattr(actor, "display_name", "") or "").strip() or getattr(actor, "email", None)
        if name and name not in authors:
            authors.append(name)
    return {
        "thread_id": thread_id,
        "quoted_text": group["quoted_text"] if group["anchored"] and not group["spot"] else None,
        "anchored": group["anchored"],
        "spot": group["spot"],
        "resolved": group["resolved"],
        "comment_count": len(comments),
        "participants": authors,
        "last_comment_at": latest.created_at.isoformat(),
    }


def _execute_resolve_thread(user, slug, args, project, project_id):
    if _target_kind(args) == "page":
        from plane.utils.copilot.tools.pages import _execute_set_page_comment_resolved

        return _execute_set_page_comment_resolved(user, slug, args, project, project_id)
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
    if _target_kind(args) == "page":
        page = _page_for_threads(user, slug, args.get("project_id"), args)
        if page is None:
            return {"error": "Page not found or access denied"}
        groups = _page_thread_entries(page)
        threads = [_page_thread_summary(thread_id, group) for thread_id, group in groups.items()]
        threads.sort(key=lambda thread: thread["last_comment_at"], reverse=True)
        return {"page_id": str(page.id), "threads": threads}

    issue = _resolve_issue(user, slug, args.get("project_id"), args.get("identifier", ""))
    if issue is None:
        return {"error": "Work item not found or access denied"}
    # Group anchors by thread_id. Anchors are read oldest-first so the first
    # seen in each group is its root comment (the one that carries the quote).
    anchors = list(
        IssueCommentAnchor.objects.filter(issue_id=issue.id).select_related("comment__actor").order_by("created_at")
    )
    grouped: dict[str, list[IssueCommentAnchor]] = {}
    for anchor in anchors:
        grouped.setdefault(str(anchor.thread_id), []).append(anchor)
    threads = []
    for thread_id, group in grouped.items():
        root = group[0]
        latest = max(group, key=lambda anchor: anchor.created_at)
        participants = []
        for anchor in group:
            actor = getattr(getattr(anchor, "comment", None), "actor", None)
            name = (getattr(actor, "display_name", "") or "").strip() or getattr(actor, "email", None)
            if name and name not in participants:
                participants.append(name)
        threads.append(
            {
                "thread_id": thread_id,
                "quoted_text": root.quoted_text,
                "target": root.target,
                "anchored": True,
                "resolved": any(anchor.resolved_at is not None for anchor in group),
                "comment_count": len(group),
                "participants": participants,
                "last_comment_at": latest.created_at.isoformat(),
            }
        )
    threads.sort(key=lambda thread: thread["last_comment_at"], reverse=True)
    return {"identifier": _issue_identifier(issue), "threads": threads}


def _execute_reply_to_thread(user, slug, args, project, project_id):
    """Add a comment to an existing thread on a work item or a page."""
    from plane.utils.content_validator import validate_html_content

    thread_id = str(args.get("thread_id") or "").strip()
    if not thread_id:
        return {"error": "A thread_id is required"}
    is_valid, message, clean_html = validate_html_content(args.get("comment_html") or "")
    if not is_valid:
        return {"error": f"Comment rejected: {message}"}
    if not (clean_html or "").strip() or clean_html in ("<p></p>", ""):
        return {"error": "The comment is empty"}
    clean_html, error = _with_mentions(user, slug, project_id, args, clean_html)
    if error:
        return {"error": error}

    if _target_kind(args) == "page":
        from plane.utils.copilot.tools.pages import _create_page_thread_reply

        return _create_page_thread_reply(user, slug, args, project, project_id, thread_id, clean_html)

    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {"error": "Work item not found or access denied"}
    try:
        from uuid import UUID

        UUID(thread_id)
    except (TypeError, ValueError):
        return {"error": "Thread not found"}
    anchors = list(IssueCommentAnchor.objects.filter(issue_id=issue.id, thread_id=thread_id).order_by("created_at"))
    if not anchors:
        return {"error": "Thread not found"}
    root = anchors[0]
    anchor_kwargs = {
        "thread_id": root.thread_id,
        "quoted_text": root.quoted_text,
        "prefix": root.prefix,
        "suffix": root.suffix,
        "target": root.target,
    }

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
            created_by=user,
            updated_by=user,
            **anchor_kwargs,
        )
        resolved_sibling = next((a for a in anchors if a.resolved_at is not None), None)
        if resolved_sibling is not None:
            anchor.resolved_at = resolved_sibling.resolved_at
            anchor.resolved_by = resolved_sibling.resolved_by
            anchor.save(update_fields=["resolved_at", "resolved_by", "updated_at"])
    finally:
        set_current_user(None)

    _queue_issue_comment_activity(user, project, issue, comment, "comment.activity.created")
    return {
        "id": str(comment.id),
        "identifier": _issue_identifier(issue),
        "thread_id": thread_id,
        "comment": "added",
    }


def _resolve_comment(user, slug, project_id, identifier, comment_id):
    """A non-deleted comment on the work item, or None."""
    issue = _resolve_issue(user, slug, project_id, identifier)
    if issue is None:
        return None, None
    comment = IssueComment.objects.filter(pk=comment_id, issue_id=issue.id, deleted_at__isnull=True).first()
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

    clean_html, error = _with_mentions(user, slug, project_id, args, clean_html)
    if error:
        return {"error": error}

    import json

    old_comment_html = comment.comment_html or ""
    set_current_user(user)
    try:
        comment.comment_html = clean_html
        comment.edited_at = timezone.now()
        comment.save()
    finally:
        set_current_user(None)
    _queue_issue_comment_activity(
        user,
        project,
        issue,
        comment,
        "comment.activity.updated",
        current_instance=json.dumps({"id": str(comment.id), "comment_html": old_comment_html}),
    )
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
    return f"Edit a comment on {args.get('identifier', 'the work item')}" + mentions_clause(user, slug, args)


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
    return f"Comment on {args.get('identifier', 'the work item')}" + mentions_clause(user, slug, args)


def _describe_add_anchored_comment(user, slug, args):
    if args.get("thread_id"):
        return f"Reply to a comment thread on {args.get('identifier', 'the work item')}" + mentions_clause(
            user, slug, args
        )
    quote = (args.get("quoted_text") or "").strip()
    preview = f" anchored to “{quote[:40]}{'…' if len(quote) > 40 else ''}”" if quote else ""
    return f"Comment on {args.get('identifier', 'the work item')}{preview}" + mentions_clause(user, slug, args)


def _describe_resolve_thread(user, slug, args):
    if _target_kind(args) == "page":
        verb = "Resolve" if args.get("resolve", True) else "Reopen"
        return f"{verb} a comment thread on page {args.get('page_id', '')}"
    return f"Resolve a comment thread on {args.get('identifier', 'the work item')}"


def _describe_list_threads(user, slug, args):
    if _target_kind(args) == "page":
        return f"List comment threads on page {args.get('page_id', '')}"
    return f"List comment threads on {args.get('identifier', 'the work item')}"


def _describe_reply_to_thread(user, slug, args):
    if _target_kind(args) == "page":
        where = f"page {args.get('page_id', '')}"
    else:
        where = str(args.get("identifier", "the work item"))
    return f"Reply to a comment thread on {where}" + mentions_clause(user, slug, args)


def _activity_list_threads(args, index, total):
    return "Listing comment threads"


def _activity_reply_to_thread(args, index, total):
    return "Replying to a comment thread"


def _validate_comment_mentions(user, slug, args):
    return validate_mentions(user, slug, args)


TOOLS = [
    Tool(
        name="add_work_item_comment",
        tier="mutating",
        area="comments",
        schema={
            "type": "function",
            "function": {
                "name": "add_work_item_comment",
                "description": (
                    "Add a comment to a work item, or reply to an existing comment. Pass mention_user_ids "
                    "or mentions to tag people: active project members are notified. Requires approval."
                ),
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
                        **MENTION_PROPERTIES,
                    },
                    "required": ["project_id", "identifier", "comment_html"],
                },
            },
        },
        execute=_execute_add_work_item_comment,
        describe=_describe_add_work_item_comment,
        validate=_validate_comment_mentions,
    ),
    Tool(
        name="add_anchored_comment",
        tier="mutating",
        area="comments",
        schema={
            "type": "function",
            "function": {
                "name": "add_anchored_comment",
                "description": (
                    "Add a comment anchored to a quoted range of a work item's description. "
                    "Pass quoted_text exactly as it appears in the description, or pass a "
                    "structural target for a templated data block. Omit thread_id to open a "
                    "new thread; pass an existing thread_id to reply into it. Pass mention_user_ids "
                    "or mentions to tag people: active project members are notified. Requires approval."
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
                        **MENTION_PROPERTIES,
                    },
                    "required": ["project_id", "identifier", "comment_html", "quoted_text"],
                },
            },
        },
        execute=_execute_add_anchored_comment,
        describe=_describe_add_anchored_comment,
        validate=_validate_comment_mentions,
    ),
    Tool(
        name="resolve_thread",
        tier="mutating",
        area="comments",
        schema={
            "type": "function",
            "function": {
                "name": "resolve_thread",
                "description": (
                    "Resolve (or reopen) a comment thread on a work item or a page. Pass target_kind "
                    "'work_item' with `identifier`, or 'page' with `page_id`. Resolving marks every "
                    "comment in the thread resolved; reopening clears that. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "target_kind": {
                            "type": "string",
                            "enum": ["work_item", "page"],
                            "description": "'work_item' (default) or 'page'",
                        },
                        "identifier": {"type": "string"},
                        "page_id": {"type": "string"},
                        "thread_id": {"type": "string"},
                        "resolve": {
                            "type": "boolean",
                            "description": "true to resolve, false to reopen (default true)",
                        },
                    },
                    "required": ["project_id", "thread_id"],
                },
            },
        },
        execute=_execute_resolve_thread,
        describe=_describe_resolve_thread,
    ),
    Tool(
        name="list_threads",
        tier="read",
        area="comments",
        schema={
            "type": "function",
            "function": {
                "name": "list_threads",
                "description": (
                    "List comment threads on a work item or a page, newest first. Pass target_kind "
                    "'work_item' with `identifier`, or 'page' with `page_id`. A thread groups every "
                    "comment sharing a thread_id; each entry names its quoted text, whether it is "
                    "resolved, whether it is anchored or a general discussion thread, its comment "
                    "count and participants. Threads are returned as their own field, never mixed "
                    "into the document text."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "target_kind": {
                            "type": "string",
                            "enum": ["work_item", "page"],
                            "description": "'work_item' (default) or 'page'",
                        },
                        "identifier": {"type": "string"},
                        "page_id": {"type": "string"},
                    },
                    "required": ["project_id"],
                },
            },
        },
        run=_run_list_threads,
        describe=_describe_list_threads,
        activity_line=_activity_list_threads,
    ),
    Tool(
        name="reply_to_thread",
        tier="mutating",
        area="comments",
        schema={
            "type": "function",
            "function": {
                "name": "reply_to_thread",
                "description": (
                    "Add a reply to an existing comment thread on a work item or a page. Pass "
                    "target_kind 'work_item' with `identifier`, or 'page' with `page_id`. A work item "
                    "thread's quote is reused; a page thread's range or spot anchor is reused (a spot "
                    "reply reuses the spot's prefix/suffix context; legacy unanchored threads still "
                    "accept replies). The copilot has no editor caret and never invents a selection. "
                    "Pass mention_user_ids or mentions to tag people: active project members are "
                    "notified. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "target_kind": {
                            "type": "string",
                            "enum": ["work_item", "page"],
                            "description": "'work_item' (default) or 'page'",
                        },
                        "identifier": {"type": "string"},
                        "page_id": {"type": "string"},
                        "thread_id": {"type": "string"},
                        "comment_html": {"type": "string", "description": "The reply body as HTML"},
                        **MENTION_PROPERTIES,
                    },
                    "required": ["project_id", "thread_id", "comment_html"],
                },
            },
        },
        execute=_execute_reply_to_thread,
        describe=_describe_reply_to_thread,
        activity_line=_activity_reply_to_thread,
        validate=_validate_comment_mentions,
    ),
    Tool(
        name="edit_work_item_comment",
        tier="mutating",
        area="comments",
        schema={
            "type": "function",
            "function": {
                "name": "edit_work_item_comment",
                "description": (
                    "Edit the body of a work item comment (its comment_html). Only the comment's "
                    "author or a project admin can edit it. Pass the comment's id from "
                    "list_work_item_comments or read_work_item. Pass mention_user_ids or mentions to "
                    "tag people in the edited body: active project members are notified. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string", "description": "The work item UUID or PROJ-12 identifier"},
                        "comment_id": {"type": "string", "description": "The comment UUID"},
                        "comment_html": {"type": "string", "description": "The new comment body as HTML"},
                        **MENTION_PROPERTIES,
                    },
                    "required": ["project_id", "identifier", "comment_id", "comment_html"],
                },
            },
        },
        execute=_execute_edit_work_item_comment,
        describe=_describe_edit_work_item_comment,
        validate=_validate_comment_mentions,
    ),
    Tool(
        name="delete_work_item_comment",
        tier="destructive",
        area="comments",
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
        name="add_comment_attachment",
        tier="mutating",
        area="comments",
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
        name="add_work_item_comment_reaction",
        tier="mutating",
        area="comments",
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
        name="remove_work_item_comment_reaction",
        tier="mutating",
        area="comments",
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

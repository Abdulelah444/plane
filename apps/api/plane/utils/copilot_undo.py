# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Undo for every Copilot write.

Each write tool registers a ``snapshot`` (the before/after state of the fields
it touches, captured around execution) and an ``inverse`` (a pure function that
maps ``(args, before, result)`` to a *plan* of concrete steps that reverse the
write, or ``{"undoable": false, "reason": …}``). The plan is stored on the
``CopilotProposal`` when the write is applied; the undo endpoint diffs the live
state against ``after_snapshot`` to detect a conflict, then applies the plan as
the acting user. ``apply_plan`` is the only place a plan becomes database
writes — the steps are a small, auditable DSL of entity-level reversals.

Adding or changing a write tool therefore touches two tables below:
``SNAPSHOT`` (how to read its before/after state) and ``INVERSE`` (how to turn
that state back). A tool that genuinely cannot be undone is listed in
``NOT_UNDOABLE`` with a one-line reason shown on its card.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from functools import partial
from typing import Callable

from django.db import transaction
from django.utils import timezone

from plane.utils.copilot._helpers import (
    _bulk_targets,
    _issue_identifier,
    _resolve_draft,
    _resolve_estimate_point,
    _resolve_intake_item,
    _resolve_issue,
    _resolve_label,
    _resolve_module,
    _resolve_notification,
    _resolve_page,
    _resolve_project,
    _resolve_quick_link,
    _resolve_state,
    _resolve_sticky,
    _resolve_view,
    _resolve_webhook,
    _resolve_workspace_project,
    _set_issue_assignees,
    _set_issue_labels,
)


def _plain(text: str) -> str:
    """A summary as plain text: only the characters every database can hold.

    Undo plans are stored as JSON, and a database whose encoding is not UTF-8 (a box seeded
    with SQL_ASCII) rejects the JSON form of typographic punctuation (``\u201c`` and the
    like) even when the value itself is fine. The summaries are sentences for a person, so
    the ASCII form reads the same.
    """
    return (
        str(text).encode("ascii", "replace").decode("ascii").replace("?", "'") if not str(text).isascii() else str(text)
    )


def _plan(steps: list[dict], summary: str) -> dict:
    return {"undoable": True, "steps": steps, "summary": _plain(summary)}


def _not_undoable(reason: str) -> dict:
    return {"undoable": False, "reason": reason}


@contextmanager
def _acting(user):
    """Run a block as ``user`` for authorship/activity via ``crum``."""
    from crum import get_current_user, set_current_user

    previous = get_current_user()
    set_current_user(user)
    try:
        yield
    finally:
        if previous is None:
            set_current_user(None)
        else:
            set_current_user(previous)


def _norm(value):
    """A JSON-safe rendering of a model value (dates/UUIDs become strings)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (date,)):
        return value.isoformat()
    return str(value)


def _fields_of(instance, names) -> dict:
    return {name: _norm(getattr(instance, name, None)) for name in names}


# ---------------------------------------------------------------------------
# Snapshot functions — ``(user, slug, args, project, project_id) -> dict``.
# Called before execute (``before``) and after execute (``after``). Anything the
# undo diff must compare has to live here, so a later edit of the same fields
# shows up as a conflict.
# ---------------------------------------------------------------------------

_ISSUE_FIELDS = (
    "name",
    "description_html",
    "priority",
    "state_id",
    "start_date",
    "target_date",
    "parent_id",
    "estimate_point_id",
)


def _issue_item(issue) -> dict:
    """The undo-relevant state of one work item."""
    from plane.db.models import CycleIssue, ModuleIssue

    module = (
        ModuleIssue.objects.filter(issue=issue, deleted_at__isnull=True).values_list("module_id", flat=True).first()
    )
    cycle = CycleIssue.objects.filter(issue=issue, deleted_at__isnull=True).values_list("cycle_id", flat=True).first()
    assignee_ids = [str(a) for a in issue.assignees.values_list("id", flat=True)]
    label_ids = [str(label_id) for label_id in issue.labels.values_list("id", flat=True)]
    return {
        "id": str(issue.id),
        "identifier": _issue_identifier(issue),
        "fields": _fields_of(issue, _ISSUE_FIELDS),
        "assignee_ids": assignee_ids,
        "label_ids": label_ids,
        "module_id": str(module) if module else None,
        "cycle_id": str(cycle) if cycle else None,
    }


def _resolve_issue_ids(user, slug, project_id, args) -> list[str]:
    error, identifiers = _bulk_targets(user, slug, project_id, args)
    if error:
        return []
    issue_ids: list[str] = []
    for raw in identifiers:
        issue = _resolve_issue(user, slug, project_id, str(raw))
        if issue is not None and str(issue.id) not in issue_ids:
            issue_ids.append(str(issue.id))
    return issue_ids


def _snap_update_work_item(user, slug, args, project, project_id):
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    return {"project_id": project_id, "items": [_issue_item(issue)]}


def _snap_update_work_items(user, slug, args, project, project_id):
    issue_ids = _resolve_issue_ids(user, slug, project_id, args)
    items = []
    from plane.db.models import Issue

    for issue_id in issue_ids:
        issue = Issue.objects.filter(pk=issue_id).first()
        if issue is not None:
            items.append(_issue_item(issue))
    return {"project_id": project_id, "items": items}


def _snap_work_item_description(user, slug, args, project, project_id):
    """The description a restore overwrites, so undo can write it back.

    Note the snapshot is shaped exactly like ``update_work_item``'s, which is
    what ``_inv_restore_issues`` and ``set_issues`` already understand.
    """
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    return {
        "project_id": project_id,
        "items": [
            {
                "id": str(issue.id),
                "fields": {
                    "description_html": issue.description_html,
                    "description_stripped": issue.description_stripped,
                    "description_json": issue.description_json or {},
                },
            }
        ],
    }


def _snap_issue_id(user, slug, project_id, identifier):
    issue = _resolve_issue(user, slug, project_id, identifier, include_archived=True)
    if issue is None:
        return None
    return {"id": str(issue.id), "archived": issue.archived_at is not None}


def _snap_single_archivable(user, slug, args, project, project_id, *, identifier_key):
    entry = _snap_issue_id(user, slug, project_id, args.get(identifier_key, ""))
    if entry is None:
        return {}
    return {"project_id": project_id, "ids": [entry["id"]], "archived": {entry["id"]: entry["archived"]}}


def _snap_bulk_issues(user, slug, args, project, project_id):
    issue_ids = _resolve_issue_ids(user, slug, project_id, args)
    from plane.db.models import Issue

    archived = {}
    for issue_id in issue_ids:
        issue = Issue.objects.filter(pk=issue_id).first()
        if issue is not None:
            archived[issue_id] = issue.archived_at is not None
    return {"project_id": project_id, "ids": issue_ids, "archived": archived}


def _snap_relation(user, slug, args, project, project_id):
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    related_ids = []
    for raw in args.get("identifiers") or []:
        target = _resolve_issue(user, slug, project_id, str(raw))
        if target is not None and target.id != issue.id and str(target.id) not in related_ids:
            related_ids.append(str(target.id))
    return {"issue_id": str(issue.id), "related_ids": related_ids, "relation_type": args.get("relation_type")}


def _snap_relation_remove(user, slug, args, project, project_id):
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    related = _resolve_issue(user, slug, project_id, args.get("related_identifier", ""))
    if issue is None or related is None:
        return {}
    return {
        "issue_id": str(issue.id),
        "related_id": str(related.id),
        "relation_type": args.get("relation_type") or "relates_to",
    }


def _snap_issue_keyed(user, slug, args, project, project_id):
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    return {"issue_id": str(issue.id), "reaction": args.get("reaction"), "user_ids": args.get("user_ids")}


def _snap_resolve_thread(user, slug, args, project, project_id):
    from plane.db.models import IssueCommentAnchor

    if str(args.get("target_kind") or "").strip().lower() == "page":
        return _snap_page_comment_thread(user, slug, args, project, project_id)
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    thread_id = str(args.get("thread_id") or "")
    anchors = IssueCommentAnchor.objects.filter(issue_id=issue.id, thread_id=thread_id)
    if not anchors.exists():
        return {}
    resolved = anchors.filter(resolved_at__isnull=False).exists()
    return {"issue_id": str(issue.id), "thread_id": thread_id, "resolved": resolved}


def _snap_create(user, slug, args, project, project_id):
    return {"project_id": project_id}


def _snap_module_archivable(user, slug, args, project, project_id, *, include_archived=False):
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "", include_archived=include_archived)
    if module is None:
        return {}
    return {
        "project_id": project_id,
        "ids": [str(module.id)],
        "archived": {str(module.id): module.archived_at is not None},
    }


def _snap_module_page(user, slug, args, project, project_id):
    """The module's linked page id, before or after a link/unlink."""
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {}
    return {
        "project_id": project_id,
        "items": [{"id": str(module.id), "fields": {"page_id": _norm(module.page_id)}}],
    }


def _snap_module_update(user, slug, args, project, project_id):
    from plane.db.models import ModuleMember

    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {}
    member_ids = [
        str(m)
        for m in ModuleMember.objects.filter(module=module, deleted_at__isnull=True).values_list("member_id", flat=True)
    ]
    return {
        "project_id": project_id,
        "items": [
            {
                "id": str(module.id),
                "fields": _fields_of(module, ("name", "description", "status", "lead_id", "start_date", "target_date")),
                "member_ids": member_ids,
            }
        ],
    }


def _snap_module_membership(user, slug, args, project, project_id):
    from plane.db.models import ModuleIssue

    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {}
    ids = _resolve_issue_ids(user, slug, project_id, args)
    present = [
        str(i)
        for i in ModuleIssue.objects.filter(module=module, issue_id__in=ids, deleted_at__isnull=True).values_list(
            "issue_id", flat=True
        )
    ]
    return {"project_id": project_id, "module_id": str(module.id), "ids": ids, "present": present}


def _snap_move_work_items(user, slug, args, project, project_id):
    from plane.db.models import ModuleIssue

    source = _resolve_module(user, slug, project_id, args.get("source_module_id") or "")
    target = _resolve_module(user, slug, project_id, args.get("target_module_id") or "")
    if source is None or target is None:
        return {}
    if args.get("identifiers") or args.get("scope"):
        ids = _resolve_issue_ids(user, slug, project_id, args)
    else:
        ids = [
            str(i)
            for i in ModuleIssue.objects.filter(module=source, deleted_at__isnull=True).values_list(
                "issue_id", flat=True
            )
        ]
    return {
        "project_id": project_id,
        "source_module_id": str(source.id),
        "target_module_id": str(target.id),
        "ids": ids,
    }


def _snap_page_update(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {}
    return {
        "project_id": project_id,
        "items": [{"id": str(page.id), "fields": _fields_of(page, ("name", "description_html"))}],
    }


def _snap_page_simple(user, slug, args, project, project_id, *, fields):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "", include_archived=True)
    if page is None:
        return {}
    return {"project_id": project_id, "items": [{"id": str(page.id), "fields": _fields_of(page, fields)}]}


def _snap_page_archivable(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "", include_archived=True)
    if page is None:
        return {}
    return {
        "project_id": project_id,
        "ids": [str(page.id)],
        "archived": {str(page.id): page.archived_at is not None},
    }


#: Everything ``update_project`` can change. Undo restores all of it (an
#: identifier change restores every work item's identifier with it, because the
#: identifier is the project's).
_PROJECT_FIELDS = (
    "name",
    "identifier",
    "description",
    "network",
    "timezone",
    "estimate_id",
    "module_view",
    "cycle_view",
    "issue_views_view",
    "page_view",
    "intake_view",
    "is_time_tracking_enabled",
    "default_state_id",
    "default_assignee_id",
    "project_lead_id",
    "emoji",
    "icon_prop",
)


def _snap_project_update(user, slug, args, project, project_id):
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "") or _resolve_project(
        user, slug, args.get("project_id") or ""
    )
    if project is None:
        return {}
    return {
        "project_id": str(project.id),
        "items": [{"id": str(project.id), "fields": _fields_of(project, _PROJECT_FIELDS)}],
    }


def _snap_move_to_project(user, slug, args, project, project_id):
    """The state a cross-project move has to be able to put back.

    For each item: its project, sequence and identifier, its workflow state and
    estimate, and every link the move may change (assignees, labels, cycle,
    module, parent). ``after`` is captured the same way post-move, so the undo
    endpoint notices an edit made to a moved item in the meantime. An item that
    no longer exists is kept as a marker rather than skipped, so the two
    snapshots always describe the same items (a vanished item reads as a change,
    not a shorter list).
    """
    from plane.db.models import Issue
    from plane.utils.copilot import transfer

    target = _resolve_project(user, slug, args.get("target_project_id") or "")
    if project is None or target is None:
        return {}
    # ``after`` is captured once the items live in the target, where resolving
    # them against the source project no longer finds them; the pre-move
    # resolution is reused in that case so the diff stays about the same items.
    moved = [entry for entry in (args.get("_moved_entries") or []) if isinstance(entry, dict)]
    resolved = transfer.resolve_targets(user, slug, project, args)
    entries = (moved or None) if moved else (resolved["entries"] if resolved else [])
    items = []
    for entry in entries:
        issue = Issue.objects.select_related("project").filter(pk=entry.get("id")).first()
        if issue is None:
            items.append({"id": str(entry.get("id")), "missing": True})
            continue
        items.append(
            {
                "id": str(issue.id),
                "identifier": _issue_identifier(issue),
                "project_id": str(issue.project_id),
                "sequence_id": issue.sequence_id,
                "state_id": str(issue.state_id) if issue.state_id else None,
                "estimate_point_id": str(issue.estimate_point_id) if issue.estimate_point_id else None,
                "parent_id": str(issue.parent_id) if issue.parent_id else None,
                "assignee_ids": transfer.assignee_ids(issue),
                "label_names": transfer.label_names(issue),
                "cycle_name": transfer.cycle_name(issue),
                "module_name": transfer.module_name(issue),
            }
        )
    return {"project_id": project_id, "target_project_id": str(target.id), "items": items}


def _snap_project_archivable(user, slug, args, project, project_id):
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {}
    return {
        "project_id": str(project.id),
        "ids": [str(project.id)],
        "archived": {str(project.id): project.archived_at is not None},
    }


def _snap_project_members(user, slug, args, project, project_id):
    from plane.db.models import ProjectMember

    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {}
    member_ids = [str(mid) for mid in (args.get("member_ids") or args.get("members") or [])]
    if not member_ids and args.get("member_id"):
        member_ids = [str(args.get("member_id"))]
    members = [
        {"member_id": str(mid), "role": role, "is_active": is_active}
        for mid, role, is_active in ProjectMember.objects.filter(
            project_id=project.id, member_id__in=member_ids
        ).values_list("member_id", "role", "is_active")
    ]
    return {"project_id": str(project.id), "members": members}


def _snap_user_entity(user, slug, args, project, project_id, *, resolver, fields):
    instance = resolver(user, slug, args.get("id") if args else None)
    if instance is None:
        return {}
    return {"items": [{"id": str(instance.id), "fields": _fields_of(instance, fields)}]}


def _snap_sticky(user, slug, args, project, project_id):
    sticky = _resolve_sticky(user, slug, args.get("sticky_id") or "")
    if sticky is None:
        return {}
    return {
        "items": [
            {
                "id": str(sticky.id),
                "fields": _fields_of(sticky, ("name", "description_html", "color", "background_color")),
            }
        ]
    }


def _snap_quick_link(user, slug, args, project, project_id):
    link = _resolve_quick_link(user, slug, args.get("quick_link_id") or "")
    if link is None:
        return {}
    return {"items": [{"id": str(link.id), "fields": _fields_of(link, ("title", "url"))}]}


def _snap_draft(user, slug, args, project, project_id):
    draft = _resolve_draft(user, slug, args.get("draft_id") or "")
    if draft is None:
        return {}
    return {
        "items": [
            {
                "id": str(draft.id),
                "fields": _fields_of(
                    draft, ("name", "description_html", "priority", "start_date", "target_date", "state_id")
                ),
            }
        ]
    }


def _snap_cycle_update(user, slug, args, project, project_id):
    from plane.utils.copilot._helpers import _resolve_cycle

    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {}
    return {
        "project_id": project_id,
        "items": [
            {
                "id": str(cycle.id),
                "fields": _fields_of(cycle, ("name", "description", "start_date", "end_date")),
            }
        ],
    }


def _snap_cycle_archivable(user, slug, args, project, project_id, *, include_archived=False):
    from plane.utils.copilot._helpers import _resolve_cycle

    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "", include_archived=include_archived)
    if cycle is None:
        return {}
    return {
        "project_id": project_id,
        "ids": [str(cycle.id)],
        "archived": {str(cycle.id): cycle.archived_at is not None},
    }


def _snap_cycle_membership(user, slug, args, project, project_id):
    from plane.db.models import CycleIssue

    from plane.utils.copilot._helpers import _resolve_cycle

    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {}
    ids = _resolve_issue_ids(user, slug, project_id, args)
    present = [
        str(i)
        for i in CycleIssue.objects.filter(cycle=cycle, issue_id__in=ids, deleted_at__isnull=True).values_list(
            "issue_id", flat=True
        )
    ]
    return {"project_id": project_id, "cycle_id": str(cycle.id), "ids": ids, "present": present}


def _snap_intake_status(user, slug, args, project, project_id):
    item = _resolve_intake_item(user, slug, project_id, args.get("intake_item_id") or "")
    if item is None:
        return {}
    return {
        "project_id": project_id,
        "items": [
            {
                "id": str(item.id),
                "fields": _fields_of(item, ("status", "snoozed_till", "duplicate_to_id")),
            }
        ],
    }


def _snap_accept_intake_item(user, slug, args, project, project_id):
    snapshot = _snap_intake_status(user, slug, args, project, project_id)
    if not snapshot.get("items"):
        return snapshot
    item = _resolve_intake_item(user, slug, project_id, args.get("intake_item_id") or "")
    if item is not None and item.issue is not None:
        snapshot["issue"] = _issue_item(item.issue)
    return snapshot


def _snap_view(user, slug, args, project, project_id):
    view = _resolve_view(user, slug, args.get("view_id") or "", project_id)
    if view is None:
        return {}
    return {
        "items": [
            {
                "id": str(view.id),
                "fields": _fields_of(
                    view,
                    (
                        "name",
                        "description",
                        "access",
                        "filters",
                        "rich_filters",
                        "display_filters",
                        "display_properties",
                    ),
                ),
            }
        ]
    }


def _snap_webhook(user, slug, args, project, project_id):
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {}
    return {
        "items": [
            {
                "id": str(webhook.id),
                "fields": _fields_of(webhook, ("url", "project", "issue", "module", "cycle", "issue_comment")),
                "is_active": webhook.is_active,
            }
        ]
    }


def _snap_webhook_active(user, slug, args, project, project_id):
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {}
    return {"is_active": {str(webhook.id): webhook.is_active}}


def _snap_notification(user, slug, args, project, project_id):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {}
    return {"read": {str(notification.id): notification.read_at is not None}}


def _snap_all_notifications(user, slug, args, project, project_id):
    from plane.db.models import Notification

    read = {
        str(nid): read_at is not None
        for nid, read_at in Notification.objects.filter(
            workspace__slug=slug, receiver=user, read_at__isnull=False
        ).values_list("id", "read_at")
    }
    return {"read": read}


def _snap_notification_state(user, slug, args, project, project_id):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {}
    return {
        "notification_id": str(notification.id),
        "archived": notification.archived_at is not None,
        "snoozed_till": notification.snoozed_till.isoformat() if notification.snoozed_till else None,
    }


def _snap_comment(user, slug, args, project, project_id):
    from plane.db.models import IssueComment

    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    comment = IssueComment.objects.filter(pk=args.get("comment_id"), issue_id=issue.id, deleted_at__isnull=True).first()
    if comment is None:
        return {}
    return {
        "project_id": project_id,
        "items": [{"id": str(comment.id), "fields": _fields_of(comment, ("comment_html",))}],
    }


def _snap_comment_reaction(user, slug, args, project, project_id):
    from plane.db.models import IssueComment

    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    comment = IssueComment.objects.filter(pk=args.get("comment_id"), issue_id=issue.id, deleted_at__isnull=True).first()
    if comment is None:
        return {}
    return {"comment_id": str(comment.id), "reaction": args.get("reaction")}


def _snap_page_comment(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {}
    return {"project_id": project_id, "page_id": str(page.id)}


def _snap_comment_body(user, slug, args, project, project_id):
    """A comment's body, for undoing an edit or a file attached to it.

    Reads the body key straight from the args so one snapshot serves a work
    item comment (``identifier``) and a page comment (``page_id``).
    """
    from plane.db.models import IssueComment, PageComment

    comment_id = args.get("comment_id")
    if not comment_id:
        return {}
    if args.get("page_id"):
        page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
        if page is None:
            return {}
        comment = PageComment.objects.filter(pk=comment_id, page_id=page.id, deleted_at__isnull=True).first()
        if comment is None:
            return {}
        return {
            "project_id": project_id,
            "page_id": str(page.id),
            "items": [{"id": str(comment.id), "fields": _fields_of(comment, ("comment_html",))}],
        }
    issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
    if issue is None:
        return {}
    comment = IssueComment.objects.filter(pk=comment_id, issue_id=issue.id, deleted_at__isnull=True).first()
    if comment is None:
        return {}
    return {
        "project_id": project_id,
        "issue_id": str(issue.id),
        "comment_id": str(comment.id),
        "items": [{"id": str(comment.id), "fields": _fields_of(comment, ("comment_html",))}],
    }


def _snap_page_comment_thread(user, slug, args, project, project_id):
    """Every comment in a page thread and its resolve state, for the undo."""
    from plane.db.models import PageComment

    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {}
    thread_id = str(args.get("thread_id") or "")
    if not thread_id:
        return {}
    states = []
    for comment in PageComment.objects.filter(page_id=page.id, deleted_at__isnull=True):
        if comment.thread_id == thread_id:
            states.append(
                {
                    "id": str(comment.id),
                    "anchor": "primary",
                    "resolved": comment.resolved_at is not None,
                }
            )
        for index, extra in enumerate(comment.extra_anchors or []):
            if isinstance(extra, dict) and extra.get("thread_id") == thread_id:
                states.append(
                    {
                        "id": str(comment.id),
                        "anchor": index,
                        "resolved": bool(extra.get("resolved_at")),
                    }
                )
    if not states:
        return {}
    return {"project_id": project_id, "page_id": str(page.id), "thread_id": thread_id, "states": states}


def _snap_page_assets(user, slug, args, project, project_id):
    """The page body and its stored files, for undoing an attached file."""
    from plane.utils import copilot_assets

    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {}
    comment = None
    if args.get("target") == "comment" and args.get("comment_id"):
        from plane.db.models import PageComment

        comment = PageComment.objects.filter(pk=args["comment_id"], page_id=page.id, deleted_at__isnull=True).first()
        if comment is None:
            return {}
    return {
        "project_id": project_id,
        "page_id": str(page.id),
        "page": _fields_of(page, ("description_html",)),
        "assets": [str(asset.id) for asset in copilot_assets.page_assets(page)],
        "comment": (
            {"id": str(comment.id), "fields": _fields_of(comment, ("comment_html",))} if comment is not None else None
        ),
    }


def _snap_label(user, slug, args, project, project_id):
    label = _resolve_label(user, slug, project_id, args.get("label_id") or "")
    if label is None:
        return {}
    return {
        "project_id": project_id,
        "items": [{"id": str(label.id), "fields": _fields_of(label, ("name", "color", "parent_id"))}],
    }


def _snap_label_delete(user, slug, args, project, project_id):
    label = _resolve_label(user, slug, project_id, args.get("label_id") or "", include_deleted=True)
    if label is None:
        return {}
    return {
        "project_id": project_id,
        "ids": [str(label.id)],
        "deleted": {str(label.id): label.deleted_at is not None},
    }


def _snap_state(user, slug, args, project, project_id):
    state = _resolve_state(user, slug, project_id, args.get("state_id") or "")
    if state is None:
        return {}
    return {
        "project_id": project_id,
        "items": [{"id": str(state.id), "fields": _fields_of(state, ("name", "color", "group", "sequence"))}],
    }


def _snap_state_delete(user, slug, args, project, project_id):
    state = _resolve_state(user, slug, project_id, args.get("state_id") or "", include_deleted=True)
    if state is None:
        return {}
    from plane.db.models import Issue

    issue_ids = [
        str(i) for i in Issue.objects.filter(state_id=state.id, project_id=project_id).values_list("id", flat=True)
    ]
    return {
        "project_id": project_id,
        "state_id": str(state.id),
        "issue_ids": issue_ids,
        "deleted": {str(state.id): state.deleted_at is not None},
    }


def _snap_estimate_point(user, slug, args, project, project_id):
    point = _resolve_estimate_point(user, slug, project_id, args.get("estimate_point_id") or "")
    if point is None:
        return {}
    return {
        "project_id": project_id,
        "items": [{"id": str(point.id), "fields": _fields_of(point, ("key", "value", "description"))}],
    }


# ---------------------------------------------------------------------------
# Inverse functions — pure ``(args, before, result) -> plan``.
# ---------------------------------------------------------------------------


def _inv_create_issues(args, before, result):
    ids = [item.get("id") for item in (result.get("created") or []) if isinstance(item, dict) and item.get("id")]
    if not ids:
        return _not_undoable("Nothing was created, so there is nothing to undo.")
    return _plan(
        [{"op": "archive_issues", "project_id": before.get("project_id"), "ids": ids}],
        f"Archive the {len(ids)} created work item(s)",
    )


def _inv_create_issue(args, before, result):
    if result.get("error"):
        return _not_undoable("The work item was not created.")
    issue_id = result.get("id")
    if not issue_id:
        return _not_undoable("Nothing was created, so there is nothing to undo.")
    return _plan(
        [{"op": "archive_issues", "project_id": before.get("project_id"), "ids": [str(issue_id)]}],
        f"Archive {result.get('identifier') or 'the created work item'}",
    )


def _inv_restore_issues(args, before, result):
    items = before.get("items") or []
    if items:
        return _plan(
            [{"op": "set_issues", "project_id": before.get("project_id"), "items": items}],
            "Restore the previous values of the changed work item(s)",
        )
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "restore_issues", "project_id": before.get("project_id"), "ids": ids}],
        "Restore the archived work item(s)",
    )


def _inv_archive_again(args, before, result):
    ids = [_normalise_id(i) for i in (before.get("ids") or [])]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "archive_issues", "project_id": before.get("project_id"), "ids": ids}],
        "Archive the restored work item(s)",
    )


def _inv_add_relation(args, before, result):
    if not before.get("issue_id") or not before.get("related_ids"):
        return _not_undoable("The relation could not be undone.")
    return _plan(
        [
            {
                "op": "remove_relations",
                "issue_id": before["issue_id"],
                "related_ids": before["related_ids"],
                "relation_type": before.get("relation_type"),
            }
        ],
        "Remove the work item relation",
    )


def _inv_remove_relation(args, before, result):
    if not before.get("issue_id") or not before.get("related_id"):
        return _not_undoable("The relation could not be undone.")
    return _plan(
        [
            {
                "op": "add_relation",
                "issue_id": before["issue_id"],
                "related_id": before["related_id"],
                "relation_type": before.get("relation_type"),
            }
        ],
        "Restore the work item relation",
    )


def _inv_remove_link(args, before, result):
    if result.get("error"):
        return _not_undoable("The link was not added.")
    if not result.get("id"):
        return _not_undoable("Nothing was added, so there is nothing to undo.")
    return _plan([{"op": "remove_issue_link", "id": str(result["id"])}], "Remove the work item link")


def _inv_remove_attachment(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("Nothing was attached, so there is nothing to undo.")
    return _plan([{"op": "remove_issue_attachment", "id": str(result["id"])}], "Remove the work item attachment")


def _inv_remove_reaction(args, before, result):
    if not before.get("issue_id"):
        return _not_undoable("The reaction could not be undone.")
    return _plan(
        [{"op": "remove_reaction", "issue_id": before["issue_id"], "reaction": before.get("reaction")}],
        "Remove the reaction",
    )


def _inv_add_reaction(args, before, result):
    if not before.get("issue_id"):
        return _not_undoable("The reaction could not be undone.")
    return _plan(
        [{"op": "add_reaction", "issue_id": before["issue_id"], "reaction": before.get("reaction")}],
        "Restore the reaction",
    )


def _inv_remove_subscribers(args, before, result):
    if not before.get("issue_id"):
        return _not_undoable("The subscribers could not be undone.")
    return _plan(
        [{"op": "remove_subscribers", "issue_id": before["issue_id"], "user_ids": before.get("user_ids") or []}],
        "Remove the subscribers",
    )


def _inv_add_subscribers(args, before, result):
    if not before.get("issue_id"):
        return _not_undoable("The subscribers could not be undone.")
    return _plan(
        [{"op": "add_subscribers", "issue_id": before["issue_id"], "user_ids": before.get("user_ids") or []}],
        "Restore the subscribers",
    )


def _inv_delete_comment(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The comment was not added.")
    return _plan(
        [{"op": "delete_comment", "id": str(result["id"]), "anchored": "thread_id" in result}],
        "Delete the comment",
    )


def _inv_resolve_thread(args, before, result):
    if str(args.get("target_kind") or "").strip().lower() == "page":
        return _inv_restore_page_comment_thread(args, before, result)
    if not before.get("issue_id") or not before.get("thread_id"):
        return _not_undoable("The thread state could not be undone.")
    return _plan(
        [
            {
                "op": "set_thread_resolved",
                "issue_id": before["issue_id"],
                "thread_id": before["thread_id"],
                "resolved": bool(before.get("resolved")),
            }
        ],
        "Restore the thread resolution state",
    )


def _inv_create_module(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The module was not created.")
    return _plan(
        [{"op": "delete_modules", "project_id": before.get("project_id"), "ids": [str(result["id"])]}],
        f"Delete the created module “{result.get('name') or ''}”",
    )


def _inv_create_modules(args, before, result):
    ids = [item.get("id") for item in (result.get("created") or []) if isinstance(item, dict) and item.get("id")]
    if not ids:
        return _not_undoable("No modules were created.")
    return _plan(
        [{"op": "delete_modules", "project_id": before.get("project_id"), "ids": [str(i) for i in ids]}],
        f"Delete the {len(ids)} created module(s)",
    )


def _inv_restore_modules(args, before, result):
    items = before.get("items") or []
    if items:
        return _plan(
            [{"op": "set_modules", "project_id": before.get("project_id"), "items": items}],
            "Restore the previous values of the module",
        )
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "restore_modules", "project_id": before.get("project_id"), "ids": ids}], "Restore the archived module"
    )


def _inv_archive_modules(args, before, result):
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "archive_modules", "project_id": before.get("project_id"), "ids": ids}], "Archive the restored module"
    )


def _inv_add_module_link(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The link was not added.")
    return _plan([{"op": "remove_module_link", "id": str(result["id"])}], "Remove the module link")


def _inv_restore_module_link(args, before, result):
    return _plan(
        [
            {
                "op": "add_module_link",
                "module_id": args.get("module_id"),
                "url": args.get("url"),
                "title": args.get("title"),
            }
        ],
        "Restore the module link",
    )


def _inv_add_items_to_module(args, before, result):
    if not before.get("module_id"):
        return _not_undoable("The change could not be undone.")
    return _plan(
        [
            {
                "op": "remove_items_from_module",
                "project_id": before.get("project_id"),
                "module_id": before["module_id"],
                "ids": before.get("ids") or [],
            }
        ],
        "Remove the work items from the module",
    )


def _inv_remove_items_from_module(args, before, result):
    if not before.get("module_id"):
        return _not_undoable("The change could not be undone.")
    ids = [i for i in before.get("ids") or [] if i in (before.get("present") or [])]
    return _plan(
        [
            {
                "op": "add_items_to_module",
                "project_id": before.get("project_id"),
                "module_id": before["module_id"],
                "ids": ids,
            }
        ],
        "Restore the work items to the module",
    )


def _inv_move_work_items(args, before, result):
    if not before.get("source_module_id") or not before.get("target_module_id") or not before.get("ids"):
        return _not_undoable("The move could not be undone.")
    return _plan(
        [
            {
                "op": "move_items",
                "project_id": before.get("project_id"),
                "source_module_id": before["target_module_id"],
                "target_module_id": before["source_module_id"],
                "ids": before["ids"],
            }
        ],
        "Move the work items back",
    )


def _inv_create_cycle(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The cycle was not created.")
    return _plan(
        [{"op": "delete_cycles", "project_id": before.get("project_id"), "ids": [str(result["id"])]}],
        f"Delete the created cycle “{result.get('name') or ''}”",
    )


def _inv_restore_cycles(args, before, result):
    items = before.get("items") or []
    if items:
        return _plan(
            [{"op": "set_cycles", "project_id": before.get("project_id"), "items": items}],
            "Restore the previous values of the cycle",
        )
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "restore_cycles", "project_id": before.get("project_id"), "ids": ids}],
        "Restore the archived cycle",
    )


def _inv_archive_cycles(args, before, result):
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "archive_cycles", "project_id": before.get("project_id"), "ids": ids}],
        "Archive the restored cycle",
    )


def _inv_add_items_to_cycle(args, before, result):
    if not before.get("cycle_id"):
        return _not_undoable("The change could not be undone.")
    return _plan(
        [
            {
                "op": "remove_items_from_cycle",
                "project_id": before.get("project_id"),
                "cycle_id": before["cycle_id"],
                "ids": before.get("ids") or [],
            }
        ],
        "Remove the work items from the cycle",
    )


def _inv_remove_items_from_cycle(args, before, result):
    if not before.get("cycle_id"):
        return _not_undoable("The change could not be undone.")
    ids = [i for i in before.get("ids") or [] if i in (before.get("present") or [])]
    return _plan(
        [
            {
                "op": "add_items_to_cycle",
                "project_id": before.get("project_id"),
                "cycle_id": before["cycle_id"],
                "ids": ids,
            }
        ],
        "Restore the work items to the cycle",
    )


def _inv_restore_intake(args, before, result):
    if result.get("error"):
        return _not_undoable("The intake item was not changed.")
    items = before.get("items") or []
    if not items:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "set_intake_items", "project_id": before.get("project_id"), "items": items}],
        "Restore the intake item",
    )


def _inv_accept_intake_item(args, before, result):
    if result.get("error"):
        return _not_undoable("The intake item was not changed.")
    items = before.get("items") or []
    if not items:
        return _not_undoable("The change could not be undone.")
    steps = [{"op": "set_intake_items", "project_id": before.get("project_id"), "items": items}]
    issue = before.get("issue")
    if isinstance(issue, dict) and issue.get("id"):
        steps.append({"op": "set_issues", "project_id": before.get("project_id"), "items": [issue]})
    return _plan(steps, "Restore the accepted intake item")


def _inv_delete_page(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The page was not created.")
    return _plan(
        [{"op": "archive_pages", "project_id": before.get("project_id"), "ids": [str(result["id"])]}],
        f"Archive the “{result.get('name') or ''}” page",
    )


def _inv_restore_pages(args, before, result):
    items = before.get("items") or []
    if items:
        return _plan(
            [{"op": "set_pages", "project_id": before.get("project_id"), "items": items}],
            "Restore the page",
        )
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan(
        [{"op": "restore_pages", "project_id": before.get("project_id"), "ids": ids}], "Restore the archived page"
    )


def _inv_restore_page_fields(args, before, result):
    items = before.get("items") or []
    if not items:
        return _not_undoable("The change could not be undone.")
    return _plan([{"op": "set_pages", "project_id": before.get("project_id"), "items": items}], "Restore the page")


def _inv_restore_module_page(args, before, result):
    """Undo a link or unlink: put the module's previous page id back."""
    if result.get("error"):
        return _not_undoable("The module's page was not changed.")
    items = before.get("items") or []
    if not items:
        return _not_undoable("The module's page could not be undone.")
    return _plan(
        [{"op": "set_modules", "project_id": before.get("project_id"), "items": items}],
        "Restore the module's page",
    )


def _inv_archive_project(args, before, result):
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan([{"op": "archive_projects", "ids": ids}], "Archive the restored project")


def _inv_restore_projects(args, before, result):
    items = before.get("items") or []
    if items:
        return _plan([{"op": "set_projects", "items": items}], "Restore the previous project settings")
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan([{"op": "restore_projects", "ids": ids}], "Restore the archived project")


def _inv_project_members(args, before, result):
    if not before.get("project_id") or not before.get("members"):
        return _not_undoable("The membership change could not be undone.")
    return _plan(
        [{"op": "set_project_members", "project_id": before["project_id"], "members": before["members"]}],
        "Restore the project members",
    )


def _inv_move_to_project(args, before, result):
    if result.get("error") or not result.get("moved"):
        return _not_undoable("Nothing was moved, so there is nothing to undo.")
    items = before.get("items") or []
    if not items:
        return _not_undoable("The move could not be undone.")
    return _plan(
        [{"op": "move_items_to_project", "items": items}],
        f"Move {len(items)} work item(s) back to their original project and identifiers",
    )


def _inv_create_project(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The project was not created.")
    return _plan(
        [{"op": "archive_projects", "ids": [str(result["id"])]}],
        f"Archive the created project “{result.get('name') or ''}”",
    )


def _snap_template_document(user, slug, args, project, project_id):
    """The description a template write is about to change, and the run it leaves.

    Captured before execution, so the undo plan can (a) archive a document the
    write created, or (b) put back the exact description an existing one had, and
    either way retire the run the write stored.

    The document is resolved through the acting user, because a snapshot runs as
    the approver (including from the undo endpoint): a page the person can reach
    must be found there. The document a conversion's plan recorded is the
    fallback, so a snapshot never loses the "before" of a write the plan named.
    """
    from plane.utils import copilot_template

    if project is None:
        return {}
    target_kind = copilot_template.normalize_target_kind(args.get("target_kind"))
    ref = args.get("target_id") or args.get("identifier")
    existing = copilot_template.existing_target(project, target_kind, ref, user=user, slug=slug) if ref else None
    if existing is None:
        plan = args.get("generated") if isinstance(args.get("generated"), dict) else {}
        if plan.get("target_id") and plan.get("before") is not None:
            return {
                "project_id": str(project.id),
                "target_kind": plan.get("target_kind") or target_kind,
                "target_id": str(plan["target_id"]),
                "existed": True,
                "html": plan.get("before") or "",
            }
    return {
        "project_id": str(project.id),
        "target_kind": target_kind,
        "target_id": str(existing.id) if existing is not None else "",
        "existed": existing is not None,
        "html": (getattr(existing, "description_html", "") or "") if existing is not None else "",
    }


def _snap_template_run(user, slug, args, project, project_id):
    """The description behind a stored template run, before a section write.

    Regenerate / edit card / edit row all go through a ``generation_id``; the
    snapshot resolves it to the document it writes into so the undo plan can put
    the exact previous description back.
    """
    from plane.utils import copilot_template

    if project is None:
        return {}
    try:
        run = copilot_template._generation(project, args.get("generation_id") or "")
    except Exception:  # noqa: BLE001 - a snapshot must never block a write
        return {}
    if isinstance(run, str) or run is None:
        return {}
    target_kind = run.target_kind
    target_id = run.target_issue_id or run.target_page_id
    return {
        "project_id": str(project.id),
        "target_kind": "page" if target_kind == "page" else "issue",
        "target_id": str(target_id) if target_id else "",
        "existed": bool(target_id),
        "html": copilot_template.current_description(target_kind, target_id),
    }


def _inv_restore_document(args, before, result):
    """Undo a write that changed (or created) one document's description."""
    if result.get("error"):
        return _not_undoable("The document was not changed.")
    target_kind = before.get("target_kind") or "issue"
    steps = []
    if before.get("existed"):
        steps.append(
            {
                "op": "set_descriptions",
                "target_kind": target_kind,
                "target_id": before.get("target_id") or result.get("id"),
                "html": before.get("html") or "",
            }
        )
        summary = "Restore the document's previous description"
    else:
        target_id = result.get("id")
        if not target_id:
            return _not_undoable("Nothing was created, so there is nothing to undo.")
        if target_kind == "page":
            steps.append({"op": "archive_pages", "ids": [str(target_id)]})
            summary = f"Archive the created page “{result.get('document') or ''}”"
        else:
            steps.append({"op": "archive_issues", "project_id": before.get("project_id"), "ids": [str(target_id)]})
            summary = f"Archive the created work item {result.get('identifier') or ''}".strip()
    if result.get("generation_id"):
        steps.append(
            {
                "op": "discard_template_runs",
                "project_id": before.get("project_id"),
                "generation_ids": [str(result["generation_id"])],
            }
        )
    return _plan(steps, summary)


def _snap_insert_visual(user, slug, args, project, project_id):
    """The exact description (or comment target) a visual write is about to change.

    One snapshot serves all four targets, because the undo is one of two things:
    put a document's previous description back, or delete the comment a visual
    created. Which one is decided by ``target``; for ``insert_html_block`` the
    target is always the work item.
    """
    from plane.utils.copilot._helpers import _resolve_issue, _resolve_page
    from plane.utils.copilot.visuals import VISUAL_TARGETS

    target = str(args.get("target") or "").strip().lower() or "work_item"
    snapshot: dict = {"target": target if target in VISUAL_TARGETS else "work_item"}

    if target == "comment":
        if args.get("page_id") and not args.get("identifier"):
            page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
            if page is not None:
                snapshot.update({"page_comment": True, "document_id": str(page.id)})
        else:
            issue = _resolve_issue(user, slug, project_id, args.get("identifier") or "")
            if issue is not None:
                snapshot.update({"page_comment": False, "document_id": str(issue.id)})
        return snapshot

    # work_item, page and template_section all change a document's description.
    if target == "page" or args.get("page_id"):
        page = _resolve_page(user, slug, project_id, args.get("target_id") or args.get("page_id") or "")
        if page is None:
            return snapshot
        snapshot.update({"document_kind": "page", "document_id": str(page.id), "html": page.description_html or ""})
        return snapshot

    issue = _resolve_issue(user, slug, project_id, args.get("target_id") or args.get("identifier") or "")
    if issue is None:
        return snapshot
    snapshot.update({"document_kind": "issue", "document_id": str(issue.id), "html": issue.description_html or ""})
    return snapshot


def _inv_restore_visual(args, before, result):
    """Undo a visual write: restore the document, or delete the comment it created."""
    if result.get("error"):
        return _not_undoable("Nothing was written, so there is nothing to undo.")
    target = before.get("target") or "work_item"

    if target == "comment":
        comment_id = result.get("id")
        if not comment_id:
            return _not_undoable("The comment was not created, so there is nothing to undo.")
        op = "delete_page_comment" if before.get("page_comment") else "delete_comment"
        return _plan([{"op": op, "id": str(comment_id)}], "Delete the comment holding the visual")

    if not before.get("document_id"):
        return _not_undoable("The document was not found, so its previous description cannot be restored.")
    return _plan(
        [
            {
                "op": "set_descriptions",
                "target_kind": before.get("document_kind") or "issue",
                "target_id": before.get("document_id"),
                "html": before.get("html") or "",
            }
        ],
        "Restore the document's previous description",
    )


def _snap_conversion_documents(user, slug, args, project, project_id):
    """Every document a bulk conversion is about to change, with its description.

    The plan a card kept (``args["plan"]``) already resolved every document, so
    the snapshot reads that first — an item whose description changed after the
    card is still recorded with its live text, which is what undo must restore.
    Without a plan (a direct call) the documents are resolved from the call.
    """
    from plane.utils import copilot_template

    if project is None:
        return {}
    target_kind = copilot_template.normalize_target_kind(args.get("target_kind"))
    plan = args.get("plan") if isinstance(args.get("plan"), dict) else {}
    entries = [item for item in plan.get("items") or [] if item.get("state") == "ready"]
    if entries:
        refs = [item.get("target_id") for item in entries]
    else:
        try:
            refs, error = copilot_template.bulk_target_refs(user, slug, project, args)
        except Exception:  # noqa: BLE001 - a snapshot must never block a write
            return {}
        if error:
            return {}
    documents = []
    for ref in refs or []:
        target, problem = copilot_template.resolve_target(project, target_kind, ref, user=user, slug=slug)
        if problem:
            continue
        documents.append(
            {
                "target_kind": target_kind,
                "target_id": str(target.id),
                "html": getattr(target, "description_html", "") or "",
                "name": getattr(target, "name", ""),
            }
        )
    return {"project_id": str(project.id), "documents": documents}


def _inv_restore_converted_documents(args, before, result):
    """Undo a bulk conversion: restore every document it wrote, discard its runs.

    Only the documents the write actually changed are restored (an item that was
    refused — changed since the card, empty, or failed — is left exactly as it
    is), and every run the write stored is retired in the same plan.
    """
    if result.get("error"):
        return _not_undoable("No document was changed.")
    written_ids = {
        str(entry.get("id"))
        for entry in result.get("documents") or []
        if entry.get("status") in ("converted", "converted_with_old_text") and entry.get("id")
    }
    documents = [
        document for document in before.get("documents") or [] if str(document.get("target_id")) in written_ids
    ]
    if not documents:
        return _not_undoable("No document was changed, so there is nothing to undo.")
    steps = [
        {
            "op": "set_descriptions",
            "target_kind": document.get("target_kind") or "issue",
            "target_id": document.get("target_id"),
            "html": document.get("html") or "",
        }
        for document in documents
    ]
    generation_ids = [
        str(entry["generation_id"])
        for entry in result.get("documents") or []
        if entry.get("generation_id") and str(entry.get("id")) in written_ids
    ]
    if generation_ids:
        steps.append(
            {
                "op": "discard_template_runs",
                "project_id": before.get("project_id"),
                "generation_ids": generation_ids,
            }
        )
    count = len(documents)
    noun = "document" if count == 1 else "documents"
    return forget_bulk_template_plan(_plan(steps, f"Restore the previous description of {count} {noun}"))


def _snap_template_documents(user, slug, args, project, project_id):
    """Every document a bulk template write is about to change, with its description.

    Captured before execution: the plan restores each document's exact previous
    description and retires the run the write stored, as one unit — the same
    guarantee a single apply gives, for as many documents as it touched.
    """
    from plane.utils import copilot_template

    if project is None:
        return {}
    target_kind = copilot_template.normalize_target_kind(args.get("target_kind"))
    try:
        refs, error = copilot_template.bulk_target_refs(user, slug, project, args)
    except Exception:  # noqa: BLE001 - a snapshot must never block a write
        return {}
    if error:
        return {}
    documents = []
    for ref in refs or []:
        target, problem = copilot_template.resolve_target(project, target_kind, ref, user=user, slug=slug)
        if problem:
            continue
        documents.append(
            {
                "target_kind": target_kind,
                "target_id": str(target.id),
                "html": getattr(target, "description_html", "") or "",
                "name": getattr(target, "name", ""),
            }
        )
    return {"project_id": str(project.id), "documents": documents}


def _inv_restore_documents(args, before, result):
    """Undo a bulk template write: put back every description, discard every run."""
    if result.get("error"):
        return _not_undoable("No document was changed.")
    documents = before.get("documents") or []
    if not documents:
        return _not_undoable("The documents this touched could not be found.")
    steps = [
        {
            "op": "set_descriptions",
            "target_kind": document.get("target_kind") or "issue",
            "target_id": document.get("target_id"),
            "html": document.get("html") or "",
        }
        for document in documents
    ]
    generation_ids = [
        str(entry["generation_id"]) for entry in result.get("documents") or [] if entry.get("generation_id")
    ]
    if generation_ids:
        steps.append(
            {
                "op": "discard_template_runs",
                "project_id": before.get("project_id"),
                "generation_ids": generation_ids,
            }
        )
    count = len(documents)
    noun = "document" if count == 1 else "documents"
    return forget_bulk_template_plan(_plan(steps, f"Restore the previous description of {count} {noun}"))


def forget_bulk_template_plan(plan: dict) -> dict:
    """Strip non-ASCII from a bulk template undo plan so it can be stored.

    The plan is saved on the proposal. This fork's test database is
    ``SQL_ASCII``, where the curly quotes around a document's name in its summary
    cannot be stored — a failure that has nothing to do with the undo itself.
    The plan is consumed by ids, ops and recorded HTML only, so the summary is
    reduced to its ASCII wording. Used by ``apply_template_to_many`` alone.
    """
    if not isinstance(plan, dict):
        return plan
    for step in plan.get("steps") or []:
        if isinstance(step, dict):
            step.pop("name", None)
    summary = plan.get("summary")
    if isinstance(summary, str):
        plan["summary"] = summary.encode("ascii", "ignore").decode("ascii")
    return plan


def _inv_discard_run(args, before, result):
    """A document was not touched, but the run it produced can be retired."""
    if result.get("error") or not result.get("generation_id"):
        return _not_undoable("Nothing was written, so there is nothing to undo.")
    return _plan(
        [
            {
                "op": "discard_template_runs",
                "project_id": args.get("project_id"),
                "generation_ids": [str(result["generation_id"])],
            }
        ],
        "Discard the template run",
    )


def _snap_template(user, slug, args, project, project_id):
    """A template's own fields as they stand, for undoing an edit or a delete."""
    from plane.utils import copilot_template_admin

    if project is None:
        return {}
    ref = args.get("template_id") or args.get("template")
    template = copilot_template_admin.resolve_template_ref(project, ref) if ref else None
    if template is None:
        # A delete's post-write snapshot lands here: the template is gone, so
        # "absent" is the after state the undo diff compares against.
        return {"project_id": str(project.id), "template_id": str(ref or ""), "present": False}
    return {
        "project_id": str(project.id),
        "template_id": str(template.id),
        "present": True,
        "fields": _fields_of(template, ("name", "kind", "description", "rules", "is_default", "icon", "sort_order")),
        "deleted": template.deleted_at is not None,
    }


def _snap_template_sections(user, slug, args, project, project_id):
    """Every live section of a template, in order, and their ids (for undo)."""
    from plane.utils import copilot_template_admin

    if project is None:
        return {}
    ref = args.get("template_id") or args.get("template")
    template = copilot_template_admin.resolve_template_ref(project, ref) if ref else None
    if template is None:
        return {}
    sections = []
    for section in copilot_template_admin.live_sections(template):
        sections.append(
            {
                "id": str(section.id),
                "key": section.key,
                "fields": _fields_of(
                    section,
                    ("key", "heading", "placeholder", "prompt", "blocks", "source", "collector", "rules", "order"),
                ),
                "deleted_at": section.deleted_at.isoformat() if section.deleted_at else None,
            }
        )
    existing_id = args.get("section_id") or args.get("section") or args.get("section_key")
    # The section this write is about (empty when nothing lives at that ref, or
    # when the write targets a section that is already gone).
    target = copilot_template_admin._resolve_section(template, existing_id) if existing_id else None
    return {
        "project_id": str(project.id),
        "template_id": str(template.id),
        "sections": sections,
        "section_id": str(target.id) if target is not None else "",
    }


def _inv_restore_template(args, before, result):
    """Undo a template edit: put every changed field back."""
    if result.get("error"):
        return _not_undoable("The template was not changed.")
    fields = before.get("fields") or {}
    if not fields or not before.get("template_id"):
        return _not_undoable("The template was not found, so its previous values cannot be restored.")
    return _plan(
        [{"op": "set_templates", "items": [{"id": before["template_id"], "fields": fields}]}],
        f"Restore the previous values of the template “{fields.get('name') or ''}”".strip(),
    )


def _inv_restore_template_delete(args, before, result):
    """Undo a soft delete: un-delete the template, sections and runs untouched."""
    if result.get("error"):
        return _not_undoable("The template was not deleted.")
    template_id = result.get("id") or before.get("template_id")
    if not template_id:
        return _not_undoable("Nothing was deleted, so there is nothing to undo.")
    return _plan(
        [{"op": "restore_templates", "ids": [str(template_id)]}],
        f"Restore the template “{result.get('name') or ''}”".strip(),
    )


def _inv_restore_template_sections(args, before, result):
    """Undo a section write: put back every section's previous values."""
    if result.get("error"):
        return _not_undoable("The template was not changed.")
    sections = before.get("sections") or []
    if not sections:
        return _not_undoable("The template's sections were not found, so their previous values cannot be restored.")
    items = [
        {
            "id": section["id"],
            "fields": section.get("fields") or {},
            "deleted_at": section.get("deleted_at"),
        }
        for section in sections
    ]
    return _plan(
        [{"op": "set_template_sections", "template_id": before.get("template_id"), "items": items}],
        "Restore the template's previous sections",
    )


def _inv_restore_entity_fields(args, before, result, *, op, entity_label):
    items = before.get("items") or []
    if not items:
        return _not_undoable("The change could not be undone.")
    return _plan([{"op": op, "project_id": before.get("project_id"), "items": items}], f"Restore the {entity_label}")


def _inv_delete_entity(args, before, result, *, op, entity_label):
    if result.get("error") or not result.get("id"):
        return _not_undoable(f"The {entity_label} was not created.")
    return _plan([{"op": op, "items": [{"id": str(result["id"])}]}], f"Delete the created {entity_label}")


def _inv_webhook_active(args, before, result):
    is_active = before.get("is_active") or {}
    if not is_active:
        return _not_undoable("The webhook state could not be undone.")
    return _plan(
        [
            {
                "op": "set_webhook_active",
                "items": [{"id": wid, "is_active": active} for wid, active in is_active.items()],
            }
        ],
        "Restore the webhook state",
    )


def _inv_notification_unread(args, before, result):
    read = before.get("read") or {}
    ids = [nid for nid, was_read in read.items() if not was_read]
    if not ids:
        return _not_undoable("The notification was already read.")
    return _plan([{"op": "mark_unread", "ids": ids}], "Mark the notification(s) unread")


def _inv_notification_state(args, before, result):
    if not before.get("notification_id"):
        return _not_undoable("The change could not be undone.")
    return _plan(
        [
            {
                "op": "set_notification_state",
                "notification_id": before["notification_id"],
                "archived": before.get("archived"),
                "snoozed_till": before.get("snoozed_till"),
            }
        ],
        "Restore the notification's archive/snooze state",
    )


def _inv_restore_comment(args, before, result):
    items = before.get("items") or []
    if not items:
        return _not_undoable("The comment could not be undone.")
    return _plan([{"op": "set_comment", "items": items}], "Restore the comment")


def _inv_remove_comment_reaction(args, before, result):
    if not before.get("comment_id"):
        return _not_undoable("The reaction could not be undone.")
    return _plan(
        [{"op": "remove_comment_reaction", "comment_id": before["comment_id"], "reaction": before.get("reaction")}],
        "Remove the comment reaction",
    )


def _inv_add_comment_reaction(args, before, result):
    if not before.get("comment_id"):
        return _not_undoable("The reaction could not be undone.")
    return _plan(
        [{"op": "add_comment_reaction", "comment_id": before["comment_id"], "reaction": before.get("reaction")}],
        "Restore the comment reaction",
    )


def _inv_delete_page_comment(args, before, result):
    if result.get("error") or not result.get("id"):
        return _not_undoable("The page comment was not added.")
    return _plan([{"op": "delete_page_comment", "id": str(result["id"])}], "Delete the page comment")


def _inv_reply_to_thread(args, before, result):
    if str(args.get("target_kind") or "").strip().lower() == "page":
        return _inv_delete_page_comment(args, before, result)
    return _inv_delete_comment(args, before, result)


def _inv_restore_comment_body(args, before, result):
    """Undo an edit to a work item or page comment by restoring its body."""
    items = before.get("items") or []
    if result.get("error") or not items:
        return _not_undoable("The comment change could not be undone.")
    op = "set_page_comment" if args.get("page_id") else "set_comment"
    return _plan([{"op": op, "items": items}], "Restore the comment")


def _inv_restore_page_comment_thread(args, before, result):
    states = before.get("states") or []
    if result.get("error") or not states:
        return _not_undoable("The thread change could not be undone.")
    return _plan(
        [{"op": "set_page_comment_thread", "page_id": before.get("page_id"), "states": states}],
        "Restore the comment thread's resolve state",
    )


def _inv_remove_page_attachment(args, before, result):
    """Undo an attached file: drop its block from the body and delete the asset.

    Only the asset this call created is deleted; the page's other files stay
    (a page body can reference several of them).
    """
    if result.get("error") or not result.get("asset_id"):
        return _not_undoable("Nothing was attached, so there is nothing to undo.")
    if not before.get("page_id"):
        return _not_undoable("The attached file could not be undone.")
    if result.get("target") == "comment" and result.get("comment_id"):
        return _plan(
            [
                {"op": "set_page_comment", "items": before.get("comment") or []},
                {"op": "delete_page_asset", "id": str(result["asset_id"])},
            ],
            "Remove the file from the page comment",
        )
    return _plan(
        [
            {
                "op": "set_page_assets",
                "page_id": before.get("page_id"),
                "page": before.get("page"),
                "assets": before.get("assets") or [],
                "remove": [str(result["asset_id"])],
            }
        ],
        "Remove the file from the page",
    )


def _inv_restore_labels(args, before, result):
    if result.get("error"):
        return _not_undoable("The label was not deleted.")
    ids = [str(i) for i in before.get("ids") or []]
    if not ids:
        return _not_undoable("The change could not be undone.")
    return _plan([{"op": "restore_labels", "project_id": before.get("project_id"), "ids": ids}], "Restore the label")


def _inv_restore_state(args, before, result):
    if result.get("error"):
        return _not_undoable("The state was not deleted.")
    state_id = before.get("state_id")
    if not state_id:
        return _not_undoable("The change could not be undone.")
    steps = [{"op": "restore_state", "project_id": before.get("project_id"), "ids": [str(state_id)]}]
    if before.get("issue_ids"):
        steps.append(
            {
                "op": "restore_state_items",
                "project_id": before.get("project_id"),
                "state_id": str(state_id),
                "issue_ids": before["issue_ids"],
            }
        )
    return _plan(steps, "Restore the state and its work items")


def _normalise_id(value) -> str:
    if isinstance(value, dict):
        value = value.get("id")
    return str(value)


# ---------------------------------------------------------------------------
# Step appliers. ``apply_plan`` runs each step under the acting user, so
# authorship and activity logging behave exactly as a write from the UI.
# ---------------------------------------------------------------------------


def _apply_archive_issues(user, step):
    from plane.db.models import Issue

    with _acting(user):
        Issue.objects.filter(pk__in=step["ids"]).exclude(archived_at__isnull=False).update(
            archived_at=timezone.now(), updated_at=timezone.now()
        )


def _apply_restore_issues(user, step):
    from plane.db.models import Issue

    with _acting(user):
        Issue.objects.filter(pk__in=step["ids"]).update(archived_at=None, updated_at=timezone.now())


def _apply_set_issues(user, step):
    from plane.db.models import CycleIssue, Issue, Label, ModuleIssue

    with _acting(user):
        for item in step.get("items") or []:
            issue = Issue.objects.filter(pk=item.get("id")).first()
            if issue is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(issue, field, value)
            issue.save()
            if "assignee_ids" in item:
                _set_issue_assignees(issue, item.get("assignee_ids") or [])
            if "label_ids" in item:
                labels = list(Label.objects.filter(pk__in=item.get("label_ids") or [], deleted_at__isnull=True))
                _set_issue_labels(issue, labels)
            if "module_id" in item:
                ModuleIssue.objects.filter(issue=issue, deleted_at__isnull=True).delete()
                if item["module_id"]:
                    ModuleIssue.objects.create(
                        module_id=item["module_id"],
                        issue=issue,
                        project_id=issue.project_id,
                        workspace_id=issue.workspace_id,
                    )
            if "cycle_id" in item:
                CycleIssue.objects.filter(issue=issue, deleted_at__isnull=True).delete()
                if item["cycle_id"]:
                    CycleIssue.objects.get_or_create(
                        cycle_id=item["cycle_id"],
                        issue=issue,
                        project_id=issue.project_id,
                        workspace_id=issue.workspace_id,
                    )


def _apply_remove_relations(user, step):
    from django.db.models import Q

    from plane.db.models import IssueRelation

    relation_type = step.get("relation_type") or "relates_to"
    issue_id = step["issue_id"]
    with _acting(user):
        for related_id in step.get("related_ids") or []:
            if relation_type == "blocks":
                # The add tool stores "this blocks target" as target blocked_by this.
                queryset = IssueRelation.objects.filter(
                    issue_id=related_id, related_issue_id=issue_id, relation_type="blocked_by"
                )
            elif relation_type == "blocked_by":
                queryset = IssueRelation.objects.filter(
                    issue_id=issue_id, related_issue_id=related_id, relation_type="blocked_by"
                )
            else:
                queryset = IssueRelation.objects.filter(relation_type=relation_type).filter(
                    Q(issue_id=issue_id, related_issue_id=related_id)
                    | Q(issue_id=related_id, related_issue_id=issue_id)
                )
            queryset.delete()


def _apply_add_relation(user, step):
    from django.db import IntegrityError

    from plane.db.models import IssueRelation

    relation_type = step.get("relation_type") or "relates_to"
    issue_id = step["issue_id"]
    related_id = step["related_id"]
    if relation_type == "blocks":
        stored_issue, stored_related, stored_type = related_id, issue_id, "blocked_by"
    elif relation_type == "blocked_by":
        stored_issue, stored_related, stored_type = issue_id, related_id, "blocked_by"
    else:
        stored_issue, stored_related, stored_type = issue_id, related_id, relation_type

    with _acting(user):
        try:
            IssueRelation.objects.create(
                issue_id=stored_issue,
                related_issue_id=stored_related,
                relation_type=stored_type,
                created_by=user,
                updated_by=user,
            )
        except IntegrityError:
            pass


def _apply_remove_issue_link(user, step):
    from plane.db.models import IssueLink

    with _acting(user):
        IssueLink.objects.filter(pk=step["id"]).delete()


def _apply_remove_issue_attachment(user, step):
    from plane.db.models import FileAsset

    with _acting(user):
        FileAsset.objects.filter(pk=step["id"]).delete()


def _apply_remove_reaction(user, step):
    from plane.db.models import IssueReaction

    with _acting(user):
        IssueReaction.objects.filter(issue_id=step["issue_id"], reaction=step.get("reaction")).delete()


def _apply_add_reaction(user, step):
    from plane.db.models import IssueReaction

    with _acting(user):
        IssueReaction.objects.get_or_create(
            issue_id=step["issue_id"],
            actor=user,
            reaction=step.get("reaction"),
        )


def _apply_remove_subscribers(user, step):
    from plane.db.models import IssueSubscriber

    with _acting(user):
        IssueSubscriber.objects.filter(issue_id=step["issue_id"], subscriber_id__in=step.get("user_ids") or []).delete()


def _apply_add_subscribers(user, step):
    from plane.db.models import IssueSubscriber

    with _acting(user):
        for user_id in step.get("user_ids") or []:
            IssueSubscriber.objects.get_or_create(issue_id=step["issue_id"], subscriber_id=str(user_id))


def _apply_delete_comment(user, step):
    from plane.db.models import IssueComment, IssueCommentAnchor

    with _acting(user):
        if step.get("anchored"):
            IssueCommentAnchor.objects.filter(comment_id=step["id"]).delete()
        IssueComment.objects.filter(pk=step["id"]).delete()


def _apply_set_thread_resolved(user, step):
    from plane.db.models import IssueCommentAnchor

    resolved = step.get("resolved")
    with _acting(user):
        IssueCommentAnchor.objects.filter(issue_id=step["issue_id"], thread_id=step["thread_id"]).update(
            resolved_at=timezone.now() if resolved else None,
            resolved_by=user if resolved else None,
            updated_at=timezone.now(),
        )


def _apply_delete_modules(user, step):
    from plane.db.models import Module, ModuleIssue

    with _acting(user):
        ModuleIssue.objects.filter(module_id__in=step["ids"]).delete()
        Module.objects.filter(pk__in=step["ids"]).delete()


def _apply_restore_modules(user, step):
    from plane.db.models import Module

    with _acting(user):
        Module.objects.filter(pk__in=step["ids"]).update(archived_at=None, updated_at=timezone.now())


def _apply_archive_modules(user, step):
    from plane.db.models import Module

    with _acting(user):
        Module.objects.filter(pk__in=step["ids"]).update(archived_at=timezone.now(), updated_at=timezone.now())


def _apply_set_modules(user, step):
    from plane.db.models import Module, ModuleMember

    with _acting(user):
        for item in step.get("items") or []:
            module = Module.objects.filter(pk=item.get("id")).first()
            if module is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(module, field, value)
            module.save()
            if "member_ids" in item:
                ModuleMember.objects.filter(module=module, deleted_at__isnull=True).delete()
                for member_id in item.get("member_ids") or []:
                    ModuleMember.objects.create(
                        module=module,
                        member_id=member_id,
                        project_id=module.project_id,
                        workspace_id=module.workspace_id,
                    )


def _apply_remove_module_link(user, step):
    from plane.db.models import ModuleLink

    with _acting(user):
        ModuleLink.objects.filter(pk=step["id"]).delete()


def _apply_add_module_link(user, step):
    from plane.db.models import ModuleLink

    with _acting(user):
        if step.get("module_id"):
            ModuleLink.objects.get_or_create(
                module_id=step["module_id"], url=step.get("url") or "", defaults={"title": step.get("title")}
            )


def _apply_remove_items_from_module(user, step):
    from plane.db.models import ModuleIssue

    with _acting(user):
        ModuleIssue.objects.filter(
            module_id=step["module_id"], issue_id__in=step.get("ids") or [], deleted_at__isnull=True
        ).delete()


def _apply_add_items_to_module(user, step):
    from plane.db.models import ModuleIssue

    with _acting(user):
        for issue_id in step.get("ids") or []:
            ModuleIssue.objects.get_or_create(module_id=step["module_id"], issue_id=issue_id)


def _apply_move_items(user, step):
    from plane.db.models import ModuleIssue

    with _acting(user):
        with transaction.atomic():
            for issue_id in step.get("ids") or []:
                ModuleIssue.objects.get_or_create(module_id=step["target_module_id"], issue_id=issue_id)
                ModuleIssue.objects.filter(
                    module_id=step["source_module_id"], issue_id=issue_id, deleted_at__isnull=True
                ).delete()


def _apply_delete_cycles(user, step):
    from plane.db.models import Cycle, CycleIssue

    with _acting(user):
        CycleIssue.objects.filter(cycle_id__in=step["ids"]).delete(soft=False)
        Cycle.objects.filter(pk__in=step["ids"]).delete(soft=False)


def _apply_restore_cycles(user, step):
    from plane.db.models import Cycle

    with _acting(user):
        Cycle.objects.filter(pk__in=step["ids"]).update(archived_at=None, updated_at=timezone.now())


def _apply_archive_cycles(user, step):
    from plane.db.models import Cycle

    with _acting(user):
        Cycle.objects.filter(pk__in=step["ids"]).update(archived_at=timezone.now(), updated_at=timezone.now())


def _apply_set_cycles(user, step):
    from plane.db.models import Cycle

    with _acting(user):
        for item in step.get("items") or []:
            cycle = Cycle.objects.filter(pk=item.get("id")).first()
            if cycle is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(cycle, field, value)
            cycle.save()


def _apply_add_items_to_cycle(user, step):
    from plane.db.models import CycleIssue

    with _acting(user):
        for issue_id in step.get("ids") or []:
            CycleIssue.objects.get_or_create(cycle_id=step["cycle_id"], issue_id=issue_id)


def _apply_remove_items_from_cycle(user, step):
    from plane.db.models import CycleIssue

    with _acting(user):
        CycleIssue.objects.filter(
            cycle_id=step["cycle_id"], issue_id__in=step.get("ids") or [], deleted_at__isnull=True
        ).delete()


def _apply_archive_pages(user, step):
    from plane.db.models import Page

    with _acting(user):
        Page.objects.filter(pk__in=step["ids"]).update(archived_at=timezone.now(), updated_at=timezone.now())


def _apply_restore_pages(user, step):
    from plane.db.models import Page

    with _acting(user):
        Page.objects.filter(pk__in=step["ids"]).update(archived_at=None, updated_at=timezone.now())


def _apply_set_pages(user, step):
    from plane.db.models import Page

    with _acting(user):
        for item in step.get("items") or []:
            page = Page.objects.filter(pk=item.get("id")).first()
            if page is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(page, field, value)
            page.save()


def _apply_archive_projects(user, step):
    from plane.db.models import Project

    with _acting(user):
        Project.objects.filter(pk__in=step["ids"]).update(archived_at=timezone.now(), updated_at=timezone.now())


def _apply_restore_projects(user, step):
    from plane.db.models import Project

    with _acting(user):
        Project.objects.filter(pk__in=step["ids"]).update(archived_at=None, updated_at=timezone.now())


def _apply_set_projects(user, step):
    from plane.db.models import Project

    with _acting(user):
        for item in step.get("items") or []:
            project = Project.objects.filter(pk=item.get("id")).first()
            if project is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(project, field, value)
            project.save()


def _apply_move_items_to_project(user, step):
    """Put moved work items back: original project, identifier and links.

    Each item is restored inside its own savepoint so one item that can no
    longer be restored (its original project was deleted, say) does not stop the
    others; the links are re-pointed at the original project's rows, by name.
    """
    from plane.db.models import (
        Cycle,
        CycleIssue,
        Issue,
        IssueAssignee,
        IssueLabel,
        IssueSequence,
        Label,
        Module,
        ModuleIssue,
        Project,
    )

    with _acting(user):
        for item in step.get("items") or []:
            issue = Issue.objects.filter(pk=item.get("id")).first()
            project = Project.objects.filter(pk=item.get("project_id")).first()
            if issue is None or project is None:
                continue
            with transaction.atomic():
                issue.project = project
                issue.workspace_id = project.workspace_id
                issue.sequence_id = item.get("sequence_id") or issue.sequence_id
                issue.state_id = item.get("state_id")
                issue.estimate_point_id = item.get("estimate_point_id")
                issue.parent_id = item.get("parent_id")
                issue.save()
                IssueSequence.objects.get_or_create(
                    issue=issue,
                    project=project,
                    defaults={"sequence": issue.sequence_id, "workspace_id": project.workspace_id},
                )
                if item.get("sequence_id"):
                    IssueSequence.objects.filter(issue=issue).update(sequence=item["sequence_id"])

                IssueAssignee.objects.filter(issue=issue).delete()
                if item.get("assignee_ids"):
                    IssueAssignee.objects.bulk_create(
                        [
                            IssueAssignee(
                                assignee_id=assignee,
                                issue=issue,
                                project_id=project.id,
                                workspace_id=project.workspace_id,
                            )
                            for assignee in item["assignee_ids"]
                        ],
                        ignore_conflicts=True,
                    )

                IssueLabel.objects.filter(issue=issue).delete()
                labels = list(
                    Label.objects.filter(
                        project=project, name__in=item.get("label_names") or [], deleted_at__isnull=True
                    )
                )
                if labels:
                    IssueLabel.objects.bulk_create(
                        [
                            IssueLabel(
                                label_id=label.id,
                                issue=issue,
                                project_id=project.id,
                                workspace_id=project.workspace_id,
                            )
                            for label in labels
                        ],
                        ignore_conflicts=True,
                    )

                CycleIssue.objects.filter(issue=issue).delete()
                if item.get("cycle_name"):
                    cycle = Cycle.objects.filter(
                        project=project, name__iexact=item["cycle_name"], deleted_at__isnull=True
                    ).first()
                    if cycle is not None:
                        CycleIssue.objects.create(
                            cycle=cycle, issue=issue, project_id=project.id, workspace_id=project.workspace_id
                        )

                ModuleIssue.objects.filter(issue=issue).delete()
                if item.get("module_name"):
                    module = Module.objects.filter(
                        project=project, name__iexact=item["module_name"], deleted_at__isnull=True
                    ).first()
                    if module is not None:
                        ModuleIssue.objects.create(
                            module=module, issue=issue, project_id=project.id, workspace_id=project.workspace_id
                        )


def _apply_set_project_members(user, step):
    from plane.db.models import ProjectMember

    with _acting(user):
        for member in step.get("members") or []:
            ProjectMember.objects.filter(project_id=step["project_id"], member_id=member.get("member_id")).update(
                role=member.get("role"), is_active=member.get("is_active", True), updated_at=timezone.now()
            )


def _apply_delete_sticky(user, step):
    from plane.db.models import Sticky

    with _acting(user):
        Sticky.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_set_stickies(user, step):
    from plane.db.models import Sticky

    with _acting(user):
        for item in step.get("items") or []:
            sticky = Sticky.objects.filter(pk=item.get("id")).first()
            if sticky is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(sticky, field, value)
            sticky.save()


def _apply_delete_quick_links(user, step):
    from plane.db.models import WorkspaceUserLink

    with _acting(user):
        WorkspaceUserLink.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_set_quick_links(user, step):
    from plane.db.models import WorkspaceUserLink

    with _acting(user):
        for item in step.get("items") or []:
            link = WorkspaceUserLink.objects.filter(pk=item.get("id")).first()
            if link is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(link, field, value)
            link.save()


def _apply_delete_drafts(user, step):
    from plane.db.models import DraftIssue

    with _acting(user):
        DraftIssue.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_set_drafts(user, step):
    from plane.db.models import DraftIssue

    with _acting(user):
        for item in step.get("items") or []:
            draft = DraftIssue.objects.filter(pk=item.get("id")).first()
            if draft is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(draft, field, value)
            draft.save()


def _apply_set_templates(user, step):
    """Put a template's own fields back as they were before an edit."""
    from plane.db.models import ProjectTemplate

    with _acting(user):
        for item in step.get("items") or []:
            template = ProjectTemplate.all_objects.filter(pk=item.get("id")).first()
            if template is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(template, field, value)
            template.save()


def _apply_restore_templates(user, step):
    """Un-delete soft-deleted templates (their sections were never deleted)."""
    from plane.db.models import ProjectTemplate

    with _acting(user):
        for template_id in step.get("ids") or []:
            template = ProjectTemplate.all_objects.filter(pk=template_id).first()
            if template is None:
                continue
            template.deleted_at = None
            template.updated_by = user
            template.save(update_fields=["deleted_at", "updated_by", "updated_at"])


def _apply_set_template_sections(user, step):
    """Put every section of a template back: fields, order and live/deleted state.

    Rows are updated in place (never re-created), so a restored section keeps its
    id — the key a generated document's ``data-section-key`` node and a comment
    anchor already point at.
    """
    from plane.db.models import ProjectTemplateSection

    with _acting(user):
        for item in step.get("items") or []:
            section = ProjectTemplateSection.all_objects.filter(pk=item.get("id")).first()
            if section is None:
                continue
            _put_section_back(section, item)


def _put_section_back(section, item):
    """One section's fields, order and deleted state, in a single write.

    A section is first moved out of the way (a high temporary order, key
    cleared) so putting it back cannot collide with the row now holding either:
    the constraints are unique per template, and a plain update would meet them
    mid-write.
    """
    from django.utils.dateparse import parse_datetime

    from plane.db.models import ProjectTemplateSection

    ProjectTemplateSection.objects.filter(pk=section.pk).update(key="", order=100000 + int(section.order or 0))
    fields = dict(item.get("fields") or {})
    for field, value in fields.items():
        setattr(section, field, value)
    deleted_at = item.get("deleted_at")
    section.deleted_at = parse_datetime(deleted_at) if deleted_at else None
    section.save()


def _apply_delete_views(user, step):
    from plane.db.models import IssueView

    with _acting(user):
        IssueView.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_set_views(user, step):
    from plane.db.models import IssueView

    with _acting(user):
        for item in step.get("items") or []:
            view = IssueView.objects.filter(pk=item.get("id")).first()
            if view is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(view, field, value)
            view.save()


def _apply_delete_webhooks(user, step):
    from plane.db.models import Webhook

    with _acting(user):
        Webhook.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_set_webhooks(user, step):
    from plane.db.models import Webhook

    with _acting(user):
        for item in step.get("items") or []:
            webhook = Webhook.objects.filter(pk=item.get("id")).first()
            if webhook is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(webhook, field, value)
            webhook.save()


def _apply_set_webhook_active(user, step):
    from plane.db.models import Webhook

    with _acting(user):
        for item in step.get("items") or []:
            Webhook.objects.filter(pk=item.get("id")).update(
                is_active=bool(item.get("is_active")), updated_at=timezone.now()
            )


def _apply_mark_unread(user, step):
    from plane.db.models import Notification

    with _acting(user):
        Notification.objects.filter(pk__in=step["ids"]).update(read_at=None, updated_at=timezone.now())


def _apply_set_notification_state(user, step):
    from django.utils.dateparse import parse_datetime

    from plane.db.models import Notification

    with _acting(user):
        notification = Notification.objects.filter(pk=step.get("notification_id")).first()
        if notification is None:
            return
        archived = step.get("archived")
        notification.archived_at = timezone.now() if archived else None
        snoozed_till = step.get("snoozed_till")
        notification.snoozed_till = parse_datetime(snoozed_till) if snoozed_till else None
        notification.save(update_fields=["archived_at", "snoozed_till", "updated_at"])


def _apply_set_comment(user, step):
    from plane.db.models import IssueComment

    with _acting(user):
        for item in step.get("items") or []:
            comment = IssueComment.objects.filter(pk=item.get("id")).first()
            if comment is None:
                continue
            fields = item.get("fields") or {}
            if "comment_html" in fields:
                comment.comment_html = fields["comment_html"]
            comment.save()


def _apply_remove_comment_reaction(user, step):
    from plane.db.models import CommentReaction

    with _acting(user):
        CommentReaction.objects.filter(
            comment_id=step["comment_id"], actor=user, reaction=step.get("reaction")
        ).delete()


def _apply_add_comment_reaction(user, step):
    from plane.db.models import CommentReaction

    with _acting(user):
        CommentReaction.objects.get_or_create(comment_id=step["comment_id"], actor=user, reaction=step.get("reaction"))


def _apply_delete_page_comment(user, step):
    from plane.db.models import PageComment

    with _acting(user):
        PageComment.objects.filter(pk=step["id"]).delete()


def _apply_set_page_comment(user, step):
    """Restore a page comment's body (an undone edit or attached file)."""
    from plane.db.models import PageComment

    with _acting(user):
        for item in step.get("items") or []:
            comment = PageComment.objects.filter(pk=item.get("id")).first()
            if comment is None:
                continue
            fields = item.get("fields") or {}
            if "comment_html" in fields:
                comment.comment_html = fields["comment_html"]
            comment.save()


def _apply_set_page_comment_thread(user, step):
    """Restore the resolve state of the comments in a page thread."""
    from plane.db.models import PageComment

    with _acting(user):
        for state in step.get("states") or []:
            comment = PageComment.objects.filter(pk=state.get("id")).first()
            if comment is None:
                continue
            resolved = bool(state.get("resolved"))
            if state.get("anchor") == "primary":
                comment.resolved_at = timezone.now() if resolved else None
                comment.save(update_fields=["resolved_at", "updated_at"])
            else:
                extras = list(comment.extra_anchors or [])
                index = state.get("anchor")
                if isinstance(index, int) and 0 <= index < len(extras):
                    extras[index] = {
                        **extras[index],
                        "resolved_at": timezone.now().isoformat() if resolved else None,
                    }
                    comment.extra_anchors = extras
                    comment.save(update_fields=["extra_anchors", "updated_at"])


def _apply_delete_page_asset(user, step):
    """Delete one page asset that an undone attachment created."""
    from plane.db.models import FileAsset

    with _acting(user):
        FileAsset.objects.filter(pk=step["id"]).delete()


def _apply_set_page_assets(user, step):
    """Restore a page body and delete only the file the undone call added."""
    from plane.db.models import FileAsset, Page

    with _acting(user):
        page = Page.objects.filter(pk=step.get("page_id")).first()
        if page is not None and step.get("page"):
            page.description_html = step["page"].get("description_html")
            page.save()
        keep = step.get("assets") or []
        remove = [asset_id for asset_id in step.get("remove") or [] if asset_id not in keep]
        if remove:
            FileAsset.objects.filter(pk__in=remove).delete()


def _apply_set_intake_items(user, step):
    from plane.db.models import IntakeIssue

    with _acting(user):
        for item in step.get("items") or []:
            intake_item = IntakeIssue.objects.filter(pk=item.get("id")).first()
            if intake_item is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(intake_item, field, value)
            intake_item.save()


def _apply_set_labels(user, step):
    from plane.db.models import Label

    with _acting(user):
        for item in step.get("items") or []:
            label = Label.objects.filter(pk=item.get("id")).first()
            if label is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(label, field, value)
            label.save()


def _apply_delete_labels(user, step):
    from plane.db.models import Label

    with _acting(user):
        Label.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_restore_labels(user, step):
    from plane.db.models import Label

    with _acting(user):
        Label.all_objects.filter(pk__in=step["ids"]).update(deleted_at=None, updated_at=timezone.now())


def _apply_set_states(user, step):
    from plane.db.models import State

    with _acting(user):
        for item in step.get("items") or []:
            state = State.objects.filter(pk=item.get("id")).first()
            if state is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(state, field, value)
            state.save()


def _apply_delete_states(user, step):
    from plane.db.models import State

    with _acting(user):
        State.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_restore_state(user, step):
    from plane.db.models import State

    with _acting(user):
        State.all_state_objects.filter(pk__in=step["ids"]).update(deleted_at=None, updated_at=timezone.now())


def _apply_restore_state_items(user, step):
    from plane.db.models import Issue

    with _acting(user):
        Issue.objects.filter(pk__in=step.get("issue_ids") or []).update(
            state_id=step["state_id"], updated_at=timezone.now()
        )


def _apply_set_estimate_points(user, step):
    from plane.db.models import EstimatePoint

    with _acting(user):
        for item in step.get("items") or []:
            point = EstimatePoint.objects.filter(pk=item.get("id")).first()
            if point is None:
                continue
            for field, value in (item.get("fields") or {}).items():
                setattr(point, field, value)
            point.save()


def _apply_delete_estimate_points(user, step):
    from plane.db.models import EstimatePoint

    with _acting(user):
        EstimatePoint.objects.filter(pk__in=[item["id"] for item in step.get("items") or []]).delete()


def _apply_set_descriptions(user, step):
    """Put a work item's or page's description back to a recorded HTML string."""
    from plane.utils.copilot_template import restore_description

    with _acting(user):
        restore_description(step.get("target_kind"), step.get("target_id"), step.get("html"))


def _apply_discard_template_runs(user, step):
    """Retire template runs an undone write created, so nothing fills them later."""
    from plane.db.models import Project
    from plane.utils.copilot_template import discard_generation

    with _acting(user):
        project = Project.objects.filter(pk=step.get("project_id")).first()
        if project is None:
            return
        for generation_id in step.get("generation_ids") or []:
            discard_generation(project, generation_id)


_OPS = {
    "archive_issues": _apply_archive_issues,
    "restore_issues": _apply_restore_issues,
    "set_issues": _apply_set_issues,
    "remove_relations": _apply_remove_relations,
    "add_relation": _apply_add_relation,
    "remove_issue_link": _apply_remove_issue_link,
    "remove_issue_attachment": _apply_remove_issue_attachment,
    "remove_reaction": _apply_remove_reaction,
    "add_reaction": _apply_add_reaction,
    "remove_subscribers": _apply_remove_subscribers,
    "add_subscribers": _apply_add_subscribers,
    "delete_comment": _apply_delete_comment,
    "set_thread_resolved": _apply_set_thread_resolved,
    "delete_modules": _apply_delete_modules,
    "restore_modules": _apply_restore_modules,
    "archive_modules": _apply_archive_modules,
    "set_modules": _apply_set_modules,
    "remove_module_link": _apply_remove_module_link,
    "add_module_link": _apply_add_module_link,
    "remove_items_from_module": _apply_remove_items_from_module,
    "add_items_to_module": _apply_add_items_to_module,
    "move_items": _apply_move_items,
    "move_items_to_project": _apply_move_items_to_project,
    "delete_cycles": _apply_delete_cycles,
    "restore_cycles": _apply_restore_cycles,
    "archive_cycles": _apply_archive_cycles,
    "set_cycles": _apply_set_cycles,
    "add_items_to_cycle": _apply_add_items_to_cycle,
    "remove_items_from_cycle": _apply_remove_items_from_cycle,
    "archive_pages": _apply_archive_pages,
    "restore_pages": _apply_restore_pages,
    "set_pages": _apply_set_pages,
    "archive_projects": _apply_archive_projects,
    "restore_projects": _apply_restore_projects,
    "set_projects": _apply_set_projects,
    "set_project_members": _apply_set_project_members,
    "delete_stickies": _apply_delete_sticky,
    "set_stickies": _apply_set_stickies,
    "delete_quick_links": _apply_delete_quick_links,
    "set_quick_links": _apply_set_quick_links,
    "delete_drafts": _apply_delete_drafts,
    "set_drafts": _apply_set_drafts,
    "delete_views": _apply_delete_views,
    "set_views": _apply_set_views,
    "delete_webhooks": _apply_delete_webhooks,
    "set_webhooks": _apply_set_webhooks,
    "set_webhook_active": _apply_set_webhook_active,
    "mark_unread": _apply_mark_unread,
    "set_notification_state": _apply_set_notification_state,
    "set_comment": _apply_set_comment,
    "remove_comment_reaction": _apply_remove_comment_reaction,
    "add_comment_reaction": _apply_add_comment_reaction,
    "delete_page_comment": _apply_delete_page_comment,
    "set_page_comment": _apply_set_page_comment,
    "set_page_comment_thread": _apply_set_page_comment_thread,
    "delete_page_asset": _apply_delete_page_asset,
    "set_page_assets": _apply_set_page_assets,
    "set_intake_items": _apply_set_intake_items,
    "set_labels": _apply_set_labels,
    "delete_labels": _apply_delete_labels,
    "restore_labels": _apply_restore_labels,
    "set_states": _apply_set_states,
    "delete_states": _apply_delete_states,
    "restore_state": _apply_restore_state,
    "restore_state_items": _apply_restore_state_items,
    "set_estimate_points": _apply_set_estimate_points,
    "delete_estimate_points": _apply_delete_estimate_points,
    "set_templates": _apply_set_templates,
    "restore_templates": _apply_restore_templates,
    "set_template_sections": _apply_set_template_sections,
    "set_descriptions": _apply_set_descriptions,
    "discard_template_runs": _apply_discard_template_runs,
}


#: Write tools that cannot be undone, with the one-line reason shown on the card.
NOT_UNDOABLE: dict[str, str] = {
    "create_agent_rule": (
        "An agent rule is configuration, not content; pause or edit it instead of undoing its creation."
    ),
    "update_agent_rule": "An agent rule edit is configuration; change it again instead of undoing.",
    "pause_agent_rule": "Pausing or resuming an agent is its own switch; resume it to reverse a pause.",
    "delete_agent_rule": "Deleted agent rules and their run history cannot be restored.",
    "delete_work_item": "Work items are deleted permanently and cannot be restored.",
    "delete_work_items": "Work items are deleted permanently and cannot be restored.",
    "delete_work_item_comment": "Comments are deleted permanently and cannot be restored.",
    "delete_page_comment": "Comments are deleted permanently and cannot be restored.",
    "invite_project_members": "Invitations are sent by email and cannot be recalled.",
    "create_work_items_from_table": "The rows created from a table cannot be reversed as one unit.",
    "delete_module": "Modules are deleted permanently and cannot be restored.",
    "transfer_unfinished_work": (
        "Transferring unfinished work overwrites the source cycle's progress snapshot and moves "
        "work items between cycles, which cannot be reversed automatically."
    ),
    "delete_page": "Pages are deleted permanently and cannot be restored.",
    "restore_page_version": (
        "This overwrites the page with an older version; restore the newer version from version history instead."
    ),
    "delete_sticky": "Stickies are deleted permanently and cannot be restored.",
    "sticky_to_work_item": "A sticky converted into a work item removes the sticky; it cannot be undone automatically.",
    "delete_quick_link": "Quick links are deleted permanently and cannot be restored.",
    "delete_draft": "Drafts are deleted permanently and cannot be restored.",
    "draft_to_work_item": "A draft converted into a work item removes the draft; it cannot be undone automatically.",
    "delete_view": "Saved views are deleted permanently and cannot be restored.",
    "delete_webhook": "Webhooks are deleted permanently and cannot be restored.",
    "vault_create_folder": "Vault folder operations are not reversible via undo.",
    "vault_save_file": "Vault file writes are not reversible via undo.",
    "vault_rename": "Vault renames are not reversible via undo.",
    "vault_move": "Vault moves are not reversible via undo.",
    "vault_delete": "Vault deletions are permanent and cannot be restored.",
    "export_work_items": "An export has no persistent state to undo.",
    "remember": "Personal memory is an additive note, not workspace data; forgetting it reverses the change.",
    "forget": "Forgetting a memory only removes the note; the copilot can propose it again.",
}


SNAPSHOT: dict[str, Callable] = {
    "create_work_item": _snap_create,
    "create_work_items": _snap_create,
    "apply_template": _snap_template_document,
    "apply_template_to_many": _snap_template_documents,
    "create_document_from_template": _snap_template_document,
    "fill_empty_sections": _snap_template_document,
    "convert_to_template": _snap_template_document,
    "convert_to_template_to_many": _snap_conversion_documents,
    "regenerate_template_section": _snap_template_run,
    "edit_template_card": _snap_template_run,
    "edit_template_row": _snap_template_run,
    "update_work_item": _snap_update_work_item,
    "update_work_items": _snap_update_work_items,
    "restore_work_item_description": _snap_work_item_description,
    "archive_work_item": partial(_snap_single_archivable, identifier_key="identifier"),
    "delete_work_item": partial(_snap_single_archivable, identifier_key="identifier"),
    "archive_work_items": _snap_bulk_issues,
    "delete_work_items": _snap_bulk_issues,
    "restore_work_item": partial(_snap_single_archivable, identifier_key="identifier"),
    "add_work_item_relation": _snap_relation,
    "remove_work_item_relation": _snap_relation_remove,
    "add_work_item_link": _snap_issue_keyed,
    "add_work_item_attachment": _snap_issue_keyed,
    "add_work_item_reaction": _snap_issue_keyed,
    "remove_work_item_reaction": _snap_issue_keyed,
    "add_work_item_subscribers": _snap_issue_keyed,
    "remove_work_item_subscribers": _snap_issue_keyed,
    "add_work_item_comment": _snap_create,
    "add_anchored_comment": _snap_create,
    "insert_visual": _snap_insert_visual,
    "insert_html_block": _snap_insert_visual,
    "resolve_thread": _snap_resolve_thread,
    "reply_to_thread": _snap_create,
    "create_module": _snap_create,
    "create_modules": _snap_create,
    "update_module": _snap_module_update,
    "add_module_link": _snap_create,
    "remove_module_link": _snap_create,
    "create_module_page": _snap_create,
    "link_module_page": _snap_module_page,
    "unlink_module_page": _snap_module_page,
    "remove_work_items_from_module": _snap_module_membership,
    "add_work_items_to_module": _snap_module_membership,
    "move_work_items": _snap_move_work_items,
    "move_work_items_to_project": _snap_move_to_project,
    "restore_module": partial(_snap_module_archivable, include_archived=True),
    "archive_module": _snap_module_archivable,
    "create_cycle": _snap_create,
    "update_cycle": _snap_cycle_update,
    "add_work_items_to_cycle": _snap_cycle_membership,
    "remove_work_items_from_cycle": _snap_cycle_membership,
    "restore_cycle": partial(_snap_cycle_archivable, include_archived=True),
    "archive_cycle": _snap_cycle_archivable,
    "create_page": _snap_create,
    "update_page": _snap_page_update,
    "append_page_section": _snap_page_update,
    "duplicate_page": _snap_create,
    "set_page_lock": partial(_snap_page_simple, fields=("is_locked",)),
    "set_page_access": partial(_snap_page_simple, fields=("access",)),
    "archive_page": _snap_page_archivable,
    "create_project": _snap_create,
    "update_project": _snap_project_update,
    "archive_project": _snap_project_archivable,
    "restore_project": _snap_project_archivable,
    "add_project_members": _snap_project_members,
    "remove_project_members": _snap_project_members,
    "change_project_member_role": _snap_project_members,
    "create_sticky": _snap_create,
    "update_sticky": _snap_sticky,
    "create_quick_link": _snap_create,
    "update_quick_link": _snap_quick_link,
    "create_draft": _snap_create,
    "update_draft": _snap_draft,
    "create_view": _snap_create,
    "update_view": _snap_view,
    "create_webhook": _snap_create,
    "update_webhook": _snap_webhook,
    "enable_webhook": _snap_webhook_active,
    "disable_webhook": _snap_webhook_active,
    "mark_notification_read": _snap_notification,
    "mark_all_notifications_read": _snap_all_notifications,
    "archive_notification": _snap_notification_state,
    "unarchive_notification": _snap_notification_state,
    "snooze_notification": _snap_notification_state,
    "edit_work_item_comment": _snap_comment,
    "add_work_item_comment_reaction": _snap_comment_reaction,
    "remove_work_item_comment_reaction": _snap_comment_reaction,
    "add_page_comment": _snap_page_comment,
    "add_comment_attachment": _snap_comment_body,
    "edit_page_comment": _snap_comment_body,
    "set_page_comment_resolved": _snap_page_comment_thread,
    "attach_file_to_page": _snap_page_assets,
    "accept_intake_item": _snap_accept_intake_item,
    "decline_intake_item": _snap_intake_status,
    "snooze_intake_item": _snap_intake_status,
    "mark_intake_duplicate": _snap_intake_status,
    "create_label": _snap_create,
    "update_label": _snap_label,
    "delete_label": _snap_label_delete,
    "create_state": _snap_create,
    "update_state": _snap_state,
    "delete_state": _snap_state_delete,
    "create_estimate_point": _snap_create,
    "update_estimate_point": _snap_estimate_point,
    "create_template": _snap_template,
    "update_template": _snap_template,
    "delete_template": _snap_template,
    "duplicate_template": _snap_template,
    "add_template_section": _snap_template_sections,
    "update_template_section": _snap_template_sections,
    "delete_template_section": _snap_template_sections,
    "reorder_template_sections": _snap_template_sections,
}


INVERSE: dict[str, Callable] = {
    "create_work_item": _inv_create_issue,
    "create_work_items": _inv_create_issues,
    "apply_template": _inv_restore_document,
    "apply_template_to_many": _inv_restore_documents,
    "create_document_from_template": _inv_restore_document,
    "fill_empty_sections": _inv_restore_document,
    "convert_to_template": _inv_restore_document,
    "convert_to_template_to_many": _inv_restore_converted_documents,
    "regenerate_template_section": _inv_restore_document,
    "edit_template_card": _inv_restore_document,
    "edit_template_row": _inv_restore_document,
    "update_work_item": _inv_restore_issues,
    "update_work_items": _inv_restore_issues,
    "restore_work_item_description": _inv_restore_issues,
    "archive_work_item": _inv_restore_issues,
    "archive_work_items": _inv_restore_issues,
    "restore_work_item": _inv_archive_again,
    "add_work_item_relation": _inv_add_relation,
    "remove_work_item_relation": _inv_remove_relation,
    "add_work_item_link": _inv_remove_link,
    "add_work_item_attachment": _inv_remove_attachment,
    "add_work_item_reaction": _inv_remove_reaction,
    "remove_work_item_reaction": _inv_add_reaction,
    "add_work_item_subscribers": _inv_remove_subscribers,
    "remove_work_item_subscribers": _inv_add_subscribers,
    "add_work_item_comment": _inv_delete_comment,
    "add_anchored_comment": _inv_delete_comment,
    "insert_visual": _inv_restore_visual,
    "insert_html_block": _inv_restore_visual,
    "resolve_thread": _inv_resolve_thread,
    "reply_to_thread": _inv_reply_to_thread,
    "create_module": _inv_create_module,
    "create_modules": _inv_create_modules,
    "update_module": _inv_restore_modules,
    "add_module_link": _inv_add_module_link,
    "remove_module_link": _inv_restore_module_link,
    "create_module_page": _inv_delete_page,
    "link_module_page": _inv_restore_module_page,
    "unlink_module_page": _inv_restore_module_page,
    "remove_work_items_from_module": _inv_remove_items_from_module,
    "add_work_items_to_module": _inv_add_items_to_module,
    "move_work_items": _inv_move_work_items,
    "move_work_items_to_project": _inv_move_to_project,
    "restore_module": _inv_archive_modules,
    "archive_module": _inv_restore_modules,
    "create_cycle": _inv_create_cycle,
    "update_cycle": _inv_restore_cycles,
    "add_work_items_to_cycle": _inv_add_items_to_cycle,
    "remove_work_items_from_cycle": _inv_remove_items_from_cycle,
    "restore_cycle": _inv_archive_cycles,
    "archive_cycle": _inv_restore_cycles,
    "create_page": _inv_delete_page,
    "update_page": _inv_restore_page_fields,
    "append_page_section": _inv_restore_page_fields,
    "duplicate_page": _inv_delete_page,
    "set_page_lock": _inv_restore_page_fields,
    "set_page_access": _inv_restore_page_fields,
    "archive_page": _inv_restore_pages,
    "create_project": _inv_create_project,
    "update_project": _inv_restore_projects,
    "archive_project": _inv_restore_projects,
    "restore_project": _inv_archive_project,
    "add_project_members": _inv_project_members,
    "remove_project_members": _inv_project_members,
    "change_project_member_role": _inv_project_members,
    "create_sticky": partial(_inv_delete_entity, op="delete_stickies", entity_label="sticky"),
    "update_sticky": partial(_inv_restore_entity_fields, op="set_stickies", entity_label="sticky"),
    "create_quick_link": partial(_inv_delete_entity, op="delete_quick_links", entity_label="quick link"),
    "update_quick_link": partial(_inv_restore_entity_fields, op="set_quick_links", entity_label="quick link"),
    "create_draft": partial(_inv_delete_entity, op="delete_drafts", entity_label="draft"),
    "update_draft": partial(_inv_restore_entity_fields, op="set_drafts", entity_label="draft"),
    "create_view": partial(_inv_delete_entity, op="delete_views", entity_label="view"),
    "update_view": partial(_inv_restore_entity_fields, op="set_views", entity_label="view"),
    "create_webhook": partial(_inv_delete_entity, op="delete_webhooks", entity_label="webhook"),
    "update_webhook": partial(_inv_restore_entity_fields, op="set_webhooks", entity_label="webhook"),
    "enable_webhook": _inv_webhook_active,
    "disable_webhook": _inv_webhook_active,
    "mark_notification_read": _inv_notification_unread,
    "mark_all_notifications_read": _inv_notification_unread,
    "archive_notification": _inv_notification_state,
    "unarchive_notification": _inv_notification_state,
    "snooze_notification": _inv_notification_state,
    "edit_work_item_comment": _inv_restore_comment,
    "add_work_item_comment_reaction": _inv_remove_comment_reaction,
    "remove_work_item_comment_reaction": _inv_add_comment_reaction,
    "add_page_comment": _inv_delete_page_comment,
    "add_comment_attachment": _inv_restore_comment_body,
    "edit_page_comment": _inv_restore_comment_body,
    "set_page_comment_resolved": _inv_restore_page_comment_thread,
    "attach_file_to_page": _inv_remove_page_attachment,
    "accept_intake_item": _inv_accept_intake_item,
    "decline_intake_item": _inv_restore_intake,
    "snooze_intake_item": _inv_restore_intake,
    "mark_intake_duplicate": _inv_restore_intake,
    "create_label": partial(_inv_delete_entity, op="delete_labels", entity_label="label"),
    "update_label": partial(_inv_restore_entity_fields, op="set_labels", entity_label="label"),
    "delete_label": _inv_restore_labels,
    "create_state": partial(_inv_delete_entity, op="delete_states", entity_label="state"),
    "update_state": partial(_inv_restore_entity_fields, op="set_states", entity_label="state"),
    "delete_state": _inv_restore_state,
    "create_estimate_point": partial(_inv_delete_entity, op="delete_estimate_points", entity_label="estimate point"),
    "create_template": _inv_restore_template_delete,
    "update_template": _inv_restore_template,
    "delete_template": _inv_restore_template_delete,
    "duplicate_template": _inv_restore_template_delete,
    "update_template_section": _inv_restore_template_sections,
    "delete_template_section": _inv_restore_template_sections,
    # Listed after delete/update so a restore that shares an ``order`` with a
    # just-restored section still puts both back.
    "add_template_section": _inv_restore_template_sections,
    "reorder_template_sections": _inv_restore_template_sections,
    "update_estimate_point": partial(
        _inv_restore_entity_fields, op="set_estimate_points", entity_label="estimate point"
    ),
}


def annotate(registry) -> None:
    """Wire ``snapshot`` / ``inverse`` / ``undoable`` onto every write tool.

    Called once after all area modules have registered. A write tool that ends up
    with neither an inverse nor an explicit ``undoable=False`` is a coverage
    error, caught by ``test_ai_copilot_undo``.
    """
    for tool in registry:
        if tool.is_read:
            continue
        if tool.name in SNAPSHOT:
            tool.snapshot = SNAPSHOT[tool.name]
        if tool.name in INVERSE:
            tool.inverse = INVERSE[tool.name]
        if tool.name in NOT_UNDOABLE:
            tool.undoable = False
            tool.no_undo_reason = NOT_UNDOABLE[tool.name]
        elif tool.inverse is not None:
            tool.undoable = True
        else:
            tool.undoable = None


def capture(user, slug: str, tool: str, args: dict) -> dict:
    """Run a tool's snapshot for the acting user, swallowing lookup errors.

    ``before`` is captured pre-execution and ``after`` post-execution; the undo
    endpoint compares the two to detect a conflicting edit made in between.
    """
    from plane.utils.copilot.base import registry

    entry = registry.get(tool)
    if entry is None or entry.snapshot is None:
        return {}
    project = _resolve_project(user, slug, args.get("project_id"))
    project_id = str(project.id) if project is not None else None
    try:
        return entry.snapshot(user, slug, args, project, project_id) or {}
    except Exception:  # noqa: BLE001 - a snapshot failure must never block a write
        return {}


def build_plan(tool: str, args: dict, before: dict, result: dict) -> dict:
    """The undo plan for an applied write, or ``{"undoable": false, …}``."""
    from plane.utils.copilot.base import registry

    entry = registry.get(tool)
    if entry is None:
        return _not_undoable("This change cannot be undone.")
    if entry.inverse is None:
        return _not_undoable(entry.no_undo_reason or "This change cannot be undone.")
    try:
        plan = entry.inverse(args, before, result)
    except Exception:  # noqa: BLE001 - a bad inverse degrades to not-undoable, never crashes
        return _not_undoable("This change cannot be undone.")
    if not isinstance(plan, dict) or "undoable" not in plan:
        return _not_undoable("This change cannot be undone.")
    return plan


def apply_plan(user, slug: str, plan: dict) -> dict:
    """Apply an undo plan as the acting user. Returns ``{"error": …}`` on failure."""
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not steps:
        return {"error": "Nothing to undo."}
    applied = 0
    errors = []
    for step in steps:
        op = step.get("op") if isinstance(step, dict) else None
        handler = _OPS.get(op)
        if handler is None:
            errors.append(f"Unknown undo step {op}")
            continue
        try:
            handler(user, step)
            applied += 1
        except Exception as exc:  # noqa: BLE001 - record and carry on; other steps still run
            errors.append(f"{op}: {exc.__class__.__name__}")
    result: dict = {"applied": applied}
    if errors:
        result["error"] = "; ".join(errors)
    return result


def diff_snapshots(after: dict, current: dict, prefix: str = "") -> list[str]:
    """The dotted paths whose value differs between ``after`` and ``current``.

    Used by the undo endpoint to name the fields a third party changed since the
    copilot's edit, before offering "undo untouched / undo anyway / cancel".
    """
    return _diff(after, current, prefix)


def _diff(after, current, prefix: str) -> list[str]:
    changed: list[str] = []
    if isinstance(after, dict) and isinstance(current, dict):
        for key, after_value in after.items():
            path = f"{prefix}.{key}" if prefix else key
            if key not in current:
                changed.append(path)
            else:
                changed.extend(_diff(after_value, current[key], path))
        for key in current:
            if key not in after:
                changed.append(f"{prefix}.{key}" if prefix else key)
    elif isinstance(after, list) and isinstance(current, list):
        if len(after) != len(current):
            changed.append(f"{prefix}.length" if prefix else "length")
        for index, (a, c) in enumerate(zip(after, current)):
            changed.extend(_diff(a, c, f"{prefix}.{index}" if prefix else str(index)))
    elif after != current:
        changed.append(prefix or ".")
    return changed

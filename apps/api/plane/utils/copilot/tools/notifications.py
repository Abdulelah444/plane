# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""notifications Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Notification,
)
from plane.utils.copilot._helpers import (
    _is_workspace_member,
    _notification_row,
    _resolve_notification,
)
from plane.utils.copilot_registry import (
    page_queryset,
)
from django.utils import timezone
from crum import set_current_user

def _run_list_notifications(user, slug, args):
    queryset = Notification.objects.filter(workspace__slug=slug, receiver=user)
    query = (args.get("query") or "").strip()
    if query:
        from django.db.models import Q as _Q

        queryset = queryset.filter(_Q(title__icontains=query) | _Q(message_stripped__icontains=query))
    if args.get("read") is not None:
        queryset = queryset.filter(read_at__isnull=not args["read"])
    if args.get("archived") is not None:
        queryset = queryset.filter(archived_at__isnull=not args["archived"])

    queryset = queryset.select_related("project", "triggered_by").order_by("-created_at")
    page = page_queryset(
        queryset, args.get("cursor"), row_mapper=lambda notification: _notification_row(slug, notification)
    )
    result = {
        "notifications": page["page"],
        "count": page["count"],
        "truncated": page["truncated"],
        "next_cursor": page["next_cursor"],
    }
    if page["truncated"]:
        result["hint"] = "Pass `next_cursor` to page through the notifications."
    return result


def _run_unread_notifications(user, slug, args):
    queryset = Notification.objects.filter(workspace__slug=slug, receiver=user).filter(
        read_at__isnull=True, archived_at__isnull=True
    )
    queryset = queryset.select_related("project", "triggered_by").order_by("-created_at")
    page = page_queryset(
        queryset, args.get("cursor"), row_mapper=lambda notification: _notification_row(slug, notification)
    )
    result = {
        "notifications": page["page"],
        "count": page["count"],
        "truncated": page["truncated"],
        "next_cursor": page["next_cursor"],
    }
    if page["truncated"]:
        result["hint"] = "Pass `next_cursor` to page through the notifications."
    result["unread_count"] = page["count"]
    return result


def _run_get_notification(user, slug, args):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {"error": "Notification not found or access denied"}
    row = _notification_row(slug, notification)
    row["message"] = notification.message_stripped or ""
    return row


def _execute_mark_notification_read(user, slug, args, project, project_id):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {"error": "Notification not found or access denied"}
    set_current_user(user)
    try:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(notification.id), "read": True}


def _execute_mark_all_notifications_read(user, slug, args, project, project_id):
    if not _is_workspace_member(user, slug):
        return {"error": "Workspace not found or access denied"}
    now = timezone.now()
    set_current_user(user)
    try:
        updated = (
            Notification.objects.filter(workspace__slug=slug, receiver=user, read_at__isnull=True)
            .update(read_at=now, updated_at=now)
        )
    finally:
        set_current_user(None)
    return {"marked_read": updated}

# ------------------------------------------------------------------
# Projects (workspace admins only)
# ------------------------------------------------------------------


def _describe_list_notifications(user, slug, args):
    return "Run list_notifications"


def _describe_unread_notifications(user, slug, args):
    return "Run unread_notifications"


def _describe_get_notification(user, slug, args):
    return "Run get_notification"


def _describe_mark_notification_read(user, slug, args):
    return "Mark a notification as read"


def _describe_mark_all_notifications_read(user, slug, args):
    return "Mark all notifications as read"


def _activity_list_notifications(args, index, total):
    return "Listing notifications"


def _activity_unread_notifications(args, index, total):
    return "Summarising unread notifications"


def _activity_get_notification(args, index, total):
    return "Reading a notification"


TOOLS = [
    Tool(
        name='list_notifications',
        tier="read",
        area='notifications',
        schema={
            "type": "function",
            "function": {
                "name": "list_notifications",
                "description": (
                    "List the user's notifications, newest first, paged with next_cursor. Filter with "
                    "read (true/false), archived (true/false) or a text query. Each entry carries a "
                    "`link` to the item it is about."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "read": {"type": "boolean"},
                        "archived": {"type": "boolean"},
                        "cursor": {"type": "string"},
                    },
                    "required": [],
                },
            },
            },
        run=_run_list_notifications,
        describe=_describe_list_notifications,
        activity_line=_activity_list_notifications,
    ),
    Tool(
        name='unread_notifications',
        tier="read",
        area='notifications',
        schema={
            "type": "function",
            "function": {
                "name": "unread_notifications",
                "description": (
                    "The user's unread notifications with a link to each item — use this to answer "
                    "\"what needs my attention?\" It returns the count and the unread list, each entry "
                    "with a `link` to the item it is about."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"cursor": {"type": "string"}},
                    "required": [],
                },
            },
            },
        run=_run_unread_notifications,
        describe=_describe_unread_notifications,
        activity_line=_activity_unread_notifications,
    ),
    Tool(
        name='get_notification',
        tier="read",
        area='notifications',
        schema={
            "type": "function",
            "function": {
                "name": "get_notification",
                "description": "Read one of the user's notifications: its title, message and a link to its item.",
                "parameters": {
                    "type": "object",
                    "properties": {"notification_id": {"type": "string"}},
                    "required": ["notification_id"],
                },
            },
            },
        run=_run_get_notification,
        describe=_describe_get_notification,
        activity_line=_activity_get_notification,
    ),
    Tool(
        name='mark_notification_read',
        tier="mutating",
        area='notifications',
        schema={
            "type": "function",
            "function": {
                "name": "mark_notification_read",
                "description": "Mark one of the user's notifications as read. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {"notification_id": {"type": "string"}},
                    "required": ["notification_id"],
                },
            },
            },
        execute=_execute_mark_notification_read,
        describe=_describe_mark_notification_read,
        workspace=True,
    ),
    Tool(
        name='mark_all_notifications_read',
        tier="mutating",
        area='notifications',
        schema={
            "type": "function",
            "function": {
                "name": "mark_all_notifications_read",
                "description": "Mark every unread notification the user has as read. Requires approval.",
                "parameters": {"type": "object", "properties": {}},
            },
            },
        execute=_execute_mark_all_notifications_read,
        describe=_describe_mark_all_notifications_read,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

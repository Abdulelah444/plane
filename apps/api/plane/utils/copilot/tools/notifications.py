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
from django.utils.dateparse import parse_date, parse_datetime
from crum import set_current_user


def _page_notification_row(slug, notification, row):
    """Describe a page notification: page name, link, snippet and thread.

    Page notifications (page mentions, comment mentions and replies) carry
    ``data`` in the shape task 5 writes (``page_notification_data``). The
    shared row reads an ``issue`` payload only, so add the page fields and
    build the deep link the inbox uses: the module Page tab when the page is a
    module page, otherwise the page route, with ``?thread=`` when the
    notification is about a comment thread.
    """
    if (notification.entity_name or "").strip().lower() != "page":
        return row
    from urllib.parse import urlencode

    data = notification.data if isinstance(notification.data, dict) else {}
    page = data.get("page") if isinstance(data.get("page"), dict) else {}
    module_id = data.get("module_id") or page.get("module_id") or None
    thread_id = data.get("thread_id") or None
    row["page_name"] = data.get("name") or page.get("name") or ""
    row["snippet"] = data.get("snippet") or ""
    row["thread_id"] = thread_id
    row["module_id"] = module_id
    row["notification_type"] = data.get("type") or page.get("type") or ""
    project_id = row.get("project_id") or data.get("project_id")
    page_id = row.get("entity_identifier") or data.get("page_id")
    if project_id and page_id:
        if module_id:
            base = f"/{slug}/projects/{project_id}/modules/{module_id}"
            params = {"tab": "page"}
        else:
            base = f"/{slug}/projects/{project_id}/pages/{page_id}"
            params = {}
        if thread_id:
            params["thread"] = thread_id
        query = urlencode(params) if params else ""
        row["link"] = f"{base}?{query}" if query else base
    return row


def _row(slug, notification):
    row = _notification_row(slug, notification)
    return _page_notification_row(slug, notification, row)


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
    page = page_queryset(queryset, args.get("cursor"), row_mapper=lambda notification: _row(slug, notification))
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
    page = page_queryset(queryset, args.get("cursor"), row_mapper=lambda notification: _row(slug, notification))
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
    row = _row(slug, notification)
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
        updated = Notification.objects.filter(workspace__slug=slug, receiver=user, read_at__isnull=True).update(
            read_at=now, updated_at=now
        )
    finally:
        set_current_user(None)
    return {"marked_read": updated}


# ------------------------------------------------------------------
# Projects (workspace admins only)
# ------------------------------------------------------------------


def _execute_archive_notification(user, slug, args, project, project_id):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {"error": "Notification not found or access denied"}
    set_current_user(user)
    try:
        notification.archived_at = timezone.now()
        notification.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(notification.id), "archived": True}


def _execute_unarchive_notification(user, slug, args, project, project_id):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {"error": "Notification not found or access denied"}
    set_current_user(user)
    try:
        notification.archived_at = None
        notification.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(notification.id), "archived": False}


def _execute_snooze_notification(user, slug, args, project, project_id):
    notification = _resolve_notification(user, slug, args.get("notification_id") or "")
    if notification is None:
        return {"error": "Notification not found or access denied"}
    raw = args.get("snoozed_till")
    if raw in (None, "", "none", "clear", "unsnooze"):
        snoozed_till = None
    else:
        snoozed_till = parse_datetime(str(raw)) if isinstance(raw, str) else None
        if snoozed_till is None:
            parsed_date = parse_date(str(raw)) if isinstance(raw, str) else None
            if parsed_date is None:
                return {"error": "snoozed_till must be an ISO datetime (or a YYYY-MM-DD date)"}
            from datetime import datetime as _datetime
            from datetime import time as _time

            snoozed_till = timezone.make_aware(
                _datetime.combine(parsed_date, _time.max), timezone.get_current_timezone()
            )
    # Interpret naive datetimes as UTC, mirroring the notification serializer.
    if snoozed_till is not None and timezone.is_naive(snoozed_till):
        snoozed_till = timezone.make_aware(snoozed_till, timezone.utc)
    set_current_user(user)
    try:
        notification.snoozed_till = snoozed_till
        notification.save(update_fields=["snoozed_till", "updated_at"])
    finally:
        set_current_user(None)
    return {
        "id": str(notification.id),
        "snoozed_till": snoozed_till.isoformat() if snoozed_till else None,
    }


def _describe_archive_notification(user, slug, args):
    return "Archive a notification"


def _describe_unarchive_notification(user, slug, args):
    return "Unarchive a notification"


def _describe_snooze_notification(user, slug, args):
    return "Snooze a notification"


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
        name="list_notifications",
        tier="read",
        area="notifications",
        schema={
            "type": "function",
            "function": {
                "name": "list_notifications",
                "description": (
                    "List the user's notifications, newest first, paged with next_cursor. Filter with "
                    "read (true/false), archived (true/false) or a text query. Each entry carries a "
                    "`link` to the item it is about. Work item notifications name the issue; page "
                    "notifications name the page (`page_name`), its snippet, the thread they belong "
                    "to (`thread_id`) and a link to the page or the module's Page tab."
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
        name="unread_notifications",
        tier="read",
        area="notifications",
        schema={
            "type": "function",
            "function": {
                "name": "unread_notifications",
                "description": (
                    "The user's unread notifications with a link to each item (work items and pages) "
                    '— use this to answer "what needs my attention?" It returns the count and the '
                    "unread list, each entry with a `link` to the item it is about; page "
                    "notifications also carry the page name, snippet and thread."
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
        name="get_notification",
        tier="read",
        area="notifications",
        schema={
            "type": "function",
            "function": {
                "name": "get_notification",
                "description": (
                    "Read one of the user's notifications: its title, message and a link to its item. "
                    "A page notification names the page, its snippet, the thread and the link to the "
                    "page or module Page tab."
                ),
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
        name="mark_notification_read",
        tier="mutating",
        area="notifications",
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
        name="mark_all_notifications_read",
        tier="mutating",
        area="notifications",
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
    Tool(
        name="archive_notification",
        tier="mutating",
        area="notifications",
        schema={
            "type": "function",
            "function": {
                "name": "archive_notification",
                "description": (
                    "Archive one of the user's notifications (reversible with "
                    "unarchive_notification). Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"notification_id": {"type": "string"}},
                    "required": ["notification_id"],
                },
            },
        },
        execute=_execute_archive_notification,
        describe=_describe_archive_notification,
        workspace=True,
    ),
    Tool(
        name="unarchive_notification",
        tier="mutating",
        area="notifications",
        schema={
            "type": "function",
            "function": {
                "name": "unarchive_notification",
                "description": "Unarchive one of the user's archived notifications. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {"notification_id": {"type": "string"}},
                    "required": ["notification_id"],
                },
            },
        },
        execute=_execute_unarchive_notification,
        describe=_describe_unarchive_notification,
        workspace=True,
    ),
    Tool(
        name="snooze_notification",
        tier="mutating",
        area="notifications",
        schema={
            "type": "function",
            "function": {
                "name": "snooze_notification",
                "description": (
                    "Snooze one of the user's notifications until a time. Pass snoozed_till as an "
                    "ISO datetime or a YYYY-MM-DD date (snoozed to the end of that day), or "
                    '"clear" to unsnooze. Requires approval.'
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "notification_id": {"type": "string"},
                        "snoozed_till": {
                            "type": "string",
                            "description": 'ISO datetime, YYYY-MM-DD, or "clear" to unsnooze',
                        },
                    },
                    "required": ["notification_id", "snoozed_till"],
                },
            },
        },
        execute=_execute_snooze_notification,
        describe=_describe_snooze_notification,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

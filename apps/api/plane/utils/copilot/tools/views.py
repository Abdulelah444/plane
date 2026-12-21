# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""views Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    IssueView,
)
from plane.utils.copilot._helpers import (
    _is_project_admin,
    _is_workspace_admin,
    _is_workspace_member,
    _resolve_view,
    _resolve_workspace,
    _view_filter_payload,
)
from crum import set_current_user

def _execute_create_view(user, slug, args, project, project_id):

    name = (args.get("name") or "").strip()
    if not name:
        return {"error": "A view name is required"}

    legacy, rich = _view_filter_payload(args.get("filters"))

    display = {}
    for key in ("group_by", "sub_group_by", "order_by", "layout", "sub_issue", "show_empty_groups"):
        if args.get(key) is not None:
            display[key] = args[key]
    display_properties = args.get("display_properties") if isinstance(args.get("display_properties"), dict) else {}

    payload = {
        "name": name,
        # IssueView access: 0 = private, 1 = public (the inverse of Page).
        "access": 0 if args.get("access") == "private" else 1,
        "rich_filters": rich,
    }
    if args.get("description"):
        payload["description"] = args["description"]
    if legacy:
        payload["filters"] = legacy
    if display:
        payload["display_filters"] = display
    if display_properties:
        payload["display_properties"] = display_properties

    set_current_user(user)
    try:
        if project is None:
            workspace = _resolve_workspace(slug)
            if workspace is None or not _is_workspace_member(user, slug):
                return {"error": "Workspace not found or access denied"}
            view = IssueView.objects.create(workspace=workspace, project=None, owned_by=user, **payload)
        else:
            view = IssueView.objects.create(workspace=project.workspace, project=project, owned_by=user, **payload)
    finally:
        set_current_user(None)
    return {
        "id": str(view.id),
        "name": view.name,
        "access": "private" if view.access == 0 else "public",
        "filters": legacy,
        "rich_filters": rich,
    }


def _execute_update_view(user, slug, args, project, project_id):
    view = _resolve_view(user, slug, args.get("view_id") or "", project_id)
    if view is None:
        return {"error": "View not found or access denied"}
    if view.is_locked:
        return {"error": "The view is locked"}
    if view.owned_by_id != user.id:
        return {"error": "Only the owner of the view can update it"}

    changes = {}
    if args.get("name"):
        changes["name"] = args["name"]
    if "description" in args and args["description"] is not None:
        changes["description"] = args["description"]
    if args.get("access"):
        changes["access"] = 0 if args["access"] == "private" else 1
    filters_arg = args.get("filters")
    if isinstance(filters_arg, dict):
        legacy, rich = _view_filter_payload(filters_arg)
        changes["filters"] = legacy
        changes["rich_filters"] = rich
    display = dict(view.display_filters or {})
    for key in ("group_by", "sub_group_by", "order_by", "layout", "sub_issue", "show_empty_groups"):
        if args.get(key) is not None:
            display[key] = args[key]
    if display != (view.display_filters or {}):
        changes["display_filters"] = display
    props = args.get("display_properties")
    if isinstance(props, dict):
        changes["display_properties"] = {**(view.display_properties or {}), **props}

    if not changes:
        return {"error": "Nothing to update"}

    set_current_user(user)
    try:
        for field, value in changes.items():
            setattr(view, field, value)
        view.save()
    finally:
        set_current_user(None)
    return {"id": str(view.id), "name": view.name, "updated": True}


def _execute_delete_view(user, slug, args, project, project_id):
    view = _resolve_view(user, slug, args.get("view_id") or "", project_id)
    if view is None:
        return {"error": "View not found or access denied"}
    can_admin = _is_project_admin(user, slug, project_id) if project_id else _is_workspace_admin(user, slug)
    if view.owned_by_id != user.id and not can_admin:
        return {"error": "Only the owner or an admin can delete the view"}
    view_id, name = str(view.id), view.name
    set_current_user(user)
    try:
        view.delete()
    finally:
        set_current_user(None)
    return {"id": view_id, "name": name, "deleted": True}

# ------------------------------------------------------------------
# Pages
# ------------------------------------------------------------------


def _describe_create_view(user, slug, args):
    where = "across the workspace" if not args.get("project_id") else "in this project"
    return f"Create saved view “{args.get('name', '')}” {where}"


def _describe_update_view(user, slug, args):
    return f"Update saved view {args.get('view_id', '')}"


def _describe_delete_view(user, slug, args):
    return f"Delete saved view “{args.get('view_id', '')}” permanently"


TOOLS = [
    Tool(
        name='create_view',
        tier="mutating",
        area='views',
        schema={
            "type": "function",
            "function": {
                "name": "create_view",
                "description": (
                    "Propose creating a saved view. Omit project_id to create it workspace-wide, or pass "
                    "one to scope it to that project. Set the work-item `filters` (priority, state_group, "
                    "ids, dates), `group_by`, `order_by` and `layout` to define what it shows. For overdue "
                    'high-priority items pass filters {"priority": ["high","urgent"], '
                    '"overdue": true}. Requires approval.'
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "Omit for a workspace-wide view"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "access": {"type": "string", "enum": ["private", "public"]},
                        "filters": {
                            "type": "object",
                            "description": (
                                "Work-item filters. Keys: priority, state_group (lists of strings); "
                                "state_ids, assignee_ids, label_ids, module_ids, cycle_ids, created_by_ids, "
                                "subscriber_ids (lists of UUIDs); start_date / target_date (either a string "
                                '"overdue", "today", "upcoming", "no_due_date", or {"before"/"after"/"range": ...}); '
                                "or the boolean overdue."
                            ),
                            "properties": {
                                "priority": {"type": "array", "items": {"type": "string"}},
                                "state_group": {"type": "array", "items": {"type": "string"}},
                                "state_ids": {"type": "array", "items": {"type": "string"}},
                                "assignee_ids": {"type": "array", "items": {"type": "string"}},
                                "label_ids": {"type": "array", "items": {"type": "string"}},
                                "module_ids": {"type": "array", "items": {"type": "string"}},
                                "cycle_ids": {"type": "array", "items": {"type": "string"}},
                                "created_by_ids": {"type": "array", "items": {"type": "string"}},
                                "subscriber_ids": {"type": "array", "items": {"type": "string"}},
                                "start_date": {
                                    "oneOf": [
                                        {"type": "string", "enum": ["today", "past", "upcoming", "no_start_date"]},
                                        {
                                            "type": "object",
                                            "properties": {
                                                "before": {"type": "string", "description": "YYYY-MM-DD upper bound"},
                                                "after": {"type": "string", "description": "YYYY-MM-DD lower bound"},
                                                "on": {"type": "string", "description": "YYYY-MM-DD exact day"},
                                                "range": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                    "minItems": 2,
                                                    "maxItems": 2,
                                                },
                                            },
                                        },
                                    ],
                                },
                                "target_date": {
                                    "oneOf": [
                                        {
                                            "type": "string",
                                            "enum": [
                                                "overdue",
                                                "today",
                                                "upcoming",
                                                "due_this_week",
                                                "due_this_month",
                                                "no_due_date",
                                            ],
                                        },
                                        {
                                            "type": "object",
                                            "properties": {
                                                "before": {"type": "string", "description": "YYYY-MM-DD upper bound"},
                                                "after": {"type": "string", "description": "YYYY-MM-DD lower bound"},
                                                "on": {"type": "string", "description": "YYYY-MM-DD exact day"},
                                                "range": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                    "minItems": 2,
                                                    "maxItems": 2,
                                                },
                                            },
                                        },
                                    ],
                                },
                                "overdue": {"type": "boolean"},
                            },
                        },
                        "group_by": {
                            "type": "string",
                            "enum": [
                                "state",
                                "priority",
                                "labels",
                                "created_by",
                                "state_detail.group",
                                "project",
                                "assignees",
                                "cycle",
                                "module",
                                "target_date",
                                "team_project",
                                "none",
                            ],
                        },
                        "order_by": {"type": "string", "description": "e.g. -created_at, target_date, priority"},
                        "layout": {
                            "type": "string",
                            "enum": ["list", "kanban", "calendar", "spreadsheet", "gantt_chart"],
                        },
                        "display_properties": {"type": "object"},
                    },
                    "required": ["name"],
                },
            },
            },
        execute=_execute_create_view,
        describe=_describe_create_view,
    ),
    Tool(
        name='update_view',
        tier="mutating",
        area='views',
        schema={
            "type": "function",
            "function": {
                "name": "update_view",
                "description": (
                    "Propose changing a saved view: name, description, access, filters, grouping or "
                    "display options. Only the view's owner can change it. Fields left out are "
                    "unchanged. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {
                            "type": "string",
                            "description": "The project of a project-scoped view; omit for a workspace view",
                        },
                        "view_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "access": {"type": "string", "enum": ["private", "public"]},
                        "filters": {"type": "object", "description": "Same shape as create_view's filters"},
                        "group_by": {"type": "string"},
                        "order_by": {"type": "string"},
                        "layout": {
                            "type": "string",
                            "enum": ["list", "kanban", "calendar", "spreadsheet", "gantt_chart"],
                        },
                        "display_properties": {"type": "object"},
                    },
                    "required": ["view_id"],
                },
            },
            },
        execute=_execute_update_view,
        describe=_describe_update_view,
    ),
    Tool(
        name='delete_view',
        tier="destructive",
        area='views',
        schema={
            "type": "function",
            "function": {
                "name": "delete_view",
                "description": (
                    "Delete a saved view permanently. Cannot be undone. Requires a separate destructive "
                    "approval that names the view."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "Omit for a workspace view"},
                        "view_id": {"type": "string"},
                    },
                    "required": ["view_id"],
                },
            },
            },
        execute=_execute_delete_view,
        describe=_describe_delete_view,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

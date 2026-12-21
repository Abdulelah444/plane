# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project settings Copilot tools.

Labels, workflow states and estimate points are project configuration. Labels and
states are project-admin only (matching the project settings UI); estimate points
are admin-or-member, matching the estimate endpoints. Deletes live on the red
card, and deleting a non-empty state moves its work items to a target state first,
exactly as the UI forces a user to do before it will remove a state.
"""

from crum import set_current_user

from plane.db.models import EstimatePoint, Issue, Label, State, StateGroup
from plane.utils.copilot._helpers import (
    _can_write_project,
    _is_project_admin,
    _resolve_estimate,
    _resolve_estimate_point,
    _resolve_label,
    _resolve_state,
)
from plane.utils.copilot.base import Tool, registry
from plane.utils.estimate import NON_NUMERIC_ESTIMATE_ERROR, is_numeric_estimate

# The state groups a project can actually manage. Triage is the workspace's
# intake state and is read-only, exactly as the StateSerializer enforces.
_EDITABLE_STATE_GROUPS = ("backlog", "unstarted", "started", "completed", "cancelled")


def _parse_order(value):
    """``order`` → a float ``sequence``, or ``(None, error)``."""
    if value is None:
        return None, None
    try:
        return float(value), None
    except (TypeError, ValueError):
        return None, "order must be a number"


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


def _execute_create_label(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Only project admins can manage labels"}
    name = (args.get("name") or "").strip()
    if not name:
        return {"error": "A label name is required"}
    color = args.get("color") or ""
    if Label.objects.filter(project_id=project_id, name__iexact=name).exists():
        return {"error": "A label with this name already exists in the project"}
    parent = None
    if args.get("parent"):
        parent = _resolve_label(user, slug, project_id, args["parent"])
        if parent is None:
            return {"error": "Parent label not found"}
    set_current_user(user)
    try:
        label = Label.objects.create(
            name=name,
            color=color,
            parent=parent,
            project_id=project_id,
            workspace=project.workspace,
        )
    finally:
        set_current_user(None)
    return {
        "id": str(label.id),
        "name": label.name,
        "color": label.color,
        "parent_id": str(parent.id) if parent else None,
    }


def _execute_update_label(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Only project admins can manage labels"}
    label = _resolve_label(user, slug, project_id, args.get("label_id") or "")
    if label is None:
        return {"error": "Label not found or access denied"}

    changes = {}
    name = args.get("name")
    if name:
        name = name.strip()
        if Label.objects.filter(project_id=project_id, name__iexact=name).exclude(pk=label.pk).exists():
            return {"error": "A label with this name already exists in the project"}
        changes["name"] = name
    if "color" in args and args["color"] is not None:
        changes["color"] = args["color"] or ""
    if "parent" in args:
        parent_ref = args["parent"]
        if parent_ref in (None, ""):
            changes["parent"] = None
        else:
            parent = _resolve_label(user, slug, project_id, str(parent_ref))
            if parent is None:
                return {"error": "Parent label not found"}
            if parent.id == label.id:
                return {"error": "A label cannot be its own parent"}
            changes["parent"] = parent

    if not changes:
        return {"error": "Nothing to update"}

    set_current_user(user)
    try:
        for field, value in changes.items():
            setattr(label, field, value)
        label.save()
    finally:
        set_current_user(None)
    return {"id": str(label.id), "name": label.name, "updated": True}


def _execute_delete_label(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Only project admins can manage labels"}
    label = _resolve_label(user, slug, project_id, args.get("label_id") or "")
    if label is None:
        return {"error": "Label not found or access denied"}
    label_id, name = str(label.id), label.name
    set_current_user(user)
    try:
        label.delete()
    finally:
        set_current_user(None)
    return {"id": label_id, "name": name, "deleted": True}


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------


def _execute_create_state(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Only project admins can manage states"}
    name = (args.get("name") or "").strip()
    if not name:
        return {"error": "A state name is required"}
    group = args.get("group") or StateGroup.BACKLOG.value
    if group not in StateGroup.values:
        return {"error": "Invalid state group"}
    if group == StateGroup.TRIAGE.value:
        return {"error": "Cannot create a triage state"}
    color = args.get("color") or ""
    order, order_error = _parse_order(args.get("order"))
    if order_error:
        return {"error": order_error}
    if State.objects.filter(project_id=project_id, name__iexact=name).exists():
        return {"error": "A state with this name already exists in the project"}

    set_current_user(user)
    try:
        state = State.objects.create(
            name=name,
            color=color,
            group=group,
            project_id=project_id,
            workspace=project.workspace,
        )
        if order is not None:
            state.sequence = order
            state.save(update_fields=["sequence", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(state.id), "name": state.name, "group": state.group, "color": state.color}


def _execute_update_state(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Only project admins can manage states"}
    state = _resolve_state(user, slug, project_id, args.get("state_id") or "")
    if state is None:
        return {"error": "State not found or access denied"}

    changes = {}
    name = args.get("name")
    if name:
        name = name.strip()
        if State.objects.filter(project_id=project_id, name__iexact=name).exclude(pk=state.pk).exists():
            return {"error": "A state with this name already exists in the project"}
        changes["name"] = name
    if "color" in args and args["color"] is not None:
        changes["color"] = args["color"] or ""
    if args.get("group"):
        group = args["group"]
        if group not in StateGroup.values:
            return {"error": "Invalid state group"}
        if group == StateGroup.TRIAGE.value:
            return {"error": "Cannot set a state's group to triage"}
        changes["group"] = group
    if args.get("order") is not None:
        order, order_error = _parse_order(args["order"])
        if order_error:
            return {"error": order_error}
        changes["sequence"] = order

    if not changes:
        return {"error": "Nothing to update"}

    set_current_user(user)
    try:
        for field, value in changes.items():
            setattr(state, field, value)
        state.save()
    finally:
        set_current_user(None)
    return {"id": str(state.id), "name": state.name, "group": state.group, "color": state.color}


def _execute_delete_state(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Only project admins can manage states"}
    state = _resolve_state(user, slug, project_id, args.get("state_id") or "")
    if state is None:
        return {"error": "State not found or access denied"}
    if state.default:
        return {"error": "The default state cannot be deleted"}

    issue_count = Issue.objects.filter(state_id=state.id, project_id=project_id).count()
    move_to = None
    if issue_count:
        target_ref = args.get("move_to_state_id")
        if not target_ref:
            return {"error": "The state is not empty; move its work items to another state first"}
        move_to = _resolve_state(user, slug, project_id, str(target_ref))
        if move_to is None or move_to.id == state.id:
            return {"error": "Target state not found or invalid"}

    state_id, name = str(state.id), state.name
    set_current_user(user)
    try:
        if move_to is not None:
            Issue.objects.filter(state_id=state.id, project_id=project_id).update(state=move_to)
        state.delete()
    finally:
        set_current_user(None)
    return {"id": state_id, "name": name, "deleted": True, "moved_work_items": issue_count if move_to else 0}


# ---------------------------------------------------------------------------
# Estimate points
# ---------------------------------------------------------------------------


def _execute_create_estimate_point(user, slug, args, project, project_id):
    if not _can_write_project(user, slug, project_id):
        return {"error": "Only project admins or members can manage estimates"}
    estimate = _resolve_estimate(user, slug, project_id, args.get("estimate_id") or "")
    if estimate is None:
        return {"error": "Estimate not found or access denied"}
    key = args.get("key")
    value = args.get("value")
    if key is None or value in (None, ""):
        return {"error": "Key and value are required"}
    try:
        key = int(key)
    except (TypeError, ValueError):
        return {"error": "Key must be an integer"}
    if estimate.type == "points" and not is_numeric_estimate(value):
        return {"error": NON_NUMERIC_ESTIMATE_ERROR}

    set_current_user(user)
    try:
        point = EstimatePoint.objects.create(
            estimate=estimate,
            project_id=project_id,
            workspace=project.workspace,
            key=key,
            value=value,
            description=args.get("description") or "",
        )
    finally:
        set_current_user(None)
    return {
        "id": str(point.id),
        "estimate_id": str(estimate.id),
        "key": point.key,
        "value": point.value,
    }


def _execute_update_estimate_point(user, slug, args, project, project_id):
    if not _can_write_project(user, slug, project_id):
        return {"error": "Only project admins or members can manage estimates"}
    estimate = _resolve_estimate(user, slug, project_id, args.get("estimate_id") or "")
    if estimate is None:
        return {"error": "Estimate not found or access denied"}
    point = _resolve_estimate_point(user, slug, project_id, args.get("estimate_point_id") or "")
    if point is None or str(point.estimate_id) != str(estimate.id):
        return {"error": "Estimate point not found or access denied"}

    changes = {}
    if "key" in args and args["key"] is not None:
        try:
            changes["key"] = int(args["key"])
        except (TypeError, ValueError):
            return {"error": "Key must be an integer"}
    if "value" in args and args["value"] is not None:
        changes["value"] = args["value"]
    if "description" in args and args["description"] is not None:
        changes["description"] = args["description"]

    if not changes:
        return {"error": "Nothing to update"}

    if estimate.type == "points" and not is_numeric_estimate(changes.get("value", point.value)):
        return {"error": NON_NUMERIC_ESTIMATE_ERROR}

    set_current_user(user)
    try:
        for field, value in changes.items():
            setattr(point, field, value)
        point.save()
    finally:
        set_current_user(None)
    return {"id": str(point.id), "key": point.key, "value": point.value}


# ---------------------------------------------------------------------------
# Approval-card descriptions and the tool declarations.
# ---------------------------------------------------------------------------


def _describe_create_label(user, slug, args):
    return f"Create label “{args.get('name', '')}”"


def _describe_update_label(user, slug, args):
    return f"Update label {args.get('label_id', '')}"


def _describe_delete_label(user, slug, args):
    return f"Delete label {args.get('label_id', '')}"


def _describe_create_state(user, slug, args):
    return f"Create state “{args.get('name', '')}”"


def _describe_update_state(user, slug, args):
    return f"Update state {args.get('state_id', '')}"


def _describe_delete_state(user, slug, args):
    return f"Delete state {args.get('state_id', '')}"


def _describe_create_estimate_point(user, slug, args):
    return f"Add estimate point “{args.get('value', '')}”"


def _describe_update_estimate_point(user, slug, args):
    return f"Update estimate point {args.get('estimate_point_id', '')}"


def _state_group_schema():
    return {
        "type": "string",
        "enum": list(_EDITABLE_STATE_GROUPS),
    }


TOOLS = [
    Tool(
        name="create_label",
        tier="mutating",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "create_label",
                "description": (
                    "Propose creating a label in a project. A label can later be attached to work items by name. "
                    "Optionally nest it under a parent label. Requires approval (project admins only)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "color": {"type": "string", "description": "A hex colour like #ff0000"},
                        "parent": {"type": "string", "description": "Parent label id or name, to nest this label"},
                    },
                    "required": ["project_id", "name"],
                },
            },
        },
        execute=_execute_create_label,
        describe=_describe_create_label,
    ),
    Tool(
        name="update_label",
        tier="mutating",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "update_label",
                "description": (
                    "Propose renaming, recolouring or re-parenting a label. Fields left out are unchanged. "
                    "Requires approval (project admins only)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "label_id": {"type": "string", "description": "Label id or current name"},
                        "name": {"type": "string"},
                        "color": {"type": "string", "description": "A hex colour like #ff0000"},
                        "parent": {"type": "string", "description": "Parent label id or name; pass null to clear"},
                    },
                    "required": ["project_id", "label_id"],
                },
            },
        },
        execute=_execute_update_label,
        describe=_describe_update_label,
    ),
    Tool(
        name="delete_label",
        tier="destructive",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "delete_label",
                "description": (
                    "Delete a label permanently. Requires a separate destructive approval (project admins only)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "label_id": {"type": "string", "description": "Label id or name"},
                    },
                    "required": ["project_id", "label_id"],
                },
            },
        },
        execute=_execute_delete_label,
        describe=_describe_delete_label,
    ),
    Tool(
        name="create_state",
        tier="mutating",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "create_state",
                "description": (
                    "Propose creating a workflow state in a project. Requires approval (project admins only)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "group": _state_group_schema(),
                        "color": {"type": "string", "description": "A hex colour like #ff0000"},
                        "order": {"type": "number", "description": "Optional position within the group"},
                    },
                    "required": ["project_id", "name"],
                },
            },
        },
        execute=_execute_create_state,
        describe=_describe_create_state,
    ),
    Tool(
        name="update_state",
        tier="mutating",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "update_state",
                "description": (
                    "Propose renaming, recolouring, regrouping or reordering a workflow state. Fields left out are "
                    "unchanged. Requires approval (project admins only)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "state_id": {"type": "string", "description": "State id or current name"},
                        "name": {"type": "string"},
                        "group": _state_group_schema(),
                        "color": {"type": "string", "description": "A hex colour like #ff0000"},
                        "order": {"type": "number", "description": "Position within the group"},
                    },
                    "required": ["project_id", "state_id"],
                },
            },
        },
        execute=_execute_update_state,
        describe=_describe_update_state,
    ),
    Tool(
        name="delete_state",
        tier="destructive",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "delete_state",
                "description": (
                    "Delete a workflow state. If it still holds work items, pass the state to move them to. The "
                    "default state cannot be deleted. Requires a separate destructive approval (project admins only)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "state_id": {"type": "string", "description": "State id or name"},
                        "move_to_state_id": {
                            "type": "string",
                            "description": "Move this state's work items here before deleting, when it is not empty",
                        },
                    },
                    "required": ["project_id", "state_id"],
                },
            },
        },
        execute=_execute_delete_state,
        describe=_describe_delete_state,
    ),
    Tool(
        name="create_estimate_point",
        tier="mutating",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "create_estimate_point",
                "description": (
                    "Propose adding a point value to a points-style estimate scale. Requires approval "
                    "(project admins or members)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "estimate_id": {"type": "string", "description": "The estimate scale id or name"},
                        "key": {"type": "integer", "description": "A non-negative integer position"},
                        "value": {"type": "string", "description": "The point's value, e.g. 1, 2, 3"},
                        "description": {"type": "string"},
                    },
                    "required": ["project_id", "estimate_id", "key", "value"],
                },
            },
        },
        execute=_execute_create_estimate_point,
        describe=_describe_create_estimate_point,
    ),
    Tool(
        name="update_estimate_point",
        tier="mutating",
        area="settings",
        schema={
            "type": "function",
            "function": {
                "name": "update_estimate_point",
                "description": (
                    "Propose changing an estimate point's key, value or description. Fields left out are unchanged. "
                    "Requires approval (project admins or members)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "estimate_id": {"type": "string", "description": "The estimate scale id or name"},
                        "estimate_point_id": {"type": "string", "description": "The estimate point id"},
                        "key": {"type": "integer"},
                        "value": {"type": "string"},
                        "description": {"type": "string"},
                    },
                    "required": ["project_id", "estimate_id", "estimate_point_id"],
                },
            },
        },
        execute=_execute_update_estimate_point,
        describe=_describe_update_estimate_point,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

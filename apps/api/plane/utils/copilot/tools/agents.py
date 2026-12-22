# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: managing a rule from chat.

People describe a rule in words — "Every Monday at 9am, list blocked
high-priority items on the Team page" or "When a bug is created without
priority, suggest one" — and the Copilot turns it into a rule. These tools give
the model a place to put that: the trigger, the scope, the instruction, the
write tools the agent may propose and how it delivers, each as one approval
card.

Everything a rule must satisfy has an owner elsewhere, and these tools reuse it
rather than restating it:

* ``plane.utils.copilot_agent_rules`` decides who may create which kind of rule
  (admins create workspace rules, members create personal ones), which tools an
  agent may ever propose (write tier only — never destructive), and whether a
  rule can run.
* The ``CopilotAgentRuleSerializer`` validates the payload. These tools build the
  same payload and hand it over, so chat can never store a rule the Agents
  screen would refuse.

A rule is not a work item: approving the card creates or changes the rule and
nothing else, so it does not go through the undo system. The card carries the
dry run (``copilot_agent_dry_run``) — "this would have fired 4 times last week"
— which the proposal picks up through ``copilot_diff.preview_diff``.
"""

from __future__ import annotations

from crum import set_current_user

from plane.db.models import CopilotAgentRule
from plane.utils.copilot._helpers import _is_workspace_member, _resolve_workspace
from plane.utils.copilot.base import Tool, registry

# ``plane.utils.copilot_agent_rules`` imports the tier sets from the package that
# is still importing this module, so its helpers are imported where they are used
# (below) rather than at module load — the same cycle the runner avoids.

KINDS = (CopilotAgentRule.KIND_WORKSPACE, CopilotAgentRule.KIND_PERSONAL)
TRIGGER_TYPES = (CopilotAgentRule.TRIGGER_EVENT, CopilotAgentRule.TRIGGER_SCHEDULE)
DELIVERIES = (
    CopilotAgentRule.DELIVERY_INBOX,
    CopilotAgentRule.DELIVERY_NOTIFICATION,
    CopilotAgentRule.DELIVERY_EMAIL,
)
# How long a rule's name may be (the model column is 255; a card shows a title).
MAX_NAME_LENGTH = 120


def _rule_kind(user, workspace, requested) -> str:
    """The kind a rule this user creates must have.

    A workspace rule is an admin's alone, so a member's rule is personal even
    when the model asked for a workspace one — the model is choosing a shape,
    not granting a permission. An admin who asks for a workspace rule gets it.
    """
    from plane.utils.copilot_agent_rules import is_workspace_admin

    kind = requested if requested in KINDS else CopilotAgentRule.KIND_PERSONAL
    if kind == CopilotAgentRule.KIND_WORKSPACE and not is_workspace_admin(user, workspace):
        return CopilotAgentRule.KIND_PERSONAL
    return kind


def _build_payload(user, workspace, args: dict, *, partial: bool) -> tuple[dict, str | None]:
    """The serializer payload for a rule, or ``(payload, error)``.

    ``partial`` is true for an edit, where an omitted field is left alone. Each
    present field is normalised here so the serializer sees the same shapes the
    Agents screen sends.
    """
    from plane.utils.copilot_agent_rules import validate_trigger

    payload: dict = {}

    if not partial or args.get("name") is not None:
        name = (args.get("name") or "").strip()
        if not name:
            return {}, "A rule needs a name — a short phrase is enough."
        payload["name"] = name[:MAX_NAME_LENGTH]

    if not partial or args.get("instruction") is not None:
        instruction = (args.get("instruction") or "").strip()
        if not instruction:
            return {}, "Say what the agent should do on each run."
        payload["instruction"] = instruction[:8000]

    if not partial or args.get("trigger_type") is not None:
        trigger_type = args.get("trigger_type")
        if trigger_type not in TRIGGER_TYPES:
            return {}, "trigger_type must be 'event' or 'schedule'"
        payload["trigger_type"] = trigger_type

    if not partial or args.get("trigger_config") is not None:
        if args.get("trigger_config") is None:
            return {}, (
                "Give the trigger: for a schedule a five-field cron expression and a timezone; "
                "for an event one or more event types."
            )
        # Validate the trigger the way the serializer will, so a bad cron is a
        # plain sentence on this tool's error rather than a field error later.
        trigger_type = payload.get("trigger_type") or args.get("trigger_type")
        _, error = validate_trigger(trigger_type, args.get("trigger_config"))
        if error:
            return {}, error
        payload["trigger_config"] = args.get("trigger_config")

    if "allowed_tools" in args and (not partial or args.get("allowed_tools") is not None):
        tools = args.get("allowed_tools") or []
        if not isinstance(tools, list):
            return {}, "allowed_tools must be a list of write-tool names."
        # A read tool runs on its own and a destructive tool is never allowed, so
        # neither belongs in this list. Refuse clearly rather than silently drop.
        from plane.utils.copilot_agent_rules import ALLOWED_AGENT_TOOLS

        bad = [tool for tool in tools if tool not in ALLOWED_AGENT_TOOLS]
        if bad:
            return {}, (
                f"An agent may only use write tools; {', '.join(str(tool) for tool in bad)} "
                "is not one it can propose. Leave it out."
            )
        payload["allowed_tools"] = tools

    if args.get("delivery") is not None:
        if args.get("delivery") not in DELIVERIES:
            return {}, f"delivery must be one of: {', '.join(DELIVERIES)}"
        payload["delivery"] = args.get("delivery")

    if "project_id" in args and (not partial or args.get("project_id") is not None):
        payload["project_id"] = args.get("project_id") or None

    if "enabled" in args and args.get("enabled") is not None:
        payload["enabled"] = bool(args.get("enabled"))

    return payload, None


def _resolve_project(workspace, project_id):
    """The project ``project_id`` names in ``workspace``, or ``None``."""
    if not project_id:
        return None
    from plane.db.models import Project

    try:
        return Project.objects.filter(pk=project_id, workspace=workspace).first()
    except Exception:  # noqa: BLE001 - a malformed id is "no project"
        return None


def _save(workspace, user, payload: dict, *, kind: str):
    """Validate ``payload`` through the rule serializer and save it."""
    from plane.app.serializers import CopilotAgentRuleSerializer

    serializer = CopilotAgentRuleSerializer(data=payload, context={"request": None, "workspace": workspace})
    if not serializer.is_valid():
        # The serializer's own sentences are what the Agents screen shows; the
        # first one is the clearest for the model to act on.
        first = next(iter(serializer.errors.items()), ("", ["Could not save the rule"]))
        field, messages = first
        message = messages[0] if isinstance(messages, list) and messages else str(messages)
        return None, f"{field}: {message}".lstrip(": ")
    return serializer.save(workspace=workspace, owner=user, kind=kind), None


def _refresh_schedule(rule):
    """Recompute a rule's stored due time after it is saved from chat.

    Mirrors the rules endpoint: the every-minute beat task reads
    ``next_run_at``, so a schedule rule created or edited in chat must have one
    right away or it would not fire until something else refreshed it. A rule
    that is no longer a schedule drops the stale time. Best-effort — a bad cron
    leaves it empty rather than failing a save that already succeeded.
    """
    from plane.utils.copilot_agent_runner import advance_schedule

    if rule.trigger_type != CopilotAgentRule.TRIGGER_SCHEDULE:
        if rule.next_run_at is not None:
            CopilotAgentRule.objects.filter(pk=rule.pk).update(next_run_at=None)
            rule.next_run_at = None
        return
    try:
        advance_schedule(rule)
    except Exception:  # noqa: BLE001 - the save stands; the rule simply does not fire yet
        pass


# ---------------------------------------------------------------------------
# create_agent_rule
# ---------------------------------------------------------------------------


def _validate_create(user, slug, args):
    """Cheap pre-card checks: the person, their kind, and the project scope."""
    from plane.utils.copilot_agent_rules import can_manage_kind

    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return "Workspace not found or access denied"
    kind = _rule_kind(user, workspace, args.get("kind"))
    if not can_manage_kind(user, workspace, kind):
        if kind == CopilotAgentRule.KIND_PERSONAL:
            return "You cannot create a personal agent here — a workspace admin has switched them off for members."
        return "Only workspace admins can create workspace rules."
    return None


def _execute_create(user, slug, args, project, project_id):
    from plane.utils.copilot_agent_rules import can_manage_kind, project_is_allowed

    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return {"error": "Workspace not found or access denied"}
    kind = _rule_kind(user, workspace, args.get("kind"))
    if not can_manage_kind(user, workspace, kind):
        return {"error": "You cannot create this kind of rule in this workspace."}

    target = _resolve_project(workspace, args.get("project_id"))
    if not project_is_allowed(user, workspace, target):
        return {"error": "You cannot turn on an agent for a project you cannot access."}

    payload, error = _build_payload(user, workspace, args, partial=False)
    if error:
        return {"error": error}
    payload["project_id"] = str(target.id) if target is not None else None

    set_current_user(user)
    try:
        rule, error = _save(workspace, user, payload, kind=kind)
    finally:
        set_current_user(None)
    if error:
        return {"error": error}

    # A brand-new rule is not paused: the no-provider pause is transient state
    # checked on every trigger, exactly as the create endpoint treats it.
    rule.paused_code = ""
    rule.paused_reason = ""
    rule.save(update_fields=["paused_code", "paused_reason", "updated_at"])
    _refresh_schedule(rule)

    return {
        "id": str(rule.id),
        "name": rule.name,
        "kind": rule.kind,
        "trigger_type": rule.trigger_type,
        "trigger_config": rule.trigger_config,
        "allowed_tools": rule.allowed_tools,
        "delivery": rule.delivery,
        "enabled": rule.enabled,
    }


def _describe_create(user, slug, args):
    when = _when_text(args.get("trigger_type"), args.get("trigger_config"))
    name = (args.get("name") or "a new agent").strip()
    kind = "workspace" if args.get("kind") == CopilotAgentRule.KIND_WORKSPACE else "personal"
    return f"Create {kind} agent “{name}” — {when}"


def _when_text(trigger_type, trigger_config) -> str:
    """When a rule runs, in words (a cron expression is not words)."""
    from plane.utils.copilot_trigger_text import describe_cron, describe_event

    config = trigger_config if isinstance(trigger_config, dict) else {}
    if trigger_type == CopilotAgentRule.TRIGGER_SCHEDULE:
        return describe_cron(config.get("cron"), config.get("timezone") or "UTC")
    events = config.get("events") or []
    if not events:
        return "on an event"
    return "when " + ", ".join(describe_event(event) for event in events)


# ---------------------------------------------------------------------------
# update_agent_rule
# ---------------------------------------------------------------------------


def _editable_rule(user, slug, rule_id):
    """``(workspace, rule, error)`` for a rule this user may change."""
    from plane.utils.copilot_agent_rules import can_edit_rule, visible_rules

    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return None, None, "Workspace not found or access denied"
    rule = visible_rules(user, workspace).filter(pk=rule_id or "").first()
    if rule is None:
        return workspace, None, "Rule not found or access denied"
    if not can_edit_rule(user, workspace, rule):
        return workspace, None, "Only an admin can edit a workspace rule."
    return workspace, rule, None


def _validate_update(user, slug, args):
    if not args.get("rule_id"):
        return "Name the rule to change."
    workspace, rule, error = _editable_rule(user, slug, args.get("rule_id"))
    if error:
        return error
    has_change = (
        any(
            args.get(key) is not None
            for key in ("name", "instruction", "trigger_type", "trigger_config", "allowed_tools", "delivery", "enabled")
        )
        or "project_id" in args
    )
    if not has_change:
        return "Say what to change on the rule."
    return None


def _execute_update(user, slug, args, project, project_id):
    workspace, rule, error = _editable_rule(user, slug, args.get("rule_id"))
    if error:
        return {"error": error}

    payload, error = _build_payload(user, workspace, args, partial=True)
    if error:
        return {"error": error}

    if "project_id" in payload:
        from plane.utils.copilot_agent_rules import project_is_allowed

        target = _resolve_project(workspace, payload["project_id"])
        if not project_is_allowed(user, workspace, target):
            return {"error": "You cannot turn on an agent for a project you cannot access."}
        payload["project_id"] = str(target.id) if target is not None else None

    from plane.app.serializers import CopilotAgentRuleSerializer

    set_current_user(user)
    try:
        serializer = CopilotAgentRuleSerializer(
            rule, data=payload, partial=True, context={"request": None, "workspace": workspace}
        )
        if not serializer.is_valid():
            first = next(iter(serializer.errors.items()), ("", ["Could not save the rule"]))
            field, messages = first
            message = messages[0] if isinstance(messages, list) and messages else str(messages)
            return {"error": f"{field}: {message}".lstrip(": ")}
        rule = serializer.save()
        # An edit re-checks the pause, exactly like the detail endpoint: it can
        # clear a stale pause or set a fresh one (no provider, switched off).
        from plane.utils.copilot_agent_rules import apply_pause, check_rule_can_run

        apply_pause(rule, check_rule_can_run(rule))
        _refresh_schedule(rule)
    finally:
        set_current_user(None)

    return {
        "id": str(rule.id),
        "name": rule.name,
        "trigger_type": rule.trigger_type,
        "trigger_config": rule.trigger_config,
        "allowed_tools": rule.allowed_tools,
        "enabled": rule.enabled,
        "paused_reason": rule.paused_reason,
    }


def _describe_update(user, slug, args):
    name = (args.get("name") or "").strip()
    label = f"“{name}”" if name else f"rule {args.get('rule_id', '')}"
    changes = []
    if args.get("trigger_config") is not None or args.get("trigger_type") is not None:
        changes.append("its schedule" if args.get("trigger_type") != "event" else "its trigger")
    if args.get("instruction") is not None:
        changes.append("its instructions")
    if args.get("allowed_tools") is not None:
        changes.append("what it may propose")
    if args.get("enabled") is not None:
        changes.append("whether it runs")
    if args.get("delivery") is not None:
        changes.append("where it delivers")
    if args.get("project_id") is not None:
        changes.append("its project")
    if not changes and name:
        return f"Rename an agent to {label}"
    return f"Change {label} — {', '.join(changes)}" if changes else f"Change agent {label}"


def _describe_pause(user, slug, args):
    return "Pause an agent" if args.get("enabled") is False else "Resume an agent"


def _describe_delete(user, slug, args):
    name = (args.get("name") or "").strip()
    return f"Delete agent “{name}”" if name else "Delete an agent"


# Tool schemas. The trigger is spelled out as two fields rather than one opaque
# object so the model fills in something the preview and the serializer both
# understand on the first try.
TRIGGER_SCHEMA = {
    "type": "object",
    "description": (
        "For a schedule: {'cron': five-field cron, 'timezone': IANA name, 'filters': {'project_id'?}}. "
        "For an event: {'events': [event types], 'filters': {'state'?: string, 'priority'?: string}}."
    ),
    "properties": {
        "cron": {"type": "string", "description": "Five-field cron, e.g. '0 9 * * 1' for Mondays at 9am"},
        "timezone": {
            "type": "string",
            "description": (
                "IANA timezone, e.g. Europe/Berlin. Use the user's own timezone from <user_timezone> so "
                "the cron's hour is their wall-clock hour; only fall back to UTC when no timezone is given."
            ),
        },
        "events": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Any of: work_item.created, work_item.updated, work_item.state_changed, work_item.assigned, "
                "work_item.comment_added, intake_item.created, cycle.started, cycle.ended"
            ),
        },
        "filters": {"type": "object", "description": "Narrow where it fires: state, priority"},
    },
}


def create_agent_rule_tool():
    return Tool(
        name="create_agent_rule",
        tier="mutating",
        area="agents",
        schema={
            "type": "function",
            "function": {
                "name": "create_agent_rule",
                "description": (
                    "Turn a rule the user described in words into a proactive agent. Fill in the trigger, the "
                    "instruction, the write tools the agent may propose, and where it delivers. Admins may create "
                    "workspace rules; members create personal rules. The approval card shows the rule in plain "
                    "words and a dry run of how often it would have fired last week."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "A short title, e.g. 'Monday blockers'"},
                        "kind": {
                            "type": "string",
                            "enum": list(KINDS),
                            "description": "workspace (admins) or personal (any member). Defaults to personal.",
                        },
                        "instruction": {
                            "type": "string",
                            "description": "What the agent should do each time it runs, in plain words.",
                        },
                        "trigger_type": {"type": "string", "enum": list(TRIGGER_TYPES)},
                        "trigger_config": TRIGGER_SCHEMA,
                        "allowed_tools": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Write tools the agent may propose. Leave empty to only report.",
                        },
                        "delivery": {"type": "string", "enum": list(DELIVERIES)},
                        "project_id": {"type": "string", "description": "Limit to one project, or omit for all"},
                    },
                    "required": ["name", "instruction", "trigger_type", "trigger_config"],
                },
            },
        },
        execute=_execute_create,
        describe=_describe_create,
        validate=_validate_create,
        workspace=True,
    )


def update_agent_rule_tool():
    return Tool(
        name="update_agent_rule",
        tier="mutating",
        area="agents",
        schema={
            "type": "function",
            "function": {
                "name": "update_agent_rule",
                "description": (
                    "Change an existing proactive agent: its schedule or trigger, instruction, allowed tools, "
                    "delivery, project, or whether it is switched on. Fields left out are unchanged."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "rule_id": {"type": "string"},
                        "name": {"type": "string"},
                        "instruction": {"type": "string"},
                        "trigger_type": {"type": "string", "enum": list(TRIGGER_TYPES)},
                        "trigger_config": TRIGGER_SCHEMA,
                        "allowed_tools": {"type": "array", "items": {"type": "string"}},
                        "delivery": {"type": "string", "enum": list(DELIVERIES)},
                        "project_id": {"type": "string", "description": "A project id, or null for all projects"},
                        "enabled": {"type": "boolean", "description": "false pauses it, true resumes it"},
                    },
                    "required": ["rule_id"],
                },
            },
        },
        execute=_execute_update,
        describe=_describe_update,
        validate=_validate_update,
        workspace=True,
    )


def pause_agent_rule_tool():
    return Tool(
        name="pause_agent_rule",
        tier="mutating",
        area="agents",
        schema={
            "type": "function",
            "function": {
                "name": "pause_agent_rule",
                "description": "Pause a proactive agent so it stops starting runs, or resume it.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "rule_id": {"type": "string"},
                        "enabled": {
                            "type": "boolean",
                            "description": "false to pause, true to resume. Defaults to pausing.",
                        },
                    },
                    "required": ["rule_id"],
                },
            },
        },
        execute=_execute_pause,
        describe=_describe_pause,
        validate=_validate_pause,
        workspace=True,
    )


def delete_agent_rule_tool():
    return Tool(
        name="delete_agent_rule",
        tier="destructive",
        area="agents",
        schema={
            "type": "function",
            "function": {
                "name": "delete_agent_rule",
                "description": (
                    "Delete a proactive agent rule permanently. Its past runs and suggestions are removed with it. "
                    "Prefer pausing an agent when the user may want it again."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "rule_id": {"type": "string"},
                        "name": {"type": "string", "description": "Its name, so the card can say what will go"},
                    },
                    "required": ["rule_id"],
                },
            },
        },
        execute=_execute_delete,
        describe=_describe_delete,
        validate=_validate_delete,
        workspace=True,
    )


def _validate_pause(user, slug, args):
    if not args.get("rule_id"):
        return "Name the agent to pause."
    _, rule, error = _editable_rule(user, slug, args.get("rule_id"))
    return error


def _execute_pause(user, slug, args, project, project_id):
    workspace, rule, error = _editable_rule(user, slug, args.get("rule_id"))
    if error:
        return {"error": error}
    from plane.utils.copilot_agent_rules import pause_rule, resume_rule

    enabled = args.get("enabled")
    set_current_user(user)
    try:
        if enabled is True:
            resume_rule(rule, user)
        else:
            pause_rule(rule, "Paused from chat.")
    finally:
        set_current_user(None)
    rule.refresh_from_db(fields=["enabled", "paused_reason", "paused_code"])
    return {"id": str(rule.id), "name": rule.name, "enabled": rule.enabled, "paused_reason": rule.paused_reason}


def _validate_delete(user, slug, args):
    if not args.get("rule_id"):
        return "Name the agent to delete."
    _, rule, error = _editable_rule(user, slug, args.get("rule_id"))
    return error


def _execute_delete(user, slug, args, project, project_id):
    workspace, rule, error = _editable_rule(user, slug, args.get("rule_id"))
    if error:
        return {"error": error}
    rule_id, name = str(rule.id), rule.name
    set_current_user(user)
    try:
        rule.delete()
    finally:
        set_current_user(None)
    return {"id": rule_id, "name": name, "deleted": True}


TOOLS = [
    create_agent_rule_tool(),
    update_agent_rule_tool(),
    pause_agent_rule_tool(),
    delete_agent_rule_tool(),
]

for _tool in TOOLS:
    registry.register(_tool)

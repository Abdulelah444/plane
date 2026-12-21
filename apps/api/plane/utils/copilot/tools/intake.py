# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""intake Copilot tools.

An intake item is a submission to a project's inbox that has not yet been
triaged. These tools let the Copilot triage the inbox: accept a submission
(optionally filing it under a priority/labels/assignee/module/cycle as it leaves
triage), decline it with a reason, snooze it to a later date, or mark it as a
duplicate of an existing work item.
"""

from django.utils.html import escape

from plane.db.models import IssueComment, State, StateGroup
from plane.db.models.intake import IntakeIssueStatus
from plane.utils.copilot._helpers import (
    _issue_identifier,
    _resolve_cycle,
    _resolve_intake_item,
    _resolve_issue,
    _resolve_label_objects,
    _resolve_member_ids,
    _resolve_module,
    _set_issue_assignees,
    _set_issue_labels,
)
from plane.utils.copilot.base import Tool, acting_as, registry


def _default_state(project):
    return State.objects.filter(workspace_id=project.workspace_id, project_id=project.id, default=True).first()


def _move_out_of_triage(issue):
    """Move an accepted issue from its triage state to the project default state.

    Mirrors ``IntakeIssueSerializer.update``: accepting is the moment the item
    leaves triage, and it lands in the project's default state when one exists.
    Returns ``True`` when the state actually changed.
    """
    if issue.state is None or issue.state.group != StateGroup.TRIAGE.value:
        return False
    default_state = _default_state(issue.project)
    if default_state is None or default_state.id == issue.state_id:
        return False
    issue.state = default_state
    return True


def _apply_issue_edits(user, slug, project, project_id, issue, args):
    """Apply the optional accept-time edits (priority/labels/assignee/module/cycle).

    Returns ``(changes, problems)`` where ``changes`` lists the keys actually
    edited and ``problems`` holds the human-readable resolution failures.
    """
    changes = []
    problems = []

    if args.get("priority"):
        issue.priority = args["priority"]
        changes.append("priority")

    assignees = args.get("assignee_ids")
    if assignees is not None:
        valid_assignees, member_problems = _resolve_member_ids(project_id, assignees)
        problems.extend(member_problems)
        _set_issue_assignees(issue, valid_assignees)
        changes.append("assignees")

    labels = args.get("label_ids")
    if labels is not None:
        valid_labels, label_problems = _resolve_label_objects(project_id, labels)
        problems.extend(label_problems)
        _set_issue_labels(issue, valid_labels)
        changes.append("labels")

    module_ref = args.get("module_id")
    if module_ref:
        module = _resolve_module(user, slug, project_id, str(module_ref))
        if module is None:
            problems.append(f"module not found: {module_ref}")
        else:
            from plane.db.models import ModuleIssue

            ModuleIssue.objects.get_or_create(
                module_id=module.id,
                issue=issue,
                project_id=project_id,
                workspace_id=project.workspace_id,
            )
            changes.append("module")

    cycle_ref = args.get("cycle_id")
    if cycle_ref:
        cycle = _resolve_cycle(user, slug, project_id, str(cycle_ref))
        if cycle is None:
            problems.append(f"cycle not found: {cycle_ref}")
        else:
            from plane.db.models import CycleIssue

            CycleIssue.objects.get_or_create(
                cycle_id=cycle.id,
                issue=issue,
                project_id=project_id,
                workspace_id=project.workspace_id,
            )
            changes.append("cycle")

    return changes, problems


def _execute_accept_intake_item(user, slug, args, project, project_id):
    item = _resolve_intake_item(user, slug, project_id, args.get("intake_item_id") or "")
    if item is None:
        return {"error": "Intake item not found or access denied"}
    if item.status == IntakeIssueStatus.ACCEPTED:
        return {"error": "This intake item is already accepted"}

    issue = item.issue
    with acting_as(user):
        item.status = IntakeIssueStatus.ACCEPTED
        item.save()
        changes: list[str] = []
        problems: list[str] = []
        if issue is not None:
            if _move_out_of_triage(issue):
                changes.append("state")
            issue_changes, issue_problems = _apply_issue_edits(user, slug, project, project_id, issue, args)
            changes.extend(issue_changes)
            problems.extend(issue_problems)
            issue.save()

    result = {
        "id": str(item.id),
        "identifier": _issue_identifier(issue) if issue is not None else None,
        "message": "Accepted the intake item",
        "changes": changes,
    }
    if problems:
        result["unresolved"] = problems
    return result


def _execute_decline_intake_item(user, slug, args, project, project_id):
    item = _resolve_intake_item(user, slug, project_id, args.get("intake_item_id") or "")
    if item is None:
        return {"error": "Intake item not found or access denied"}
    if item.status == IntakeIssueStatus.REJECTED:
        return {"error": "This intake item is already declined"}

    comment = (args.get("comment") or "").strip()
    if not comment:
        return {"error": "A decline reason is required"}

    from plane.utils.content_validator import validate_html_content

    comment_html = f"<p>{escape(comment)}</p>"
    is_valid, message, clean_html = validate_html_content(comment_html)
    if not is_valid:
        return {"error": f"Comment rejected: {message}"}

    issue = item.issue
    with acting_as(user):
        item.status = IntakeIssueStatus.REJECTED
        item.save()
        if issue is not None:
            IssueComment.objects.create(
                project_id=project_id,
                workspace=project.workspace,
                issue=issue,
                comment_html=clean_html or comment_html,
                actor=user,
                created_by=user,
                updated_by=user,
            )

    return {
        "id": str(item.id),
        "identifier": _issue_identifier(issue) if issue is not None else None,
        "message": "Declined the intake item",
    }


def _snooze_datetime(value, project):
    """A timezone-aware snooze ``until`` value, or ``(None, error)``."""
    if value in (None, ""):
        return None, "A snooze date (until) is required"
    from plane.utils.timezone_converter import snooze_day_start

    dt = snooze_day_start(str(value), str(project.id))
    if dt is not None:
        return dt, None
    # Fall back to an ISO datetime; IntakeIssue.save() floors it to that day's
    # midnight in the project timezone.
    from datetime import datetime as _dt

    try:
        naive = _dt.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None, f"Invalid snooze date: {value}"
    if naive.tzinfo is None:
        return naive, None
    return naive, None


def _execute_snooze_intake_item(user, slug, args, project, project_id):
    item = _resolve_intake_item(user, slug, project_id, args.get("intake_item_id") or "")
    if item is None:
        return {"error": "Intake item not found or access denied"}
    if item.status not in (IntakeIssueStatus.PENDING, IntakeIssueStatus.SNOOZED):
        return {"error": "Only pending or snoozed intake items can be snoozed"}

    snoozed_till, error = _snooze_datetime(args.get("until"), project)
    if error:
        return {"error": error}

    issue = item.issue
    with acting_as(user):
        item.status = IntakeIssueStatus.SNOOZED
        item.snoozed_till = snoozed_till
        item.save()

    return {
        "id": str(item.id),
        "identifier": _issue_identifier(issue) if issue is not None else None,
        "snoozed_till": item.snoozed_till.isoformat() if item.snoozed_till else None,
        "message": "Snoozed the intake item",
    }


def _execute_mark_intake_duplicate(user, slug, args, project, project_id):
    item = _resolve_intake_item(user, slug, project_id, args.get("intake_item_id") or "")
    if item is None:
        return {"error": "Intake item not found or access denied"}

    duplicate = _resolve_issue(user, slug, project_id, args.get("duplicate_of") or "")
    if duplicate is None:
        return {"error": "The work item to mark as the original was not found in this project"}
    if item.issue_id == duplicate.id:
        return {"error": "An intake item cannot be a duplicate of itself"}

    issue = item.issue
    with acting_as(user):
        item.status = IntakeIssueStatus.DUPLICATE
        item.duplicate_to = duplicate
        item.save()

    return {
        "id": str(item.id),
        "identifier": _issue_identifier(issue) if issue is not None else None,
        "duplicate_of": _issue_identifier(duplicate),
        "message": "Marked the intake item as a duplicate",
    }


# ---------------------------------------------------------------------------
# Approval-card descriptions.
# ---------------------------------------------------------------------------


def _intake_label(args):
    ref = args.get("intake_item_id") or "the intake item"
    return f"intake item {ref}"


def _describe_accept_intake_item(user, slug, args):
    extras = [
        field
        for field in ("priority", "label_ids", "assignee_ids", "module_id", "cycle_id")
        if args.get(field)
    ]
    suffix = f" (set {', '.join(extras)})" if extras else ""
    return f"Accept {_intake_label(args)}{suffix}"


def _describe_decline_intake_item(user, slug, args):
    return f"Decline {_intake_label(args)}"


def _describe_snooze_intake_item(user, slug, args):
    return f"Snooze {_intake_label(args)} until {args.get('until', '?')}"


def _describe_mark_intake_duplicate(user, slug, args):
    return f"Mark {_intake_label(args)} as a duplicate of {args.get('duplicate_of', '?')}"


TOOLS = [
    Tool(
        name="accept_intake_item",
        tier="mutating",
        area="intake",
        schema={
            "type": "function",
            "function": {
                "name": "accept_intake_item",
                "description": (
                    "Accept an inbox intake item, moving it out of triage to the project's default "
                    "state. Optionally set its priority, labels, assignees, module or cycle as it "
                    "leaves triage. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "intake_item_id": {
                            "type": "string",
                            "description": "The intake item's UUID, or its work item UUID / PROJ-N identifier",
                        },
                        "priority": {"type": "string", "description": "optional: urgent/high/medium/low/none"},
                        "label_ids": {"type": "array", "items": {"type": "string"}},
                        "assignee_ids": {"type": "array", "items": {"type": "string"}},
                        "module_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                    },
                    "required": ["project_id", "intake_item_id"],
                },
            },
        },
        execute=_execute_accept_intake_item,
        describe=_describe_accept_intake_item,
    ),
    Tool(
        name="decline_intake_item",
        tier="mutating",
        area="intake",
        schema={
            "type": "function",
            "function": {
                "name": "decline_intake_item",
                "description": (
                    "Decline an inbox intake item, with a reason that is left as a comment on its "
                    "work item. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "intake_item_id": {
                            "type": "string",
                            "description": "The intake item's UUID, or its work item UUID / PROJ-N identifier",
                        },
                        "comment": {"type": "string", "description": "The reason for declining"},
                    },
                    "required": ["project_id", "intake_item_id", "comment"],
                },
            },
        },
        execute=_execute_decline_intake_item,
        describe=_describe_decline_intake_item,
    ),
    Tool(
        name="snooze_intake_item",
        tier="mutating",
        area="intake",
        schema={
            "type": "function",
            "function": {
                "name": "snooze_intake_item",
                "description": (
                    "Snooze an inbox intake item until a later date, so it returns to the inbox "
                    "then. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "intake_item_id": {
                            "type": "string",
                            "description": "The intake item's UUID, or its work item UUID / PROJ-N identifier",
                        },
                        "until": {"type": "string", "description": "The date to snooze until, YYYY-MM-DD"},
                    },
                    "required": ["project_id", "intake_item_id", "until"],
                },
            },
        },
        execute=_execute_snooze_intake_item,
        describe=_describe_snooze_intake_item,
    ),
    Tool(
        name="mark_intake_duplicate",
        tier="mutating",
        area="intake",
        schema={
            "type": "function",
            "function": {
                "name": "mark_intake_duplicate",
                "description": (
                    "Mark an inbox intake item as a duplicate of an existing work item in the same "
                    "project. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "intake_item_id": {
                            "type": "string",
                            "description": "The intake item's UUID, or its work item UUID / PROJ-N identifier",
                        },
                        "duplicate_of": {
                            "type": "string",
                            "description": "The existing work item's UUID or PROJ-N identifier",
                        },
                    },
                    "required": ["project_id", "intake_item_id", "duplicate_of"],
                },
            },
        },
        execute=_execute_mark_intake_duplicate,
        describe=_describe_mark_intake_duplicate,
    ),
]


for _tool in TOOLS:
    registry.register(_tool)

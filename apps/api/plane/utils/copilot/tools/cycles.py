# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""cycles Copilot tools.

A cycle is a time-boxed sprint of work items. These tools let the Copilot plan
and report on cycles: create/update them, move work items in and out, transfer
unfinished work to the next cycle, archive/restore them, and read a cycle's
progress (state-group counts, scope change and a burndown series).
"""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import Cycle, CycleIssue, Issue
from plane.utils.copilot._helpers import (
    _bulk_targets,
    _resolve_cycle,
    _resolve_issue,
    _resolve_project,
    _resolve_scope,
    _scope_card_label,
)
from plane.utils.cycle_transfer_issues import transfer_cycle_issues
from django.utils import timezone
from plane.utils.timezone_converter import convert_to_utc
from crum import set_current_user


# The fields an update_cycle call can change (name, description, dates).
_CYCLE_UPDATE_FIELDS = ("name", "description", "start_date", "end_date")


def cycle_status_label(cycle) -> str | None:
    """The cycle's status as current/upcoming/completed/draft, or None."""
    if cycle.start_date is None and cycle.end_date is None:
        return "draft"
    now = timezone.now()
    if cycle.start_date is not None and cycle.end_date is not None:
        if cycle.start_date <= now <= cycle.end_date:
            return "current"
        if cycle.start_date > now:
            return "upcoming"
        if cycle.end_date < now:
            return "completed"
    return None


def _cycle_dates(args, project_id):
    """Validate and convert the optional start/end dates of a cycle write.

    Returns ``(error, start_date, end_date)``. Both dates must be supplied
    together (a draft cycle has none), and they are converted to the project's
    UTC day boundaries exactly as the UI does.
    """
    start = args.get("start_date")
    end = args.get("end_date")
    has_start = start not in (None, "")
    has_end = end not in (None, "")
    if has_start != has_end:
        return "Both start_date and end_date are either required or are to be null", None, None
    if not has_start:
        return None, None, None
    try:
        start_date = convert_to_utc(date=str(start), project_id=project_id, is_start_date=True)
        end_date = convert_to_utc(date=str(end), project_id=project_id)
    except Exception as exc:  # noqa: BLE001 - a bad date becomes a clear error
        return f"Invalid cycle dates: {exc}", None, None
    if start_date > end_date:
        return "Start date cannot exceed end date", None, None
    return None, start_date, end_date


def _execute_create_cycle(user, slug, args, project, project_id):
    name = (args.get("name") or "").strip()
    if not name:
        return {"error": "A cycle name is required"}
    error, start_date, end_date = _cycle_dates(args, project_id)
    if error:
        return {"error": error}

    set_current_user(user)
    try:
        cycle = Cycle.objects.create(
            name=name,
            description=args.get("description") or "",
            start_date=start_date,
            end_date=end_date,
            project=project,
            workspace=project.workspace,
            owned_by=user,
        )
    finally:
        set_current_user(None)
    result = {
        "id": str(cycle.id),
        "name": cycle.name,
        "message": f"Created cycle “{cycle.name}”.",
    }
    if start_date is not None:
        result["start_date"] = start_date.isoformat()
        result["end_date"] = end_date.isoformat()
    return result


def _execute_update_cycle(user, slug, args, project, project_id):
    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    if cycle.archived_at is not None:
        return {"error": "Archived cycles cannot be updated"}
    if cycle.end_date is not None and cycle.end_date < timezone.now():
        return {"error": "The cycle has already been completed so it cannot be edited"}

    updates = {}
    if args.get("name"):
        updates["name"] = args["name"]
    if "description" in args and args["description"] is not None:
        updates["description"] = args["description"]
    if args.get("start_date") or args.get("end_date"):
        error, start_date, end_date = _cycle_dates(args, project_id)
        if error:
            return {"error": error}
        updates["start_date"] = start_date
        updates["end_date"] = end_date

    if not updates:
        return {"error": "Nothing to update"}

    set_current_user(user)
    try:
        for field, value in updates.items():
            setattr(cycle, field, value)
        cycle.save()
    finally:
        set_current_user(None)
    return {"id": str(cycle.id), "name": cycle.name, "updated": True}


def _execute_archive_cycle(user, slug, args, project, project_id):
    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    if cycle.archived_at is not None:
        return {"error": "The cycle is already archived"}
    if cycle.end_date is None or cycle.end_date >= timezone.now():
        return {"error": "Only completed cycles can be archived"}
    set_current_user(user)
    try:
        cycle.archived_at = timezone.now()
        cycle.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(cycle.id), "name": cycle.name, "archived": True}


def _execute_restore_cycle(user, slug, args, project, project_id):
    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "", include_archived=True)
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    if cycle.archived_at is None:
        return {"error": "The cycle is not archived"}
    set_current_user(user)
    try:
        cycle.archived_at = None
        cycle.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(cycle.id), "name": cycle.name, "restored": True}


def _resolve_target_issues(user, slug, project_id, args):
    """Resolve explicit identifiers or a scope to work-item instances in the project."""
    error, identifiers = _bulk_targets(user, slug, project_id, args)
    if error:
        return error, []
    if not identifiers:
        return "No work items were given", []
    issues, missing, seen = [], [], set()
    for raw in identifiers:
        issue = _resolve_issue(user, slug, project_id, str(raw))
        if issue is None:
            missing.append(str(raw))
        elif issue.id not in seen:
            seen.add(issue.id)
            issues.append(issue)
    if not issues:
        return "None of the work items were found in this project", []
    return None, issues


def _execute_add_work_items_to_cycle(user, slug, args, project, project_id):
    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    if cycle.end_date is not None and cycle.end_date < timezone.now():
        return {"error": "The cycle has already been completed so no new issues can be added"}
    error, issues = _resolve_target_issues(user, slug, project_id, args)
    if error:
        return {"error": error}

    set_current_user(user)
    try:
        for issue in issues:
            CycleIssue.objects.get_or_create(
                cycle=cycle,
                issue=issue,
                project_id=project_id,
                workspace_id=project.workspace_id,
            )
    finally:
        set_current_user(None)
    return {"cycle_id": str(cycle.id), "added": len(issues)}


def _execute_remove_work_items_from_cycle(user, slug, args, project, project_id):
    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    error, issues = _resolve_target_issues(user, slug, project_id, args)
    if error:
        return {"error": error}

    set_current_user(user)
    try:
        removed = CycleIssue.objects.filter(
            cycle=cycle, issue_id__in=[i.id for i in issues], deleted_at__isnull=True
        ).delete()
    finally:
        set_current_user(None)
    # ``SoftDeletionQuerySet.delete`` returns an int (the affected row count).
    removed_count = removed if isinstance(removed, int) else len(issues)
    return {"cycle_id": str(cycle.id), "removed": removed_count}


def _execute_transfer_unfinished_work(user, slug, args, project, project_id):
    cycle = _resolve_cycle(user, slug, project_id, args.get("cycle_id") or "")
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    new_cycle = _resolve_cycle(user, slug, project_id, args.get("new_cycle_id") or "")
    if new_cycle is None:
        return {"error": "Target cycle not found or access denied"}
    if cycle.id == new_cycle.id:
        return {"error": "The source and target cycles are the same"}

    set_current_user(user)
    try:
        result = transfer_cycle_issues(
            slug=slug,
            project_id=project_id,
            cycle_id=str(cycle.id),
            new_cycle_id=str(new_cycle.id),
            request=None,
            user_id=user.id,
        )
    finally:
        set_current_user(None)
    if result.get("error"):
        return {"error": result["error"]}
    return {
        "cycle_id": str(cycle.id),
        "new_cycle_id": str(new_cycle.id),
        "transferred": True,
    }


def _run_get_cycle_progress(user, slug, args):
    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {"error": "Project not found or access denied"}
    cycle = _resolve_cycle(user, slug, str(project.id), args.get("cycle_id") or "")
    if cycle is None:
        return {"error": "Cycle not found or access denied"}

    cycle_id = str(cycle.id)
    base = Issue.issue_objects.filter(
        issue_cycle__cycle_id=cycle_id,
        issue_cycle__deleted_at__isnull=True,
        workspace__slug=slug,
        project_id=project.id,
    )

    counts = {
        group: base.filter(state__group=group).count()
        for group in ("backlog", "unstarted", "started", "completed", "cancelled")
    }
    total = sum(counts.values())

    # Per-assignee counts from the issue->assignee through model.
    from django.db.models import Count, Q

    from plane.db.models import IssueAssignee

    assignee_counts = (
        IssueAssignee.objects.filter(issue__in=base, deleted_at__isnull=True)
        .values("assignee__id", "assignee__display_name", "assignee__email")
        .annotate(
            total=Count("issue", distinct=True),
            completed=Count("issue", distinct=True, filter=Q(issue__state__group="completed")),
        )
        .order_by("assignee__display_name")
    )
    assignees = [
        {
            "assignee_id": str(row["assignee__id"]) if row["assignee__id"] else None,
            "display_name": row["assignee__display_name"] or row["assignee__email"] or None,
            "total": row["total"],
            "completed": row["completed"],
        }
        for row in assignee_counts
    ]

    # A transferred cycle stores a progress snapshot: the scope and completion
    # chart at transfer time. Scope change is the delta between the snapshot's
    # total and the current total (items added to or removed from the cycle
    # since it was closed out), so the model can report how the cycle's scope
    # drifted.
    progress = cycle.progress_snapshot if isinstance(cycle.progress_snapshot, dict) else {}
    distribution = progress.get("distribution") if isinstance(progress.get("distribution"), dict) else {}
    completion_chart = distribution.get("completion_chart") or {}
    snapshot_total = progress.get("total_issues")
    scope_change = None
    if isinstance(snapshot_total, int):
        scope_change = {
            "at_transfer": snapshot_total,
            "now": total,
            "change": total - snapshot_total,
        }

    return {
        "cycle_id": cycle_id,
        "name": cycle.name,
        "status": cycle_status_label(cycle),
        "start_date": cycle.start_date.isoformat() if cycle.start_date else None,
        "end_date": cycle.end_date.isoformat() if cycle.end_date else None,
        "counts": {
            "total": total,
            **counts,
        },
        "scope_change": scope_change,
        "burndown": completion_chart if isinstance(completion_chart, dict) else {},
        "assignees": assignees,
    }


# ---------------------------------------------------------------------------
# Approval-card descriptions.
# ---------------------------------------------------------------------------


def _describe_create_cycle(user, slug, args):
    return f"Create cycle “{args.get('name', '')}”"


def _describe_update_cycle(user, slug, args):
    fields = [f for f in _CYCLE_UPDATE_FIELDS if args.get(f)]
    return f"Update cycle {args.get('cycle_id', '')} ({', '.join(fields) or 'no fields'})"


def _describe_archive_cycle(user, slug, args):
    return f"Archive cycle {args.get('cycle_id', '')}"


def _describe_restore_cycle(user, slug, args):
    return f"Restore cycle {args.get('cycle_id', '')} from the archive"


def _cycle_membership_label(user, slug, args, verb):
    if args.get("scope"):
        resolved = _resolve_scope(user, slug, args.get("project_id", ""), args.get("scope"))
        if resolved is None:
            return f"{verb} work items (scope could not be resolved)"
        count, names = _scope_card_label(resolved["entries"])
        suffix = f" ({names})" if names else ""
        return f"{verb} {count} work item(s) to this cycle{suffix}"
    count = len(args.get("identifiers") or [])
    return f"{verb} {count} work item(s) to this cycle"


def _describe_add_work_items_to_cycle(user, slug, args):
    return _cycle_membership_label(user, slug, args, "Add")


def _describe_remove_work_items_from_cycle(user, slug, args):
    return _cycle_membership_label(user, slug, args, "Remove")


def _describe_transfer_unfinished_work(user, slug, args):
    return f"Transfer unfinished work from cycle {args.get('cycle_id', '')} to {args.get('new_cycle_id', '')}"


def _describe_get_cycle_progress(user, slug, args):
    return "Run get_cycle_progress"


def _validate_update_cycle(user, slug, args):
    fields = [f for f in _CYCLE_UPDATE_FIELDS if args.get(f)]
    allowed = ", ".join(_CYCLE_UPDATE_FIELDS)
    if not fields:
        return f"Nothing to change: name at least one field to update ({allowed})."
    return None


def _scope_schema():
    """The shared scope filter object for the cycle membership tools."""
    return {
        "type": "object",
        "description": (
            "Instead of listing identifiers, target every matching work item. Either a saved "
            "view by id or name ({\"view_id\": \"...\"}), or filters: module_ids, state_ids, "
            "state_group, priority, label_ids, assignee_ids, cycle_ids, created_by_ids (arrays) "
            "or a query string; the flat names module, state, label, assignee, cycle, created_by "
            "also work."
        ),
        "properties": {
            "view_id": {"type": "string"},
            "query": {"type": "string"},
            "module_ids": {"type": "array", "items": {"type": "string"}},
            "state_ids": {"type": "array", "items": {"type": "string"}},
            "state_group": {"type": "array", "items": {"type": "string"}},
            "priority": {"type": "array", "items": {"type": "string"}},
            "label_ids": {"type": "array", "items": {"type": "string"}},
            "assignee_ids": {"type": "array", "items": {"type": "string"}},
            "cycle_ids": {"type": "array", "items": {"type": "string"}},
            "created_by_ids": {"type": "array", "items": {"type": "string"}},
            "module": {"type": "array", "items": {"type": "string"}},
            "state": {"type": "array", "items": {"type": "string"}},
            "label": {"type": "array", "items": {"type": "string"}},
            "assignee": {"type": "array", "items": {"type": "string"}},
            "cycle": {"type": "array", "items": {"type": "string"}},
            "created_by": {"type": "array", "items": {"type": "string"}},
        },
    }


TOOLS = [
    Tool(
        name="create_cycle",
        tier="mutating",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "create_cycle",
                "description": (
                    "Propose creating a cycle in a project. Optionally set a description and a "
                    "start/end date window (both dates or neither). Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description": {"type": "string", "description": "Optional plain-text description"},
                        "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "end_date": {"type": "string", "description": "YYYY-MM-DD"},
                    },
                    "required": ["project_id", "name"],
                },
            },
        },
        execute=_execute_create_cycle,
        describe=_describe_create_cycle,
    ),
    Tool(
        name="update_cycle",
        tier="mutating",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "update_cycle",
                "description": (
                    "Propose changing a cycle: name, description, or its start/end date window. "
                    "Fields left out are unchanged. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string", "description": "Cycle UUID"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "end_date": {"type": "string", "description": "YYYY-MM-DD"},
                    },
                    "required": ["project_id", "cycle_id"],
                },
            },
        },
        execute=_execute_update_cycle,
        describe=_describe_update_cycle,
        validate=_validate_update_cycle,
    ),
    Tool(
        name="add_work_items_to_cycle",
        tier="mutating",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "add_work_items_to_cycle",
                "description": (
                    "Propose adding existing work items to a cycle. Target them by explicit "
                    "identifiers or by a scope resolved on the server. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                        "identifiers": {"type": "array", "items": {"type": "string"}},
                        "scope": _scope_schema(),
                    },
                    "required": ["project_id", "cycle_id"],
                },
            },
        },
        execute=_execute_add_work_items_to_cycle,
        describe=_describe_add_work_items_to_cycle,
    ),
    Tool(
        name="remove_work_items_from_cycle",
        tier="mutating",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "remove_work_items_from_cycle",
                "description": (
                    "Propose removing work items from a cycle (they are not deleted). Target them "
                    "by explicit identifiers or by a scope resolved on the server. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                        "identifiers": {"type": "array", "items": {"type": "string"}},
                        "scope": _scope_schema(),
                    },
                    "required": ["project_id", "cycle_id"],
                },
            },
        },
        execute=_execute_remove_work_items_from_cycle,
        describe=_describe_remove_work_items_from_cycle,
    ),
    Tool(
        name="transfer_unfinished_work",
        tier="mutating",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "transfer_unfinished_work",
                "description": (
                    "Propose moving a cycle's unfinished work items (backlog/unstarted/started) to "
                    "another cycle, and snapshotting the source cycle's progress. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string", "description": "The source cycle"},
                        "new_cycle_id": {"type": "string", "description": "The cycle to move unfinished work into"},
                    },
                    "required": ["project_id", "cycle_id", "new_cycle_id"],
                },
            },
        },
        execute=_execute_transfer_unfinished_work,
        describe=_describe_transfer_unfinished_work,
    ),
    Tool(
        name="restore_cycle",
        tier="mutating",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "restore_cycle",
                "description": "Restore an archived cycle back to the active cycles. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                    },
                    "required": ["project_id", "cycle_id"],
                },
            },
        },
        execute=_execute_restore_cycle,
        describe=_describe_restore_cycle,
    ),
    Tool(
        name="archive_cycle",
        tier="destructive",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "archive_cycle",
                "description": (
                    "Archive a cycle (reversible: it leaves the active list and can be restored). "
                    "Only completed cycles can be archived. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                    },
                    "required": ["project_id", "cycle_id"],
                },
            },
        },
        execute=_execute_archive_cycle,
        describe=_describe_archive_cycle,
    ),
    Tool(
        name="get_cycle_progress",
        tier="read",
        area="cycles",
        schema={
            "type": "function",
            "function": {
                "name": "get_cycle_progress",
                "description": (
                    "Read a cycle's progress: counts per state group, scope change, a burndown "
                    "(completion chart) series when it was snapshotted, and per-assignee counts."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                    },
                    "required": ["project_id", "cycle_id"],
                },
            },
        },
        run=_run_get_cycle_progress,
        describe=_describe_get_cycle_progress,
    ),
]


for _tool in TOOLS:
    registry.register(_tool)
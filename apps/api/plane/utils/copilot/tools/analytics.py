# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Analytics Copilot tools.

Accurate numbers and trends without paging through items. The model used to
answer "how many open items do we have?" by paging ``search_work_items`` (which
is capped), so counts were wrong for any project larger than a page. These tools
run the aggregates in the database, scoped to the acting user's own membership,
and return data already shaped for charts (``{key, name, count}`` entries).

The core tool is :func:`_run_aggregate_work_items` — one read tool that groups
work items by any of state, state_group, assignee, priority, label, cycle,
module or created_by, with a count or estimate-sum metric, an optional date
range and an optional time-series interval. The prebuilt tools (velocity,
burndown, workload, overdue, trend) are thin, well-named wrappers over the same
aggregation engine so the model reaches for the right number without composing
the group-by itself.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate, TruncDay, TruncMonth, TruncWeek

from plane.db.models import Issue
from plane.utils.copilot.base import Tool, registry
from plane.utils.copilot._helpers import (
    _accessible_projects,
    _resolve_cycle,
    _resolve_project,
)

# The group-by dimensions ``aggregate_work_items`` accepts. Each maps to the
# queryset annotation/values key used to bucket the work items.
_GROUP_BY = (
    "state",
    "state_group",
    "assignee",
    "priority",
    "label",
    "cycle",
    "module",
    "created_by",
)

# The metrics a group can be measured by.
_METRICS = ("count", "estimate_sum")

# The date fields a range or time series can be anchored on.
_DATE_FIELDS = ("created_at", "completed_at", "start_date", "target_date")

# The time-series intervals.
_INTERVALS = ("day", "week", "month")

# The state groups that count as "active" (not finished) for overdue/velocity.
_ACTIVE_STATE_GROUPS = ("backlog", "unstarted", "started")


def _base_queryset(user, slug: str, project_ref: Optional[str]):
    """The work items the acting user can see, scoped to a project or the whole
    workspace. Mirrors the list reader's access rule: a named project must be one
    the user is an active member of; otherwise every accessible project."""
    if project_ref:
        project = _resolve_project(user, slug, project_ref)
        if project is None:
            return None
        return Issue.issue_objects.filter(workspace__slug=slug, project_id=project.id)
    project_ids = _accessible_projects(user, slug).values_list("id", flat=True)
    return Issue.issue_objects.filter(workspace__slug=slug, project_id__in=project_ids)


def _apply_date_range(qs, date_field: str, range_: Optional[dict]):
    """Apply a ``{after, before}`` (or ``{on}``) range to a date field."""
    if not isinstance(range_, dict):
        return qs
    after = range_.get("after")
    before = range_.get("before")
    on = range_.get("on")
    if on:
        return qs.filter(**{f"{date_field}__date": on})
    if after:
        qs = qs.filter(**{f"{date_field}__date__gte": after})
    if before:
        qs = qs.filter(**{f"{date_field}__date__lte": before})
    return qs


def _group_annotation(group_by: str):
    """The ``values`` key and a human label for one group-by dimension."""
    if group_by == "state":
        return "state_id", "state__name"
    if group_by == "state_group":
        return "state__group", "state__group"
    if group_by == "assignee":
        return "assignees__id", "assignees__display_name"
    if group_by == "priority":
        return "priority", "priority"
    if group_by == "label":
        return "labels__id", "labels__name"
    if group_by == "cycle":
        return "issue_cycle__cycle_id", "issue_cycle__cycle__name"
    if group_by == "module":
        return "issue_module__module_id", "issue_module__module__name"
    if group_by == "created_by":
        return "created_by_id", "created_by__display_name"
    raise ValueError(f"Unknown group_by: {group_by}")


def _metric_annotation(metric: str):
    """The aggregate expression for a metric."""
    if metric == "estimate_sum":
        return Sum("estimate_point__key")
    return Count("id", distinct=True)


def _rows_to_chart(rows, key_field: str, name_field: str) -> list[dict]:
    """Shape ``values()`` rows into ``{key, name, count}`` chart entries."""
    return [
        {
            "key": str(row[key_field]) if row.get(key_field) is not None else "none",
            "name": row.get(name_field) or "None",
            "count": row["count"] or 0,
        }
        for row in rows
    ]


def _run_aggregate_work_items(user, slug, args):
    project_ref = args.get("project_id")
    qs = _base_queryset(user, slug, project_ref)
    if qs is None:
        return {"error": "Project not found or access denied"}

    group_by = args.get("group_by") or "state_group"
    if group_by not in _GROUP_BY:
        return {"error": f"group_by must be one of {', '.join(_GROUP_BY)}"}

    metric = args.get("metric") or "count"
    if metric not in _METRICS:
        return {"error": f"metric must be one of {', '.join(_METRICS)}"}

    date_field = args.get("date_field")
    if date_field and date_field not in _DATE_FIELDS:
        return {"error": f"date_field must be one of {', '.join(_DATE_FIELDS)}"}

    # Optional filters, mirroring the list layer's flat filter form.
    filters = args.get("filters") if isinstance(args.get("filters"), dict) else {}
    if filters.get("state_group"):
        qs = qs.filter(state__group__in=filters["state_group"])
    if filters.get("priority"):
        qs = qs.filter(priority__in=filters["priority"])

    # A date range narrows the set before grouping; an interval turns the result
    # into a time series bucketed by the date field.
    range_ = args.get("range")
    if date_field and range_:
        qs = _apply_date_range(qs, date_field, range_)

    interval = args.get("interval")
    if interval and interval not in _INTERVALS:
        return {"error": f"interval must be one of {', '.join(_INTERVALS)}"}

    key_field, name_field = _group_annotation(group_by)
    aggregate = _metric_annotation(metric)

    if interval and date_field:
        # Time series: bucket by the date field, then group within each bucket.
        trunc = {"day": TruncDay, "week": TruncWeek, "month": TruncMonth}[interval]
        rows = (
            qs.annotate(bucket=trunc(date_field))
            .values("bucket", key_field)
            .annotate(count=aggregate)
            .order_by("bucket", key_field)
        )
        series: dict[str, list[dict]] = {}
        for row in rows:
            bucket = row["bucket"].strftime("%Y-%m-%d") if row["bucket"] else "none"
            series.setdefault(bucket, []).append(
                {
                    "key": str(row[key_field]) if row[key_field] is not None else "none",
                    "name": row.get(name_field) or "None",
                    "count": row["count"] or 0,
                }
            )
        return {
            "group_by": group_by,
            "metric": metric,
            "interval": interval,
            "date_field": date_field,
            "series": series,
        }

    rows = qs.values(key_field, name_field).annotate(count=aggregate).order_by("-count")
    return {
        "group_by": group_by,
        "metric": metric,
        "total": qs.count(),
        "groups": _rows_to_chart(rows, key_field, name_field),
    }


def _run_work_item_velocity(user, slug, args):
    """Completed work items per cycle (or per week when no cycle is named)."""
    project_ref = args.get("project_id")
    qs = _base_queryset(user, slug, project_ref)
    if qs is None:
        return {"error": "Project not found or access denied"}

    cycle_ref = args.get("cycle_id")
    if cycle_ref:
        cycle = _resolve_cycle(user, slug, project_ref or "", cycle_ref)
        if cycle is None:
            return {"error": "Cycle not found or access denied"}
        completed = (
            Issue.issue_objects.filter(
                workspace__slug=slug,
                issue_cycle__cycle_id=cycle.id,
                issue_cycle__deleted_at__isnull=True,
                state__group="completed",
            )
            .annotate(day=TruncDate("completed_at"))
            .values("day")
            .annotate(count=Count("id", distinct=True))
            .order_by("day")
        )
        points = [
            {"key": row["day"].strftime("%Y-%m-%d"), "name": row["day"].strftime("%Y-%m-%d"), "count": row["count"]}
            for row in completed
        ]
        return {"cycle": cycle.name, "interval": "day", "points": points}

    # Per-cycle velocity across the accessible projects.
    rows = (
        qs.filter(state__group="completed")
        .values("issue_cycle__cycle_id", "issue_cycle__cycle__name")
        .annotate(count=Count("id", distinct=True))
        .order_by("-count")
    )
    return {
        "interval": "cycle",
        "cycles": [
            {
                "key": str(row["issue_cycle__cycle_id"]) if row["issue_cycle__cycle_id"] else "none",
                "name": row["issue_cycle__cycle__name"] or "No cycle",
                "count": row["count"],
            }
            for row in rows
        ],
    }


def _run_cycle_burndown(user, slug, args):
    """Remaining vs completed work items across a cycle's days."""
    project_ref = args.get("project_id")
    cycle_ref = args.get("cycle_id")
    if not cycle_ref:
        return {"error": "A cycle_id is required for a burndown"}
    cycle = _resolve_cycle(user, slug, project_ref or "", cycle_ref)
    if cycle is None:
        return {"error": "Cycle not found or access denied"}

    issues = Issue.issue_objects.filter(
        workspace__slug=slug,
        issue_cycle__cycle_id=cycle.id,
        issue_cycle__deleted_at__isnull=True,
    )
    total = issues.count()
    completed = issues.filter(state__group="completed").count()
    remaining = total - completed

    # Completed per day, for the ideal-vs-actual line.
    daily = (
        issues.filter(state__group="completed")
        .annotate(day=TruncDate("completed_at"))
        .values("day")
        .annotate(count=Count("id", distinct=True))
        .order_by("day")
    )
    points = [
        {"key": row["day"].strftime("%Y-%m-%d"), "name": row["day"].strftime("%Y-%m-%d"), "count": row["count"]}
        for row in daily
    ]
    return {
        "cycle": cycle.name,
        "start_date": cycle.start_date.date().isoformat() if cycle.start_date else None,
        "end_date": cycle.end_date.date().isoformat() if cycle.end_date else None,
        "total": total,
        "completed": completed,
        "remaining": remaining,
        "points": points,
    }


def _run_assignee_workload(user, slug, args):
    """Open work items per assignee, with an optional estimate sum."""
    project_ref = args.get("project_id")
    qs = _base_queryset(user, slug, project_ref)
    if qs is None:
        return {"error": "Project not found or access denied"}

    open_qs = qs.filter(state__group__in=_ACTIVE_STATE_GROUPS)
    rows = (
        open_qs.values("assignees__id", "assignees__display_name")
        .annotate(
            count=Count("id", distinct=True),
            estimate_sum=Sum("estimate_point__key"),
        )
        .order_by("-count")
    )
    return {
        "assignees": [
            {
                "key": str(row["assignees__id"]) if row["assignees__id"] else "none",
                "name": row["assignees__display_name"] or "Unassigned",
                "count": row["count"],
                "estimate_sum": row["estimate_sum"] or 0,
            }
            for row in rows
        ]
    }


def _run_overdue_work_items(user, slug, args):
    """Work items past their target date and still in an active state group."""
    project_ref = args.get("project_id")
    qs = _base_queryset(user, slug, project_ref)
    if qs is None:
        return {"error": "Project not found or access denied"}

    today = datetime.now().date()
    overdue = qs.filter(
        target_date__lt=today,
        state__group__in=_ACTIVE_STATE_GROUPS,
    )
    group_by = args.get("group_by") or "assignee"
    if group_by not in _GROUP_BY:
        return {"error": f"group_by must be one of {', '.join(_GROUP_BY)}"}
    key_field, name_field = _group_annotation(group_by)
    rows = overdue.values(key_field, name_field).annotate(count=Count("id", distinct=True)).order_by("-count")
    return {
        "total": overdue.count(),
        "group_by": group_by,
        "groups": _rows_to_chart(rows, key_field, name_field),
    }


def _run_work_item_trend(user, slug, args):
    """Created vs completed work items over time (day/week/month)."""
    project_ref = args.get("project_id")
    qs = _base_queryset(user, slug, project_ref)
    if qs is None:
        return {"error": "Project not found or access denied"}

    interval = args.get("interval") or "week"
    if interval not in _INTERVALS:
        return {"error": f"interval must be one of {', '.join(_INTERVALS)}"}
    trunc = {"day": TruncDay, "week": TruncWeek, "month": TruncMonth}[interval]

    created = (
        qs.annotate(bucket=trunc("created_at"))
        .values("bucket")
        .annotate(created=Count("id", distinct=True))
        .order_by("bucket")
    )
    completed = (
        qs.filter(state__group="completed")
        .annotate(bucket=trunc("completed_at"))
        .values("bucket")
        .annotate(completed=Count("id", distinct=True))
        .order_by("bucket")
    )
    by_bucket: dict[str, dict] = {}
    for row in created:
        key = row["bucket"].strftime("%Y-%m-%d") if row["bucket"] else "none"
        by_bucket.setdefault(key, {"key": key, "name": key, "created": 0, "completed": 0})
        by_bucket[key]["created"] = row["created"]
    for row in completed:
        key = row["bucket"].strftime("%Y-%m-%d") if row["bucket"] else "none"
        by_bucket.setdefault(key, {"key": key, "name": key, "created": 0, "completed": 0})
        by_bucket[key]["completed"] = row["completed"]
    return {"interval": interval, "points": list(by_bucket.values())}


def _describe_aggregate_work_items(user, slug, args):
    return f"Aggregate work items by {args.get('group_by', 'state_group')}"


def _describe_work_item_velocity(user, slug, args):
    return "Compute work-item velocity"


def _describe_cycle_burndown(user, slug, args):
    return f"Burndown for cycle {args.get('cycle_id', '')}"


def _describe_assignee_workload(user, slug, args):
    return "Compute assignee workload"


def _describe_overdue_work_items(user, slug, args):
    return "Count overdue work items"


def _describe_work_item_trend(user, slug, args):
    return "Compute the created-vs-completed trend"


def _activity_aggregate_work_items(args, index, total):
    return "Aggregating work items"


def _activity_work_item_velocity(args, index, total):
    return "Computing velocity"


def _activity_cycle_burndown(args, index, total):
    return "Computing burndown"


def _activity_assignee_workload(args, index, total):
    return "Computing workload"


def _activity_overdue_work_items(args, index, total):
    return "Counting overdue items"


def _activity_work_item_trend(args, index, total):
    return "Computing the trend"


TOOLS = [
    Tool(
        name="aggregate_work_items",
        tier="read",
        area="analytics",
        schema={
            "type": "function",
            "function": {
                "name": "aggregate_work_items",
                "description": (
                    "Aggregate work items in the database (never by paging) and return counts or "
                    "estimate sums grouped by a dimension. Pass `project_id` to scope to one project, "
                    "or omit it for every project the user can access. `group_by` is one of state, "
                    "state_group, assignee, priority, label, cycle, module, created_by; `metric` is "
                    "count or estimate_sum. To narrow to a date range, pass `date_field` (created_at, "
                    'completed_at, start_date, target_date) with `range` {"after": "YYYY-MM-DD", '
                    '"before": "YYYY-MM-DD"}. To get a time series, also pass `interval` (day, '
                    "week, month). Returns `groups` (chart-shaped {key, name, count} entries) or a "
                    "`series` keyed by bucket when an interval is given."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {
                            "type": "string",
                            "description": "Project UUID or identifier; omit for workspace-wide",
                        },
                        "group_by": {"type": "string", "enum": list(_GROUP_BY)},
                        "metric": {"type": "string", "enum": list(_METRICS)},
                        "date_field": {"type": "string", "enum": list(_DATE_FIELDS)},
                        "range": {
                            "type": "object",
                            "properties": {
                                "after": {"type": "string"},
                                "before": {"type": "string"},
                                "on": {"type": "string"},
                            },
                        },
                        "interval": {"type": "string", "enum": list(_INTERVALS)},
                        "filters": {
                            "type": "object",
                            "description": "Optional state_group and/or priority lists to narrow the set",
                        },
                    },
                },
            },
        },
        run=_run_aggregate_work_items,
        describe=_describe_aggregate_work_items,
        activity_line=_activity_aggregate_work_items,
    ),
    Tool(
        name="work_item_velocity",
        tier="read",
        area="analytics",
        schema={
            "type": "function",
            "function": {
                "name": "work_item_velocity",
                "description": (
                    "Completed work items per cycle (or per day within one cycle when `cycle_id` is "
                    "given). Pass `project_id` to scope to one project."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {
                            "type": "string",
                            "description": "Optional cycle UUID or name for a per-day breakdown",
                        },
                    },
                },
            },
        },
        run=_run_work_item_velocity,
        describe=_describe_work_item_velocity,
        activity_line=_activity_work_item_velocity,
    ),
    Tool(
        name="cycle_burndown",
        tier="read",
        area="analytics",
        schema={
            "type": "function",
            "function": {
                "name": "cycle_burndown",
                "description": (
                    "A cycle's burndown: total, completed and remaining work items, plus completed "
                    "per day. Requires `cycle_id` (UUID or name) and `project_id`."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "cycle_id": {"type": "string"},
                    },
                    "required": ["cycle_id"],
                },
            },
        },
        run=_run_cycle_burndown,
        describe=_describe_cycle_burndown,
        activity_line=_activity_cycle_burndown,
    ),
    Tool(
        name="assignee_workload",
        tier="read",
        area="analytics",
        schema={
            "type": "function",
            "function": {
                "name": "assignee_workload",
                "description": (
                    "Open (active) work items per assignee, with a count and an estimate sum. Pass "
                    "`project_id` to scope to one project."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string"}},
                },
            },
        },
        run=_run_assignee_workload,
        describe=_describe_assignee_workload,
        activity_line=_activity_assignee_workload,
    ),
    Tool(
        name="overdue_work_items",
        tier="read",
        area="analytics",
        schema={
            "type": "function",
            "function": {
                "name": "overdue_work_items",
                "description": (
                    "Work items past their target date and still in an active state group, grouped by "
                    "a dimension (default assignee). Pass `project_id` to scope to one project."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "group_by": {"type": "string", "enum": list(_GROUP_BY)},
                    },
                },
            },
        },
        run=_run_overdue_work_items,
        describe=_describe_overdue_work_items,
        activity_line=_activity_overdue_work_items,
    ),
    Tool(
        name="work_item_trend",
        tier="read",
        area="analytics",
        schema={
            "type": "function",
            "function": {
                "name": "work_item_trend",
                "description": (
                    "Created vs completed work items over time, bucketed by day, week or month. Pass "
                    "`project_id` to scope to one project."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "interval": {"type": "string", "enum": list(_INTERVALS)},
                    },
                },
            },
        },
        run=_run_work_item_trend,
        describe=_describe_work_item_trend,
        activity_line=_activity_work_item_trend,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)

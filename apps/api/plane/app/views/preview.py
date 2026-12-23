# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The one read route an interactive document needs that REST did not have.

Plan 2e lets a document in its preview frame read a small, fixed set of Plane
data — one work item, a list of work items, counts over them, a project's
modules, and its pages. The first two, modules and pages are already routes the
app serves. Counts are not: the Copilot's ``aggregate_work_items`` tool computed
them for the model, so this endpoint is the same computation behind a route, for
a reader that can only make HTTP requests.

It grants nothing new. A preview token may call it (it is on
``preview_token.READ_ROUTES``), and a signed-in session may too — the rule is the
one the Copilot's analytics tool uses, "the work items the acting user can see in
a project they are a member of". It is a ``GET`` that returns counts; it writes
nothing.
"""

from __future__ import annotations

from datetime import date

from django.db.models import Count, Sum
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from plane.app.permissions import allow_permission, ROLE
from plane.db.models import Issue, Project
from plane.utils.copilot._helpers import _accessible_projects

#: The dimensions a count can be grouped by, each as (field, name field).
GROUP_BY = {
    "state_group": ("state__group", "state__group"),
    "priority": ("priority", "priority"),
    "state": ("state_id", "state__name"),
    "assignee": ("assignees__id", "assignees__display_name"),
}

#: The metrics a group can be measured by.
METRICS = ("count", "estimate_sum")


def _parse_date(value) -> date | None:
    if not value:
        return None
    return value if isinstance(value, date) else parse_date(str(value))


class PreviewWorkItemsAggregateEndpoint(APIView):
    """Count work items by one dimension, for a preview document's chart.

    ``GET ?group_by=state_group|priority|state|assignee&metric=count|estimate_sum``
    with optional repeated ``state_group`` / ``priority`` filters and
    ``created_after`` / ``created_before`` dates. Returns
    ``{group_by, metric, rows: [{key, name, value}], total}`` — the rows a chart
    draws, largest first.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None or not _accessible_projects(request.user, slug).filter(pk=project.id).exists():
            return Response({"error": "Project not found or access denied"}, status=status.HTTP_404_NOT_FOUND)

        group_by = (request.query_params.get("group_by") or "state_group").strip()
        metric = (request.query_params.get("metric") or "count").strip()
        if group_by not in GROUP_BY:
            return Response(
                {"error": f"group_by must be one of: {', '.join(GROUP_BY)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if metric not in METRICS:
            return Response(
                {"error": f"metric must be one of: {', '.join(METRICS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = Issue.issue_objects.filter(workspace__slug=slug, project=project)
        state_groups = request.query_params.getlist("state_group")
        if state_groups:
            queryset = queryset.filter(state__group__in=state_groups)
        priorities = request.query_params.getlist("priority")
        if priorities:
            queryset = queryset.filter(priority__in=priorities)
        after = _parse_date(request.query_params.get("created_after"))
        before = _parse_date(request.query_params.get("created_before"))
        if after:
            queryset = queryset.filter(created_at__date__gte=after)
        if before:
            queryset = queryset.filter(created_at__date__lte=before)

        field, name_field = GROUP_BY[group_by]
        measure = Sum("estimate_point__key") if metric == "estimate_sum" else Count("id")
        rows = []
        for row in queryset.values(field, name_field).annotate(value=measure):
            key = row.get(field)
            name = row.get(name_field)
            rows.append(
                {
                    "key": str(key) if key is not None else "none",
                    "name": str(name) if name is not None else "None",
                    "value": row.get("value") or 0,
                }
            )
        rows.sort(key=lambda item: (-item["value"], item["name"]))
        return Response(
            {
                "group_by": group_by,
                "metric": metric,
                "rows": rows,
                "total": sum(item["value"] for item in rows),
            }
        )

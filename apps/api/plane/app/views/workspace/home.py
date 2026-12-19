# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.db.models import Case, Count, F, IntegerField, Q, Value, When

# Module imports
from ..base import BaseAPIView
from plane.db.models.workspace import WorkspaceHomePreference
from plane.app.permissions import allow_permission, ROLE
from plane.db.models import Issue, Workspace
from plane.app.serializers.workspace import WorkspaceHomePreferenceSerializer
from plane.app.views.workspace.user import _visible_issues_q

# Third party imports
from rest_framework.response import Response
from rest_framework import status


class WorkspaceHomePreferenceViewSet(BaseAPIView):
    model = WorkspaceHomePreference

    def get_serializer_class(self):
        return WorkspaceHomePreferenceSerializer

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.get(slug=slug)

        get_preference = WorkspaceHomePreference.objects.filter(user=request.user, workspace_id=workspace.id)

        create_preference_keys = []

        keys = [
            key
            for key, _ in WorkspaceHomePreference.HomeWidgetKeys.choices
            if key not in ["quick_tutorial", "new_at_plane"]
        ]

        sort_order_counter = 1

        for preference in keys:
            if preference not in get_preference.values_list("key", flat=True):
                create_preference_keys.append(preference)

                sort_order = 1000 - sort_order_counter

                preference = WorkspaceHomePreference.objects.bulk_create(
                    [
                        WorkspaceHomePreference(
                            key=key,
                            user=request.user,
                            workspace=workspace,
                            sort_order=sort_order,
                        )
                        for key in create_preference_keys
                    ],
                    batch_size=10,
                    ignore_conflicts=True,
                )
                sort_order_counter += 1

        preference = WorkspaceHomePreference.objects.filter(user=request.user, workspace_id=workspace.id)

        return Response(
            preference.values("key", "is_enabled", "config", "sort_order"),
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def patch(self, request, slug, key):
        preference = WorkspaceHomePreference.objects.filter(key=key, workspace__slug=slug, user=request.user).first()

        if preference:
            serializer = WorkspaceHomePreferenceSerializer(preference, data=request.data, partial=True)

            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        return Response({"detail": "Preference not found"}, status=status.HTTP_400_BAD_REQUEST)


class WorkspaceOverviewStatsEndpoint(BaseAPIView):
    """Per-user workspace-wide counts for the overview stats home widget."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def get(self, request, slug):
        Workspace.objects.get(slug=slug)
        user_id = request.user.id

        assigned_issues_count = (
            Issue.issue_objects.filter(
                Q(assignees__in=[user_id]) & Q(issue_assignee__deleted_at__isnull=True),
                _visible_issues_q(request.user),
                workspace__slug=slug,
            ).count()
        )

        completed_issues_count = (
            Issue.issue_objects.filter(
                Q(assignees__in=[user_id]) & Q(issue_assignee__deleted_at__isnull=True),
                _visible_issues_q(request.user),
                workspace__slug=slug,
                state__group="completed",
            ).count()
        )

        created_issues_count = (
            Issue.issue_objects.filter(
                _visible_issues_q(request.user),
                workspace__slug=slug,
                created_by_id=user_id,
            ).count()
        )

        pending_issues_count = (
            Issue.issue_objects.filter(
                ~Q(state__group__in=["completed", "cancelled"]),
                Q(assignees__in=[user_id]) & Q(issue_assignee__deleted_at__isnull=True),
                _visible_issues_q(request.user),
                workspace__slug=slug,
            ).count()
        )

        return Response(
            {
                "assigned_issues_count": assigned_issues_count,
                "completed_issues_count": completed_issues_count,
                "created_issues_count": created_issues_count,
                "pending_issues_count": pending_issues_count,
            },
            status=status.HTTP_200_OK,
        )


class WorkspaceIssuesDistributionEndpoint(BaseAPIView):
    """Counts of the signed-in user's assigned issues grouped by state group and priority."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def get(self, request, slug):
        Workspace.objects.get(slug=slug)
        user_id = request.user.id

        assigned_q = Q(assignees__in=[user_id]) & Q(issue_assignee__deleted_at__isnull=True)
        base_queryset = Issue.issue_objects.filter(
            assigned_q,
            _visible_issues_q(request.user),
            workspace__slug=slug,
        )

        state_groups = (
            base_queryset.annotate(state_group=F("state__group"))
            .values("state_group")
            .annotate(count=Count("state_group"))
            .order_by("state_group")
        )
        state_groups = [{"state": row["state_group"], "count": row["count"]} for row in state_groups]

        priority_order = ["urgent", "high", "medium", "low", "none"]
        priorities = (
            base_queryset.values("priority")
            .annotate(
                count=Count("priority"),
                priority_order=Case(
                    *[When(priority=priority, then=Value(index)) for index, priority in enumerate(priority_order)],
                    default=Value(len(priority_order)),
                    output_field=IntegerField(),
                ),
            )
            .order_by("priority_order")
        )
        priorities = [{"priority": row["priority"], "count": row["count"]} for row in priorities]

        return Response(
            {
                "state_groups": state_groups,
                "priorities": priorities,
            },
            status=status.HTTP_200_OK,
        )

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.utils import timezone

# Third party imports
from rest_framework import status
from rest_framework.response import Response

from plane.db.models import UserRecentVisit
from plane.app.serializers import WorkspaceRecentVisitSerializer
from plane.app.serializers.workspace import resolve_recent_visit_entity

# Modules imports
from ..base import BaseAPIView, BaseViewSet
from plane.app.permissions import allow_permission, ROLE


# Per-type definition of "finished" for the Resume list. An entity is resumable
# (still open) only when it has *not* reached one of these end states:
#   - issue:  state group is not "completed" or "cancelled"
#   - module: status is not "completed" or "cancelled"
#   - cycle:  end_date has not passed (cycles are time-boxed; a past end_date is
#             the "COMPLETED" cycle status used elsewhere in the product)
RESUMABLE_ENTITY_NAMES = ("issue", "module", "cycle")


def entity_is_resumable(entity_name, entity):
    """Whether a resolved entity is still "open" for the Resume list."""
    if entity_name == "issue":
        state = entity.state
        # A missing state has not reached a completed/cancelled group, so it is open.
        return state is None or state.group not in ("completed", "cancelled")
    if entity_name == "module":
        return entity.status not in ("completed", "cancelled")
    if entity_name == "cycle":
        return entity.end_date is None or entity.end_date >= timezone.now()
    return False


class UserRecentVisitViewSet(BaseViewSet):
    model = UserRecentVisit
    use_read_replica = True

    def get_serializer_class(self):
        return WorkspaceRecentVisitSerializer

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def list(self, request, slug):
        user_recent_visits = UserRecentVisit.objects.filter(workspace__slug=slug, user=request.user)

        entity_name = request.query_params.get("entity_name")

        if entity_name:
            user_recent_visits = user_recent_visits.filter(entity_name=entity_name)

        user_recent_visits = user_recent_visits.filter(entity_name__in=["issue", "page", "project"])

        serializer = WorkspaceRecentVisitSerializer(user_recent_visits[:20], many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class WorkspaceResumeEndpoint(BaseAPIView):
    """Recently-visited, still-open work the user can pick back up.

    Unlike the recents list (which shows any recently visited issue/page/project),
    this joins each visit against its entity's completion status and only returns
    entities the user has *not* finished — open issues and non-completed/non-cancelled
    modules and cycles. Pages and vault documents have no well-defined "finished"
    state, so they are deliberately excluded here.
    """

    use_read_replica = True

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def get(self, request, slug):
        visits = UserRecentVisit.objects.filter(
            workspace__slug=slug,
            user=request.user,
            entity_name__in=RESUMABLE_ENTITY_NAMES,
        ).order_by("-visited_at")[:40]

        # Keep only visits whose entity still exists, is visible and is still open.
        resumable_visits = []
        for visit in visits:
            if visit.entity_identifier is None:
                continue
            entity = resolve_recent_visit_entity(
                visit.entity_name, visit.user_id, visit.project_id, visit.workspace_id, visit.entity_identifier
            )
            if entity is None or not entity_is_resumable(visit.entity_name, entity):
                continue
            resumable_visits.append(visit)

        serializer = WorkspaceRecentVisitSerializer(resumable_visits, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import IntegrityError

from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import allow_permission, ROLE
from plane.app.serializers.pinned import UserPinnedItemSerializer, get_pinned_entity_queryset
from plane.app.views.base import BaseAPIView
from plane.db.models import UserPinnedItem, Workspace


class WorkspacePinnedItemViewSet(BaseAPIView):
    """Per-user pinned items for the workspace home.

    ``GET`` lists the caller's pins with enough entity metadata to render.
    ``POST /toggle/`` flips the pin for a single entity and returns the new
    state, so the pin button needs only one round-trip.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.get(slug=slug)
        pinned_items = UserPinnedItem.objects.filter(
            user=request.user,
            workspace=workspace,
        ).select_related("project")
        serializer = UserPinnedItemSerializer(pinned_items, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def post(self, request, slug):
        workspace = Workspace.objects.get(slug=slug)
        entity_type = request.data.get("entity_type")
        entity_identifier = request.data.get("entity_identifier")
        project_id = request.data.get("project_id")

        valid_types = {choice for choice, _ in UserPinnedItem.EntityType.choices}
        if entity_type not in valid_types:
            return Response({"error": "Invalid entity type"}, status=status.HTTP_400_BAD_REQUEST)
        if not entity_identifier or not project_id:
            return Response(
                {"error": "entity_identifier and project_id are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # The entity must be one the caller can actually see in this workspace.
        queryset = get_pinned_entity_queryset(entity_type, request.user.id, project_id)
        if queryset is None or not queryset.filter(id=entity_identifier, workspace__slug=slug).exists():
            return Response({"error": "Entity not found"}, status=status.HTTP_404_NOT_FOUND)

        existing = UserPinnedItem.objects.filter(
            user=request.user,
            entity_type=entity_type,
            entity_identifier=entity_identifier,
        ).first()
        if existing:
            existing.delete(soft=False)
            return Response({"is_pinned": False, "item": None}, status=status.HTTP_200_OK)

        try:
            pinned_item = UserPinnedItem.objects.create(
                user=request.user,
                workspace=workspace,
                project_id=project_id,
                entity_type=entity_type,
                entity_identifier=entity_identifier,
            )
        except IntegrityError:
            pinned_item = UserPinnedItem.objects.get(
                user=request.user,
                entity_type=entity_type,
                entity_identifier=entity_identifier,
            )

        serializer = UserPinnedItemSerializer(pinned_item)
        return Response({"is_pinned": True, "item": serializer.data}, status=status.HTTP_200_OK)

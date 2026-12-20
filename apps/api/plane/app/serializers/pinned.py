# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db.models import Exists, Q
from rest_framework import serializers

from plane.app.permissions import ROLE
from plane.db.models import (
    UserPinnedItem,
    Issue,
    Module,
    ProjectVaultFile,
    ProjectMember,
)


def _project_member_q(user_id, project_id):
    """A Q that holds only for an active member of an unarchived project."""
    return Q(
        project_id=project_id,
        member_id=user_id,
        is_active=True,
        project__archived_at__isnull=True,
    )


def get_pinned_entity_queryset(entity_type, user_id, project_id):
    """Entities of ``entity_type`` in ``project_id`` that ``user_id`` can see.

    Returns a queryset or ``None`` for an unknown type. The caller either
    filters it by id (serializer) or checks ``.exists()`` (toggle validation).
    """
    if entity_type == UserPinnedItem.EntityType.ISSUE:
        visible = (
            Q(project__project_projectmember__member_id=user_id)
            & Q(project__project_projectmember__is_active=True)
            & Q(project__project_projectmember__deleted_at__isnull=True)
        ) & (
            Q(project__project_projectmember__role__gt=ROLE.GUEST.value)
            | Q(project__guest_view_all_features=True)
            | Q(created_by_id=user_id)
        )
        return Issue.issue_objects.filter(project_id=project_id).filter(visible)

    member = ProjectMember.objects.filter(_project_member_q(user_id, project_id))
    if entity_type == UserPinnedItem.EntityType.MODULE:
        return Module.objects.filter(project_id=project_id, archived_at__isnull=True).filter(Exists(member))
    if entity_type == UserPinnedItem.EntityType.VAULT_DOCUMENT:
        return ProjectVaultFile.objects.filter(project_id=project_id).filter(Exists(member))
    return None


def _entity_data(entity_type, entity):
    project_identifier = entity.project.identifier if entity.project_id else ""
    base = {
        "id": str(entity.id),
        "title": getattr(entity, "name", ""),
        "project_id": str(entity.project_id) if entity.project_id else None,
        "project_identifier": project_identifier,
        "project_name": entity.project.name if entity.project_id else "",
    }
    if entity_type == UserPinnedItem.EntityType.ISSUE:
        base["sequence_id"] = getattr(entity, "sequence_id", None)
    return base


class UserPinnedItemSerializer(serializers.ModelSerializer):
    entity_data = serializers.SerializerMethodField()

    class Meta:
        model = UserPinnedItem
        fields = [
            "id",
            "entity_type",
            "entity_identifier",
            "project_id",
            "created_at",
            "entity_data",
        ]
        read_only_fields = ["workspace", "user", "created_by", "updated_by", "entity_data"]

    def get_entity_data(self, obj):
        queryset = get_pinned_entity_queryset(obj.entity_type, obj.user_id, obj.project_id)
        if queryset is None:
            return None
        entity = queryset.filter(id=obj.entity_identifier).select_related("project").first()
        if entity is None:
            return None
        return _entity_data(obj.entity_type, entity)

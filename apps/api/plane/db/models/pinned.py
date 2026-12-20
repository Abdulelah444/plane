# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.conf import settings
from django.db import models

# Module imports
from .project import ProjectBaseModel


class UserPinnedItem(ProjectBaseModel):
    """A per-user pin of an entity the user wants on their workspace home.

    Pins are deliberately a plain polymorphic reference (``entity_type`` +
    ``entity_identifier``) rather than a generic foreign key: the three entity
    kinds we support — vault documents, modules and work items — are all
    project-scoped, so ``project`` is always set. The store is a sibling of
    Quick Links and Stickies, not a child of them.
    """

    class EntityType(models.TextChoices):
        VAULT_DOCUMENT = "vault_document", "Vault Document"
        MODULE = "module", "Module"
        ISSUE = "issue", "Issue"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pinned_items",
    )
    entity_type = models.CharField(max_length=32, choices=EntityType.choices)
    entity_identifier = models.UUIDField(db_index=True)

    class Meta:
        unique_together = ["user", "entity_type", "entity_identifier", "deleted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "entity_type", "entity_identifier"],
                condition=models.Q(deleted_at__isnull=True),
                name="user_pinned_item_unique_user_entity_when_deleted_at_null",
            )
        ]
        indexes = [
            models.Index(fields=["user", "workspace"], name="user_pinned_usr_ws_idx"),
            models.Index(fields=["entity_type", "entity_identifier"], name="user_pinned_entity_idx"),
        ]
        verbose_name = "User Pinned Item"
        verbose_name_plural = "User Pinned Items"
        db_table = "user_pinned_items"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.user.email} <{self.entity_type}:{self.entity_identifier}>"

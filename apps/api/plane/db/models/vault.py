# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import models

from .project import ProjectBaseModel


class ProjectVaultFolder(ProjectBaseModel):
    """A folder in a project's shared file vault.

    Folders nest through ``parent``. A folder's project is implied by its
    ``project`` field, and any folder whose parent is in a different project is
    rejected by the API layer.
    """

    name = models.CharField(max_length=255)
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        related_name="children",
        null=True,
        blank=True,
    )
    # ``created_by`` already exists on BaseModel; the vault just reads it.
    sort_order = models.FloatField(default=65535)

    class Meta:
        verbose_name = "Project Vault Folder"
        verbose_name_plural = "Project Vault Folders"
        db_table = "project_vault_folders"
        ordering = ("sort_order", "name")
        constraints = [
            # Two live folders with the same name in the same place would make
            # the tree ambiguous, so forbid it per (project, parent, name).
            models.UniqueConstraint(
                fields=["project", "parent", "name"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_vault_folder_name",
            )
        ]

    def __str__(self) -> str:
        return self.name

    def descendant_ids(self) -> list:
        """Ids of every nested folder, so a recursive delete can clean up."""
        collected = []
        frontier = [self.id]
        while frontier:
            children = list(
                ProjectVaultFolder.objects.filter(parent_id__in=frontier, deleted_at__isnull=True).values_list(
                    "id", flat=True
                )
            )
            if not children:
                break
            collected.extend(children)
            frontier = children
        return collected


class ProjectVaultFile(ProjectBaseModel):
    """A file in a project's shared vault.

    The bytes live in ``FileAsset`` (same storage and presigned-URL plumbing as
    attachments); this row supplies the vault-specific organisation a FileAsset
    has no place for: which folder, and who added it.
    """

    asset = models.ForeignKey(
        "db.FileAsset",
        on_delete=models.CASCADE,
        related_name="vault_files",
    )
    folder = models.ForeignKey(
        ProjectVaultFolder,
        on_delete=models.CASCADE,
        related_name="files",
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=255)
    # Kept so the vault can show a description without loading the asset row.
    description = models.TextField(blank=True)

    class Meta:
        verbose_name = "Project Vault File"
        verbose_name_plural = "Project Vault Files"
        db_table = "project_vault_files"
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(
                fields=["project", "folder", "name"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_vault_file_name",
            )
        ]

    def __str__(self) -> str:
        return self.name

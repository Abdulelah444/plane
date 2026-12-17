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
    # The client's "My order": the server stores a float the client can renumber,
    # exactly as it does for folders. Independent of the folder's own sequence —
    # a folder's contents still render folders first, files after.
    sort_order = models.FloatField(default=65535)

    class Meta:
        verbose_name = "Project Vault File"
        verbose_name_plural = "Project Vault Files"
        db_table = "project_vault_files"
        ordering = ("sort_order", "name")
        constraints = [
            models.UniqueConstraint(
                fields=["project", "folder", "name"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_vault_file_name",
            )
        ]

    def __str__(self) -> str:
        return self.name


class ProjectVaultActivity(ProjectBaseModel):
    """One entry in a project's vault activity list: who did what, when.

    Every mutation in the vault — whether it came from the Vault screen or from
    the Copilot's vault tools — is recorded here, so the activity list covers
    both. Rows intentionally outlive the item: ``item_id`` is a plain UUID kept
    even after a delete-forever, so a tombstone still reads ``Alice deleted
    "old.pdf"``.
    """

    class Verb(models.TextChoices):
        CREATED = "created"
        UPLOADED = "uploaded"
        RENAMED = "renamed"
        MOVED = "moved"
        DELETED = "deleted"
        RESTORED = "restored"
        DELETED_FOREVER = "deleted_forever"
        DUPLICATED = "duplicated"
        REORDERED = "reordered"

    class ItemType(models.TextChoices):
        FILE = "file"
        FOLDER = "folder"

    verb = models.CharField(max_length=32, choices=Verb.choices)
    item_type = models.CharField(max_length=16, choices=ItemType.choices)
    item_id = models.UUIDField(null=True, blank=True, db_index=True)
    item_name = models.CharField(max_length=255, blank=True)
    # Rename and move tombstones: where the item came from and where it went.
    from_name = models.CharField(max_length=255, blank=True)
    to_name = models.CharField(max_length=255, blank=True)
    from_folder = models.ForeignKey(
        ProjectVaultFolder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    to_folder = models.ForeignKey(
        ProjectVaultFolder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # How many items a batch action touched.
    count = models.IntegerField(default=1)
    metadata = models.JSONField(default=dict)

    class Meta:
        verbose_name = "Project Vault Activity"
        verbose_name_plural = "Project Vault Activities"
        db_table = "project_vault_activities"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.verb} {self.item_name}"

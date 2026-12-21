# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The instance-level embedding model registry.

"Search by meaning" needs an embedding model to turn text into vectors. Models
are shared by every workspace on the instance (downloaded once), while the
on/off switch lives per workspace in ``Workspace.ai_settings``. This table is
the registry: one row per model the instance has configured, with its source
(local fastembed or a remote OpenAI-compatible endpoint), its vector
dimensionality, its lifecycle status and how much disk it occupies.

A remote model's API key is encrypted with the instance secret before it is
stored, exactly like ``UserAIProvider``.
"""

from django.db import models

from .base import BaseModel


class EmbeddingModel(BaseModel):
    """One embedding model available to the instance's workspaces."""

    SOURCE_LOCAL = "local"
    SOURCE_REMOTE = "remote"

    SOURCE_CHOICES = (
        (SOURCE_LOCAL, "Local (fastembed)"),
        (SOURCE_REMOTE, "Remote (OpenAI-compatible)"),
    )

    STATUS_NOT_INSTALLED = "not_installed"
    STATUS_DOWNLOADING = "downloading"
    STATUS_READY = "ready"
    STATUS_ERROR = "error"

    STATUS_CHOICES = (
        (STATUS_NOT_INSTALLED, "Not installed"),
        (STATUS_DOWNLOADING, "Downloading"),
        (STATUS_READY, "Ready"),
        (STATUS_ERROR, "Error"),
    )

    # The bundled local model id, e.g. "BAAI/bge-small-en-v1.5". For a remote
    # model this is the model name the endpoint expects.
    name = models.CharField(max_length=255)
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default=SOURCE_LOCAL)
    # Vector dimensionality. Known for the bundled model; discovered (via the
    # test button) for a remote endpoint.
    dims = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_NOT_INSTALLED)
    # Bytes on disk for a local model; 0 for a remote one.
    size_on_disk = models.PositiveBigIntegerField(default=0)
    # Remote endpoint configuration. Empty for a local model.
    base_url = models.CharField(max_length=500, blank=True, default="")
    api_key_encrypted = models.TextField(blank=True, default="")
    # A human-readable error from the last download/test attempt, cleared on
    # success.
    error = models.TextField(blank=True, default="")

    class Meta:
        verbose_name = "Embedding Model"
        verbose_name_plural = "Embedding Models"
        db_table = "embedding_models"
        ordering = ("created_at",)
        constraints = [
            # One live row per model name, so a re-download reuses the row
            # instead of duplicating it.
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_embedding_model_name",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} <{self.source}:{self.status}>"

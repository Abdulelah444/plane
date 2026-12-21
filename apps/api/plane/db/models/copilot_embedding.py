# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Stored embeddings for "search by meaning".

Work items, comments, pages and vault files are indexed into ``copilot_embedding``
rows: each entity is split into overlapping chunks of Markdown (see
``plane.utils.copilot_index``), embedded with the instance's ``EmbeddingModel``,
and stored as a vector. A query embeds its search string the same way and ranks
rows by cosine distance, scoped to the projects the caller can see.

The vector is stored as a JSON array of floats rather than a pgvector column so
the schema never hard-codes a dimensionality: one table serves whatever model the
instance configures — a local 384-dim fastembed model or a remote endpoint of any
width. Rows are compared in Python, keyed by ``model_key`` so vectors from
different models are never mixed.
"""

from django.db import models

from .base import BaseModel


class CopilotEmbedding(BaseModel):
    """One chunk of an entity's text, embedded as a vector.

    Every row is keyed by its entity (``entity_type`` + ``entity_id``) and
    ``chunk_index``, and carries the ``model_key`` the vector was produced with so
    queries only ever compare vectors from one model. Rows are replaced wholesale
    when an entity changes: the same entity id with a new ``text_hash`` means "the
    old chunks are gone, these are the new ones".

    The primary entity types are ``work_item``, ``comment``, ``page`` and
    ``vault_file``. Search-by-meaning is opt-in per workspace, and a project can
    be excluded from indexing entirely (card 52 settings), so the index is a
    projection of live, indexable entities — never the source of truth.
    """

    ENTITY_WORK_ITEM = "work_item"
    ENTITY_COMMENT = "comment"
    ENTITY_PAGE = "page"
    ENTITY_VAULT_FILE = "vault_file"

    ENTITY_CHOICES = (
        (ENTITY_WORK_ITEM, "Work item"),
        (ENTITY_COMMENT, "Comment"),
        (ENTITY_PAGE, "Page"),
        (ENTITY_VAULT_FILE, "Vault file"),
    )

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="copilot_embeddings")
    project = models.ForeignKey(
        "db.Project", on_delete=models.CASCADE, related_name="copilot_embeddings", null=True, blank=True
    )
    entity_type = models.CharField(max_length=16, choices=ENTITY_CHOICES)
    entity_id = models.UUIDField()
    chunk_index = models.PositiveIntegerField(default=0)
    # A hash of the chunk's source text, so an unchanged entity is never
    # re-embedded and a stale row can be dropped without re-reading storage.
    text_hash = models.CharField(max_length=64, blank=True, default="")
    # Which embedding model produced the vector. Distinct vectors (local vs a
    # remote endpoint) must never be compared, so queries filter on this.
    model_key = models.CharField(max_length=255, blank=True, default="")
    # The chunk text is retained so search can render a matched snippet without
    # re-reading the source document (which may since have changed).
    chunk_text = models.TextField(blank=True, default="")
    # The vector, as a JSON list of floats. No dimensionality is baked into the
    # schema — the model_key column tells queries which width they hold and
    # which vectors may be compared against each other.
    embedding = models.JSONField(null=True, blank=True)

    class Meta:
        verbose_name = "Copilot Embedding"
        verbose_name_plural = "Copilot Embeddings"
        db_table = "copilot_embeddings"
        ordering = ("created_at",)
        # At most one chunk per (entity, chunk, model): a re-embed of the same
        # text replaces the row rather than stacking a duplicate.
        constraints = [
            models.UniqueConstraint(
                fields=["entity_type", "entity_id", "chunk_index", "model_key"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_copilot_embedding_chunk",
            )
        ]

    def __str__(self) -> str:
        return f"{self.entity_type}:{self.entity_id}#{self.chunk_index} <{self.model_key}>"

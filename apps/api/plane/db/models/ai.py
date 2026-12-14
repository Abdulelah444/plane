# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.conf import settings
from django.db import models

from .base import BaseModel


class UserAIProvider(BaseModel):
    """An AI provider endpoint configured by a single user.

    Keys are encrypted with the instance secret before they reach the database
    and are never serialized back to the client.
    """

    KIND_OPENAI_COMPATIBLE = "openai-compatible"
    KIND_OPENROUTER = "openrouter"
    KIND_LOCAL = "local"

    KIND_CHOICES = (
        (KIND_OPENAI_COMPATIBLE, "OpenAI compatible"),
        (KIND_OPENROUTER, "OpenRouter"),
        (KIND_LOCAL, "Local"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ai_providers",
    )
    # Reserved for team-wide defaults; the UI does not set this yet.
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="ai_providers",
        null=True,
        blank=True,
    )
    label = models.CharField(max_length=255)
    kind = models.CharField(max_length=32, choices=KIND_CHOICES, default=KIND_OPENAI_COMPATIBLE)
    base_url = models.CharField(max_length=500, default="https://api.openai.com/v1")
    model = models.CharField(max_length=255)
    api_key_encrypted = models.TextField(blank=True)
    # Tasks this provider is pinned to, e.g. ["chat"]. Empty means "only when
    # it is the default".
    task_overrides = models.JSONField(default=list, blank=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        verbose_name = "User AI Provider"
        verbose_name_plural = "User AI Providers"
        db_table = "user_ai_providers"
        ordering = ("-is_default", "created_at")
        constraints = [
            # A soft-deleted row keeps its label, so the constraint is scoped to
            # live rows only: uniqueness would otherwise block re-adding a
            # provider under a name that was deleted before.
            models.UniqueConstraint(
                fields=["user", "label"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_ai_provider_label_per_user",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user_id} <{self.label}: {self.model}>"

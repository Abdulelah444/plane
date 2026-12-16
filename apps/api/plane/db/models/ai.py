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
    # Long tool results (descriptions, vault files) page to fit this cap.
    # Configured per provider instead of a global hard-coded truncation.
    max_result_chars = models.PositiveIntegerField(default=12000)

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


class CopilotSession(BaseModel):
    """A user's copilot conversation in a workspace.

    One active session per (user, workspace). Messages are stored as a flat
    list; the frontend sends a full snapshot after each turn, so the server is
    a dumb store and never has to reconcile appends.
    """

    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_sessions",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_sessions",
    )
    title = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "Copilot Session"
        verbose_name_plural = "Copilot Sessions"
        db_table = "copilot_sessions"
        ordering = ("-updated_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_copilot_session_per_workspace_user",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user_id} <{self.workspace_id}: {self.title or 'untitled'}>"


class CopilotMessage(BaseModel):
    """One user or assistant message in a copilot session."""

    ROLE_USER = "user"
    ROLE_ASSISTANT = "assistant"
    ROLE_CHOICES = ((ROLE_USER, "User"), (ROLE_ASSISTANT, "Assistant"))

    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField(blank=True)
    # Explicit ordering: a snapshot replace recreates every row in one pass, so
    # created_at timestamps alone would not reliably sort.
    sequence = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Copilot Message"
        verbose_name_plural = "Copilot Messages"
        db_table = "copilot_messages"
        ordering = ("sequence", "created_at")

    def __str__(self) -> str:
        return f"{self.session_id} <{self.role}: {self.content[:40]}>"

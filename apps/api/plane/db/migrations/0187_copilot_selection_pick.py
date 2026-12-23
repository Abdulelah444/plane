# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0186_copilotmessage_turn_meta"),
    ]

    operations = [
        migrations.CreateModel(
            name="CopilotSelectionPick",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_index=True, default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Created At")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Last Modified At")),
                ("deleted_at", models.DateTimeField(blank=True, null=True, verbose_name="Deleted At")),
                ("kind", models.CharField(max_length=16)),
                ("text_kind", models.CharField(blank=True, default="", max_length=32)),
                ("section_key", models.CharField(blank=True, default="", max_length=255)),
                (
                    "created_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="%(class)s_created_by",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Created By",
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="%(class)s_updated_by",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Last Modified By",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="copilot_selection_picks",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="copilot_selection_picks",
                        to="db.workspace",
                    ),
                ),
            ],
            options={
                "verbose_name": "Copilot Selection Pick",
                "verbose_name_plural": "Copilot Selection Picks",
                "db_table": "copilot_selection_picks",
                "ordering": ("-created_at",),
                "indexes": [
                    models.Index(fields=["user", "workspace", "text_kind"], name="copick_user_ws_kind_idx"),
                    models.Index(fields=["user", "workspace", "section_key"], name="copick_user_ws_section_idx"),
                ],
            },
        ),
    ]

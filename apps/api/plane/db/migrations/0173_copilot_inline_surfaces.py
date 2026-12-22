# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# The per-surface switches for app-native answers: the work-item card + charts
# (rich results), the Sources list, and Insert into page / Save as page.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0172_copilot_inline_edits_setting"),
    ]

    operations = [
        migrations.AddField(
            model_name="usercopilotsettings",
            name="insert_into_page_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usercopilotsettings",
            name="insert_into_page_workspace_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usercopilotsettings",
            name="rich_results_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usercopilotsettings",
            name="rich_results_workspace_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usercopilotsettings",
            name="sources_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usercopilotsettings",
            name="sources_workspace_enabled",
            field=models.BooleanField(default=True),
        ),
    ]

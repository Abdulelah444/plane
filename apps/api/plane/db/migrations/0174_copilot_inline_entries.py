# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# The per-surface switch for the inline copilot entry points: the Ask-copilot
# headers, the row menus ("Ask copilot about this"), the Power-K command, the
# comment actions (Summarise thread / Draft reply), the create-form suggestions
# and the launcher. Same two-switch shape as the answer surfaces; all default ON.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0173_copilot_inline_surfaces"),
    ]

    operations = [
        migrations.AddField(
            model_name="usercopilotsettings",
            name="inline_entries_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usercopilotsettings",
            name="inline_entries_workspace_enabled",
            field=models.BooleanField(default=True),
        ),
    ]

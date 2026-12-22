# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0185_template_generation_write_mode"),
    ]

    operations = [
        migrations.AddField(
            model_name="copilotmessage",
            name="turn_meta",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('db', '0174_copilot_inline_entries'),
    ]

    operations = [
        migrations.AddField(
            model_name='copilotsession',
            name='custom_title',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='copilotsession',
            name='is_pinned',
            field=models.BooleanField(default=False),
        ),
        migrations.AddIndex(
            model_name='copilotmessage',
            index=models.Index(fields=['session'], name='copilot_msg_session_idx'),
        ),
    ]

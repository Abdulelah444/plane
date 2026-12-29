# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Delete testing page comment threads (with a backup) and drop the legacy kind.

Every thread and discussion created during testing is removed. The rows are
written to a JSONL backup first (plane.utils.migration_backup) so nothing is
lost without a trace. Then the legacy "general" kind (anchor_kind NULL) is
removed: a legacy row with a range's or a spot's own data is given its real
kind, and an unanchored general thread has no marker to keep and no kind any
more, so it is backed up and deleted. A check constraint makes "range or spot"
the only value a thread can carry from now on.
"""

import logging

from django.db import migrations, models
from django.db.models import Q

from plane.utils.migration_backup import RowBackup

logger = logging.getLogger(__name__)

BACKUP_NAME = "0194_pagecomment_thread_deletion"


def _row_fields(obj):
    return {field.name: getattr(obj, field.name) for field in obj._meta.fields}


def delete_testing_threads(apps, schema_editor):
    """Back up and delete every page comment, then drop the legacy kind."""
    PageComment = apps.get_model("db", "PageComment")
    manager = PageComment._base_manager

    # 1. Back up and delete every page comment row (the testing data).
    backup = RowBackup(BACKUP_NAME, "PageComment")
    rows = list(manager.all().order_by("created_at"))
    for obj in rows:
        backup.write(obj.pk, _row_fields(obj))
    backup.close()
    if rows:
        logger.info("0194: deleted %s page comments (backup %s)", len(rows), backup.path)
        manager.filter(pk__in=[obj.pk for obj in rows]).delete()

    # 2. Remove the legacy general kind for anything left: give a row with
    # range/spot data its real kind, and drop an unanchored general thread.
    legacy = manager.filter(Q(anchor_kind__isnull=True) | ~Q(anchor_kind__in=["range", "spot"]))
    legacy_backup = RowBackup(BACKUP_NAME + "_legacy", "PageComment")
    for obj in legacy.order_by("created_at"):
        legacy_backup.write(obj.pk, _row_fields(obj))
        if obj.quoted_text:
            obj.anchor_kind = "range"
            obj.save(update_fields=["anchor_kind"])
        elif obj.anchor_prefix or obj.anchor_suffix:
            obj.anchor_kind = "spot"
            obj.save(update_fields=["anchor_kind"])
        else:
            obj.delete()
    legacy_backup.close()


def reverse_migrate(apps, schema_editor):
    # The backup files hold the deleted rows; nothing to restore here.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0193_pagecomment_edited_at"),
    ]

    operations = [
        migrations.RunPython(delete_testing_threads, reverse_migrate),
        migrations.AlterField(
            model_name="pagecomment",
            name="anchor_kind",
            field=models.CharField(max_length=16),
        ),
        migrations.AddField(
            model_name="pagecomment",
            name="idempotency_key",
            field=models.CharField(blank=True, max_length=128, null=True),
        ),
        migrations.AddConstraint(
            model_name="pagecomment",
            constraint=models.UniqueConstraint(
                condition=Q(deleted_at__isnull=True, idempotency_key__isnull=False),
                fields=("page", "idempotency_key"),
                name="page_comment_unique_idempotency_key_per_page",
            ),
        ),
        migrations.AddConstraint(
            model_name="pagecomment",
            constraint=models.CheckConstraint(
                condition=Q(anchor_kind__in=["range", "spot"]),
                name="page_comment_anchor_kind_range_or_spot",
            ),
        ),
    ]

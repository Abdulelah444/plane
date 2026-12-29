# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Strip legacy ``data-hint`` attributes from work items, pages, drafts, comments.

The old template system stored the section's AI prompt in a ``data-hint``
attribute on a paragraph. Prompts must never live in the document. This strips
the attribute wherever it is present; it deliberately does NOT rewrite the
surrounding content (a document already damaged by a broken attribute is left
otherwise untouched).

Iterates with ``Model._base_manager`` (not ``.objects``): soft-delete managers
are not serialised into migration state and ``Issue.objects`` raises
``AttributeError``. ``_base_manager`` is always present and includes soft-deleted
and archived rows. Rows are processed in chunks with ``bulk_update``; a row that
fails is logged and skipped, never raised.
"""

import logging
import re

from django.db import migrations

from plane.utils.migration_backup import RowBackup

logger = logging.getLogger(__name__)

DATA_HINT_RE = re.compile(r'\sdata-hint="[^"]*"', re.I)

BATCH_SIZE = 500

# (model name, field name)
TARGETS = (
    ("Issue", "description_html"),
    ("Page", "description_html"),
    ("DraftIssue", "description_html"),
    ("IssueComment", "comment_html"),
)


def strip_data_hint(value):
    if not isinstance(value, str):
        return value
    return DATA_HINT_RE.sub("", value)


def forwards(apps, schema_editor):
    for model_name, field in TARGETS:
        model = apps.get_model("db", model_name)
        manager = model._base_manager
        batch = []
        # Back up each row's old value before bulk_update touches it.
        backup = RowBackup("0135_strip_data_hint", model_name)

        def flush(batch, backup=backup):
            for obj in batch:
                backup.write(obj.pk, {field: getattr(obj, field, None)})
            manager.bulk_update(batch, [field])

        queryset = manager.exclude(**{f"{field}__isnull": True}).exclude(**{f"{field}": ""})
        for obj in queryset.iterator(chunk_size=BATCH_SIZE):
            value = getattr(obj, field, None)
            if not value or 'data-hint="' not in value:
                continue
            try:
                stripped = strip_data_hint(value)
            except Exception as exc:  # a malformed row is logged and skipped
                logger.warning("0135: skipping %s pk=%s: %s", model_name, obj.pk, exc)
                continue
            if stripped == value:
                continue
            setattr(obj, field, stripped)
            batch.append(obj)
            if len(batch) >= BATCH_SIZE:
                flush(batch)
                batch = []

        if batch:
            flush(batch)
        backup.close()


def reverse_migrate(apps, schema_editor):
    # The hint (a prompt) is exactly what must not come back.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0134_backfill_template_section_keys"),
    ]

    operations = [
        migrations.RunPython(forwards, reverse_migrate),
    ]

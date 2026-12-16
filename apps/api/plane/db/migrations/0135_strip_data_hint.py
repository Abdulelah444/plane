# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Strip legacy ``data-hint`` attributes from work items and pages.

The old template system stored the section's AI prompt in a ``data-hint``
attribute on a paragraph. Prompts must never live in the document. This strips
the attribute wherever it is present; it deliberately does NOT rewrite the
surrounding content (a document already damaged by a broken attribute is left
otherwise untouched).

Uses raw SQL rather than ORM managers: the soft-delete managers on ``Issue``
(``issue_objects``) and ``Page`` are not serialised into migration state, so
``Issue.objects`` raises ``AttributeError`` inside a migration.
"""

import re

from django.db import migrations

DATA_HINT_RE = re.compile(r'\sdata-hint="[^"]*"', re.I)


def strip_data_hint(value):
    if not isinstance(value, str):
        return value
    return DATA_HINT_RE.sub("", value)


def forwards(apps, schema_editor):
    connection = schema_editor.connection
    for table in ("issues", "pages"):
        with connection.cursor() as cursor:
            cursor.execute(
                f'SELECT id, description_html FROM "{table}" '
                "WHERE description_html IS NOT NULL AND description_html <> ''"
            )
            updates = [(row[0], strip_data_hint(row[1])) for row in cursor.fetchall()]
            for pk, stripped in updates:
                with connection.cursor() as write_cursor:
                    write_cursor.execute(
                        f'UPDATE "{table}" SET description_html = %s WHERE id = %s',
                        [stripped, pk],
                    )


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

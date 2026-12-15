# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Strip legacy ``data-hint`` attributes from work items and pages.

The old template system stored the section's AI prompt in a ``data-hint``
attribute on a paragraph. Prompts must never live in the document. This strips
the attribute wherever it is present; it deliberately does NOT rewrite the
surrounding content (a document already damaged by a broken attribute is left
otherwise untouched — see the template-classification fix).
"""

import re

from django.db import migrations

DATA_HINT_RE = re.compile(r'\sdata-hint="[^"]*"', re.I)


def strip_data_hint(value):
    if not isinstance(value, str):
        return value
    return DATA_HINT_RE.sub("", value)


def forwards(apps, schema_editor):
    Issue = apps.get_model("db", "Issue")
    Page = apps.get_model("db", "Page")

    for issue in Issue.objects.exclude(description_html=None).exclude(description_html="").iterator():
        stripped = strip_data_hint(issue.description_html)
        if stripped != issue.description_html:
            Issue.objects.filter(pk=issue.pk).update(description_html=stripped)

    for page in Page.objects.exclude(description_html=None).exclude(description_html="").iterator():
        stripped = strip_data_hint(page.description_html)
        if stripped != page.description_html:
            Page.objects.filter(pk=page.pk).update(description_html=stripped)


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

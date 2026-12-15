# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Backfill stable ``key`` slugs for existing template sections."""

from django.db import migrations


def _slugify(heading):
    import re

    value = re.sub(r"[^\w]+", "-", str(heading).lower()).strip("-_")
    return value[:60] or "section"


def backfill_section_keys(apps, schema_editor):
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")

    for template in ProjectTemplate.objects.all().iterator():
        seen = set()
        for section in ProjectTemplateSection.objects.filter(template_id=template.id).order_by("order", "created_at"):
            if section.key:
                seen.add(section.key)
                continue
            base = _slugify(section.heading)
            key = base
            index = 2
            while key in seen:
                key = f"{base}-{index}"
                index += 1
            section.key = key
            seen.add(key)
            ProjectTemplateSection.objects.filter(pk=section.pk).update(key=key)


def reverse_migrate(apps, schema_editor):
    # Keys are only additive; nothing to undo.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0133_template_fields_extension"),
    ]

    operations = [
        migrations.RunPython(backfill_section_keys, reverse_migrate),
    ]

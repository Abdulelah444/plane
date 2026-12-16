# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Move the section-key uniqueness constraint after the key backfill.

0133 shipped the unique (template, key) constraint in the same migration that
added the column, so on a database with an existing multi-section template the
constraint could be created before 0134 filled the (then empty) keys. This
migration, applied after the backfill, drops the early constraint, re-runs the
backfill idempotently (deduplicating keys with a suffix) so any database that
skipped 0134 converges, then re-adds the constraint when keys are guaranteed
unique and non-empty.

Works from both states:
- 0133 applied (constraint exists, keys maybe still empty) -> drop, fill, re-add.
- 0133 not yet applied (fresh) -> 0133 adds the early constraint on empty keys,
  0134 fills them, and this migration drops/refills/re-adds (harmless).
"""

import re

from django.db import migrations, models


def _slugify(heading):
    value = re.sub(r"[^\w]+", "-", str(heading).lower()).strip("-_")
    return value[:60] or "section"


def backfill_section_keys(apps, schema_editor):
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")

    for template in ProjectTemplate.objects.iterator():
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
            seen.add(key)
            ProjectTemplateSection.objects.filter(pk=section.pk).update(key=key)


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0136_template_section_consistency"),
    ]

    operations = [
        # Drop the early constraint (created in 0133).
        migrations.RemoveConstraint(
            model_name="projecttemplatesection",
            name="uniq_live_template_section_key",
        ),
        # Refill any keys that 0134 left empty (idempotent, suffix-deduplicated).
        migrations.RunPython(backfill_section_keys, migrations.RunPython.noop),
        # Re-add the constraint on guaranteed-unique, non-empty keys.
        migrations.AddConstraint(
            model_name="projecttemplatesection",
            constraint=models.UniqueConstraint(
                condition=models.Q(("deleted_at__isnull", True), models.Q(("key", ""), _negated=True)),
                fields=("template", "key"),
                name="uniq_live_template_section_key",
            ),
        ),
    ]

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Turn each template section's prose ``coverage`` into structured rules.

The sentences were shipped but never run. This maps the known shapes to real
rules so existing templates gain working flags with no re-import; anything not
recognised becomes an ``unknown`` rule, which is reported as "not checked" rather
than silently looking enforced.
"""

from django.db import migrations


def forwards(apps, schema_editor):
    import importlib

    module = importlib.import_module("plane.utils.template_rule_migration")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")

    for section in ProjectTemplateSection._base_manager.all().iterator():
        existing = section.rules or []
        if existing:
            continue
        sentences = section.coverage or []
        if not isinstance(sentences, list):
            continue
        # The template's own section keys, so "each request" resolves to the
        # section actually called "requests".
        known = list(
            ProjectTemplateSection._base_manager.filter(template_id=section.template_id).values_list(
                "key", flat=True
            )
        )
        rules = [
            module.sentence_to_rule(str(sentence), known)
            for sentence in sentences
            if str(sentence).strip()
        ]
        if rules:
            ProjectTemplateSection._base_manager.filter(pk=section.pk).update(rules=rules)


def reverse(apps, schema_editor):
    # Keep the prose; the structured rules are additive.
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")
    ProjectTemplateSection._base_manager.update(rules=[])


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0139_template_section_rules"),
    ]

    operations = [
        migrations.RunPython(forwards, reverse),
    ]

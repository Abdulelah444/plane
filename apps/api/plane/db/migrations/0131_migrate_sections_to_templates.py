# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Migrate the legacy Project.ai_settings.sections into a Default template.

Reads ai_settings.sections and creates one "Default" task template per project.
It never modifies or clears ai_settings.sections (left intact deliberately), and
its reverse is a no-op, so rolling back this migration loses nothing. Rollback
of 0130, the schema migration, DOES drop the template tables and any templates
created after it was applied.
"""

from django.db import migrations


def migrate_sections_to_templates(apps, schema_editor):
    Project = apps.get_model("db", "Project")
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")

    # Historical migration models carry only the default `objects` manager —
    # SoftDeleteModel.all_objects is not serialised into migration state.
    for project in Project.objects.iterator():
        settings = project.ai_settings or {}
        sections = settings.get("sections") or []
        if not isinstance(sections, list) or not sections:
            continue

        template = ProjectTemplate.objects.create(
            project=project,
            workspace=project.workspace,
            name="Default",
            kind="task",
            is_default=True,
            sort_order=0,
        )
        for order, section in enumerate(sections):
            if not isinstance(section, dict):
                continue
            heading = section.get("name") or section.get("key") or f"Section {order + 1}"
            prompt = section.get("prompt") or ""
            ProjectTemplateSection.objects.create(
                template=template,
                heading=heading,
                prompt=prompt,
                order=order,
            )


def reverse_migrate(apps, schema_editor):
    # Converting back would lose the template model; leave the templates.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0130_project_templates"),
    ]

    operations = [
        migrations.RunPython(migrate_sections_to_templates, reverse_migrate),
    ]

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Migrate the legacy Project.ai_settings.sections into a Default template."""

from django.db import migrations


def migrate_sections_to_templates(apps, schema_editor):
    Project = apps.get_model("db", "Project")
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")

    for project in Project.all_objects.iterator():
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

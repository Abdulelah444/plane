# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Split page-scoped sections out of the task template into a page template.

0131 created a single "Default" task template from ALL legacy sections,
ignoring the section `target`. This migration re-reads ai_settings.sections
(still intact — 0131 never modified it), separates them by target, and rebuilds
the "Default" task and page templates accordingly. It is idempotent: re-running
produces the same result from the untouched ai_settings.

Reversing 0130 (the schema migration) still drops the template tables and any
template created after it was applied; ai_settings.sections survives.
"""

from django.db import migrations


def _sections_by_target(settings):
    sections = (settings or {}).get("sections") or []
    if not isinstance(sections, list):
        return [], []
    task, page = [], []
    for section in sections:
        if not isinstance(section, dict):
            task.append(section)
            continue
        (page if section.get("target") == "page" else task).append(section)
    return task, page


def _section_pairs(sections):
    """Return (heading, prompt) pairs, skipping non-dict entries."""
    pairs = []
    for section in sections:
        if not isinstance(section, dict):
            continue
        heading = section.get("name") or section.get("key") or f"Section {len(pairs) + 1}"
        pairs.append((heading, section.get("prompt") or ""))
    return pairs


def split_page_templates(apps, schema_editor):
    Project = apps.get_model("db", "Project")
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")

    # Historical migration models carry only the default `objects` manager —
    # SoftDeleteModel.all_objects is not serialised into migration state.
    for project in Project.objects.iterator():
        task_sections, page_sections = _sections_by_target(project.ai_settings)

        # Rebuild the task template from task-scoped sections only (0131 had
        # wrongly annexed the page sections). Only touch the "Default" one.
        if task_sections:
            template = ProjectTemplate.objects.filter(
                project=project, kind="task", name="Default", is_default=True
            ).first() or ProjectTemplate.objects.create(
                project=project,
                workspace=project.workspace,
                name="Default",
                kind="task",
                is_default=True,
                sort_order=0,
            )
            ProjectTemplateSection.objects.filter(template=template).delete()
            ProjectTemplateSection.objects.bulk_create(
                [
                    ProjectTemplateSection(template=template, heading=heading, prompt=prompt, order=order)
                    for order, (heading, prompt) in enumerate(_section_pairs(task_sections))
                ]
            )

        # Page-scoped sections become a "Default" page template.
        if page_sections:
            template = ProjectTemplate.objects.filter(
                project=project, kind="page", name="Default", is_default=True
            ).first() or ProjectTemplate.objects.create(
                project=project,
                workspace=project.workspace,
                name="Default",
                kind="page",
                is_default=True,
                sort_order=0,
            )
            ProjectTemplateSection.objects.filter(template=template).delete()
            ProjectTemplateSection.objects.bulk_create(
                [
                    ProjectTemplateSection(template=template, heading=heading, prompt=prompt, order=order)
                    for order, (heading, prompt) in enumerate(_section_pairs(page_sections))
                ]
            )


def reverse_migrate(apps, schema_editor):
    # The legacy ai_settings.sections remains the source of truth; reversing this
    # separation does nothing beyond leaving the (already-rebuilt) templates.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0131_migrate_sections_to_templates"),
    ]

    operations = [
        migrations.RunPython(split_page_templates, reverse_migrate),
    ]

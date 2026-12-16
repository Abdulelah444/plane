# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Import a template JSON file into a project.

The same file format the Templates settings screen accepts, usable from the
shell for seeds and tests:

    uv run python manage.py import_template --project <uuid> --file templates/module-design-document.json

Sections keep their ``key``, ``blocks``, ``source`` and ``coverage``, so a
template imported this way generates typed blocks rather than free text.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from plane.app.serializers import ProjectTemplateSerializer
from plane.db.models import Project, ProjectTemplate


class Command(BaseCommand):
    help = "Import a template from a JSON file into a project."

    def add_arguments(self, parser):
        parser.add_argument("--project", required=True, help="Project UUID")
        parser.add_argument("--file", required=True, help="Path to the template JSON file")
        parser.add_argument("--replace", action="store_true", help="Delete a live template of the same name first")

    def handle(self, *args, **options):
        project = Project.objects.filter(pk=options["project"]).first()
        if project is None:
            raise CommandError(f"No project with id {options['project']}")

        path = Path(options["file"])
        if not path.exists():
            raise CommandError(f"No such file: {path}")

        import json

        payload = json.loads(path.read_text(encoding="utf-8"))

        if options["replace"]:
            existing = ProjectTemplate.objects.filter(project=project,
                name=payload.get("name", ""), deleted_at__isnull=True
            )
            count = existing.count()
            existing.delete()
            if count:
                self.stdout.write(f"Replaced {count} existing template(s) named {payload.get('name')!r}")

        serializer = ProjectTemplateSerializer(data=payload, context={"project": project})
        if not serializer.is_valid():
            raise CommandError(f"Invalid template: {dict(serializer.errors)}")

        template = serializer.save()
        typed = sum(1 for section in template.sections.all() if section.blocks)
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {template.name!r}: {template.sections.count()} sections, {typed} with typed blocks"
            )
        )

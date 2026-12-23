# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Idempotent local seed for QA: a workspace, project, vault and a template.

Creates one user, one workspace, one project, a small vault tree (folders +
.md/.html/.csv/.json/.pdf rows) and the shipped "Module design document"
template. Safe to re-run: it skips anything that already exists.

The vault *rows* are seeded; the byte content lives in the object store (MinIO),
which is not part of this command.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from plane.app.serializers import ProjectTemplateSerializer
from plane.db.models import (
    FileAsset,
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectVaultFile,
    ProjectVaultFolder,
    User,
    Workspace,
    WorkspaceMember,
)


class Command(BaseCommand):
    help = "Seed local QA data: workspace, project, vault, template."

    def handle(self, *args, **options):
        user, _ = User.objects.get_or_create(
            email="qa@example.com",
            defaults={"username": "qa", "first_name": "QA", "last_name": "User"},
        )

        workspace, _ = Workspace.objects.get_or_create(
            slug="qa-workspace",
            defaults={"name": "QA Workspace", "owner": user},
        )
        WorkspaceMember.objects.get_or_create(workspace=workspace, member=user, defaults={"role": 20})

        project, _ = Project.objects.get_or_create(
            workspace=workspace,
            identifier="QA",
            defaults={"name": "QA Project"},
        )
        ProjectMember.objects.get_or_create(
            workspace=workspace, project=project, member=user, defaults={"role": 20, "is_active": True}
        )

        folders = {}
        specs = ProjectVaultFolder.objects.filter(
            project=project, workspace=workspace, name="Specs", deleted_at__isnull=True
        ).first() or ProjectVaultFolder.objects.create(project=project, workspace=workspace, name="Specs")
        folders["Specs"] = specs
        folders["Specs/Designs"] = ProjectVaultFolder.objects.filter(
            project=project, workspace=workspace, name="Designs", parent=specs, deleted_at__isnull=True
        ).first() or ProjectVaultFolder.objects.create(
            project=project, workspace=workspace, name="Designs", parent=specs
        )

        for filename, kind in [
            ("README.md", "text/markdown"),
            ("index.html", "text/html"),
            ("data.csv", "text/csv"),
            ("config.json", "application/json"),
            ("report.pdf", "application/pdf"),
        ]:
            if ProjectVaultFile.objects.filter(
                project=project, workspace=workspace, folder=specs, name=filename, deleted_at__isnull=True
            ).exists():
                continue
            asset = FileAsset.objects.create(
                attributes={"name": filename, "type": kind, "size": 0},
                asset=f"qa/{filename}",
                size=0,
                user=user,
                created_by=user,
                entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
                project=project,
                workspace=workspace,
                is_uploaded=True,
            )
            ProjectVaultFile.objects.create(
                project=project, workspace=workspace, asset=asset, folder=specs, name=filename
            )

        if not ProjectTemplate.objects.filter(
            project=project, workspace=workspace, name="Module design document", deleted_at__isnull=True
        ).exists():
            # Import the shipped template verbatim: headings AND the typed blocks,
            # prompts, placeholders and coverage. A heading-only seed made every
            # section "free text", so generation returned model JSON as prose.
            # The shipped starter lives with the web app that creates templates from it.
            seed_file = (
                Path(settings.BASE_DIR).parent.parent.parent
                / "apps/web/components/project/templates/starters/module-design-document.json"
            )
            payload = json.loads(seed_file.read_text(encoding="utf-8"))
            payload["is_default"] = True
            serializer = ProjectTemplateSerializer(data=payload, context={"project": project})
            if not serializer.is_valid():
                raise CommandError(f"Shipped template is invalid: {dict(serializer.errors)}")
            template = serializer.save()
            typed = sum(1 for section in template.sections.all() if section.blocks)
            self.stdout.write(f"  template sections with typed blocks: {typed}/10")

        self.stdout.write(
            self.style.SUCCESS(
                "Seeded: workspace=qa-workspace project=QA template='Module design document' vault=5 files"
            )
        )

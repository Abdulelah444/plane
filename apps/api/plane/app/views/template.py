# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import ProjectTemplateSerializer
from plane.db.models import Project, ProjectTemplate

from .base import BaseAPIView


class ProjectTemplateEndpoint(BaseAPIView):
    """CRUD for a project's document templates."""

    def _project(self, slug, project_id):
        return Project.objects.filter(pk=project_id, workspace__slug=slug).first()

    def _template(self, project, template_id):
        return ProjectTemplate.objects.filter(
            pk=template_id, project=project, deleted_at__isnull=True
        ).first()

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id, template_id=None):
        project = self._project(slug, project_id)
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        queryset = ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True).prefetch_related("sections")
        kind = request.query_params.get("kind")
        if kind in ("task", "page"):
            queryset = queryset.filter(kind=kind)

        if template_id:
            template = queryset.filter(pk=template_id).first()
            if not template:
                return Response({"error": "Template not found"}, status=status.HTTP_404_NOT_FOUND)
            return Response(ProjectTemplateSerializer(template).data, status=status.HTTP_200_OK)

        return Response(ProjectTemplateSerializer(queryset, many=True).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        project = self._project(slug, project_id)
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = ProjectTemplateSerializer(
            data=request.data, context={"request": request, "project": project}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def patch(self, request, slug, project_id, template_id):
        project = self._project(slug, project_id)
        template = self._template(project, template_id) if project else None
        if not template:
            return Response({"error": "Template not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = ProjectTemplateSerializer(
            template, data=request.data, partial=True, context={"request": request, "project": project}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id, template_id):
        project = self._project(slug, project_id)
        template = self._template(project, template_id) if project else None
        if not template:
            return Response({"error": "Template not found"}, status=status.HTTP_404_NOT_FOUND)

        template.deleted_at = timezone.now()
        template.is_default = False
        template.save(update_fields=["deleted_at", "is_default", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectTemplateDuplicateEndpoint(BaseAPIView):
    """Duplicate a template (with a fresh name, never the default)."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id):
        from plane.utils.copilot_template_admin import duplicate_template

        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        template = (
            ProjectTemplate.objects.filter(pk=template_id, project=project, deleted_at__isnull=True)
            .prefetch_related("sections")
            .first()
            if project
            else None
        )
        if not template:
            return Response({"error": "Template not found"}, status=status.HTTP_404_NOT_FOUND)

        # The shared copier copies every section field (key, blocks, source,
        # collector, rules, placeholder) and the template's description and
        # rules, and picks a free name so a second copy never collides.
        copy = duplicate_template(template, request.user)
        if "error" in copy:
            return Response({"error": copy["error"]}, status=status.HTTP_400_BAD_REQUEST)
        copied = ProjectTemplate.objects.get(pk=copy["id"])
        return Response(ProjectTemplateSerializer(copied).data, status=status.HTTP_201_CREATED)




class ProjectTemplateGenerateEndpoint(BaseAPIView):
    """Fill a template's sections from a pasted/uploaded document.

    Runs the typed pipeline: sections are generated in template order, each
    receiving the rules and the structured data of the sections before it, and a
    section that declares ``blocks`` is rendered by our own renderer (real
    tables, task lists, cards) — never from model-written Markdown. A section
    with no blocks ("free text") still accepts Markdown, converted to HTML.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id):
        from plane.utils.ai_provider import AIProviderError, resolve_provider
        from plane.utils.template_generation import generate_document

        template = (
            ProjectTemplate.objects.filter(
                pk=template_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
            )
            .prefetch_related("sections")
            .first()
        )
        if template is None:
            return Response({"error": "Template not found"}, status=status.HTTP_404_NOT_FOUND)

        source = request.data.get("source")
        if not isinstance(source, str) or not source.strip():
            return Response({"error": "A source document is required"}, status=status.HTTP_400_BAD_REQUEST)

        if not template.sections.exists():
            return Response({"error": "This template has no sections"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            provider = resolve_provider(request.user, task="sections")
            result = generate_document(provider, template, source)
        except AIProviderError as e:
            return Response({"error": str(e), "code": getattr(e, "code", None)}, status=status.HTTP_400_BAD_REQUEST)

        sections = []
        for section in template.sections.all():
            outcome = result["sections"].get(section.key) or {}
            sections.append(
                {
                    "heading": section.heading,
                    "key": section.key,
                    "markdown": outcome.get("markdown") or "",
                    "html": outcome.get("html") or "",
                    "error": outcome.get("error"),
                }
            )

        return Response(
            {
                "sections": sections,
                "checks": result.get("checks") or [],
                "open_items": result.get("open_items") or [],
                "source_truncated": result.get("source_truncated", False),
                "model": provider.model,
                "provider": getattr(provider, "label", None) or provider.model,
            }
        )

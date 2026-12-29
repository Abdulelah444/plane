# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import uuid as uuid_lib

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from plane.app.permissions import allow_permission, ROLE
from plane.app.serializers import PageDetailSerializer
from plane.db.models import Module, Page, Project, ProjectPage
from plane.utils import copilot_template
from .. import BaseAPIView


class ModulePageEndpoint(BaseAPIView):
    """The one project page a module owns (its workspace page).

    POST ``{}`` creates a public page named after the module; ``{"page_id"}``
    links an existing page of the same project; ``{"template_id"}`` creates the
    page from a page template and links it. DELETE unlinks only.
    """

    def _module(self, slug, project_id, module_id):
        return Module.objects.filter(
            workspace__slug=slug, project_id=project_id, id=module_id
        ).first()

    def _page_payload(self, page):
        return PageDetailSerializer(page).data

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, module_id):
        module = self._module(slug, project_id, module_id)
        if module is None:
            return Response({"error": "Module not found"}, status=status.HTTP_404_NOT_FOUND)

        # Refuse when a live page is already linked. A soft-deleted or archived
        # page does not count; the module simply gets a new page.
        if module.page_id and module.page and module.page.deleted_at is None and module.page.archived_at is None:
            return Response(
                {"error": "Module already has a page. Unlink it first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        project = Project.objects.get(pk=project_id)
        data = request.data if isinstance(request.data, dict) else {}

        page_id = data.get("page_id")
        template_id = data.get("template_id")

        if page_id is not None and template_id is not None:
            return Response(
                {"error": "Provide either page_id or template_id, not both."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if template_id is not None:
            page, error = self._create_from_template(request, slug, project, module, template_id)
            if error is not None:
                return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        elif page_id is not None:
            try:
                page_uuid = uuid_lib.UUID(str(page_id))
            except (TypeError, ValueError):
                return Response({"error": "Invalid page_id."}, status=status.HTTP_400_BAD_REQUEST)
            page = (
                Page.objects.filter(
                    pk=page_uuid,
                    workspace=project.workspace,
                    projects=project,
                    deleted_at__isnull=True,
                    archived_at__isnull=True,
                )
                .distinct()
                .first()
            )
            if page is None:
                return Response(
                    {"error": "Page not found in this project or it is deleted/archived."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            page = self._create_blank_page(request, project, module)

        module.page = page
        module.save(update_fields=["page", "updated_at"])
        return Response(self._page_payload(page), status=status.HTTP_201_CREATED)

    def _create_blank_page(self, request, project, module):
        page = Page.objects.create(
            workspace=project.workspace,
            name=module.name or "Untitled",
            description_html="<p></p>",
            access=Page.PUBLIC_ACCESS,
            owned_by=request.user,
            created_by=request.user,
            updated_by=request.user,
        )
        ProjectPage.objects.create(
            project=project,
            page=page,
            workspace=project.workspace,
            created_by=request.user,
            updated_by=request.user,
        )
        return page

    def _create_from_template(self, request, slug, project, module, template_id):
        result = copilot_template.apply_template(
            request.user,
            slug,
            project,
            {"target_kind": "page", "template_id": template_id, "name": module.name},
        )
        if result.get("error"):
            return None, result["error"]
        page = Page.objects.filter(pk=result.get("id"), workspace=project.workspace).first()
        if page is None:
            return None, "The page template did not create a page."
        return page, None

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id, module_id):
        module = self._module(slug, project_id, module_id)
        if module is None:
            return Response({"error": "Module not found"}, status=status.HTTP_404_NOT_FOUND)
        module.page = None
        module.save(update_fields=["page", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)

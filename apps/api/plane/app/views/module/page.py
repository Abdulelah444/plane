# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from plane.app.permissions import allow_permission, ROLE
from plane.app.serializers import PageDetailSerializer
from plane.db.models import Module, Project
from plane.utils import module_page
from .. import BaseAPIView


class ModulePageEndpoint(BaseAPIView):
    """The one project page a module owns (its workspace page).

    POST ``{}`` creates a public page named after the module; ``{"page_id"}``
    links an existing page of the same project; ``{"template_id"}`` creates the
    page from a page template and links it. DELETE unlinks only.
    """

    def _module(self, slug, project_id, module_id):
        return Module.objects.filter(workspace__slug=slug, project_id=project_id, id=module_id).first()

    def _page_payload(self, page):
        return PageDetailSerializer(page).data

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, module_id):
        module = self._module(slug, project_id, module_id)
        if module is None:
            return Response({"error": "Module not found"}, status=status.HTTP_404_NOT_FOUND)

        # Refuse when a live page is already linked. A soft-deleted or archived
        # page does not count; the module simply gets a new page.
        if error := module_page.already_linked_error(module):
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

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
            page, error = module_page.create_page_from_template(
                request.user, slug, project, template_id, name=module.name
            )
            if error is not None:
                return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        elif page_id is not None:
            page, error = module_page.find_project_page(project, page_id)
            if error is not None:
                return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        else:
            page = module_page.create_blank_page(request.user, project, name=module.name or "Untitled")

        module_page.link_page(module, page)
        return Response(self._page_payload(page), status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id, module_id):
        module = self._module(slug, project_id, module_id)
        if module is None:
            return Response({"error": "Module not found"}, status=status.HTTP_404_NOT_FOUND)
        module_page.unlink_page(module)
        return Response(status=status.HTTP_204_NO_CONTENT)

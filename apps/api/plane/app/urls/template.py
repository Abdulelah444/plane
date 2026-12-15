# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views import ProjectTemplateDuplicateEndpoint, ProjectTemplateEndpoint, ProjectTemplateGenerateEndpoint

urlpatterns = [
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/",
        ProjectTemplateEndpoint.as_view(),
        name="project-templates",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/",
        ProjectTemplateEndpoint.as_view(),
        name="project-template",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generate/",
        ProjectTemplateGenerateEndpoint.as_view(),
        name="project-template-generate",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/duplicate/",
        ProjectTemplateDuplicateEndpoint.as_view(),
        name="project-template-duplicate",
    ),
]

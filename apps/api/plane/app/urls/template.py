# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views import ProjectTemplateDuplicateEndpoint, ProjectTemplateEndpoint, ProjectTemplateGenerateEndpoint
from plane.app.views.template_generation import (
    TemplateGenerationDependantsRegenerateEndpoint,
    TemplateGenerationEndpoint,
    TemplateGenerationFlagDismissEndpoint,
    TemplateGenerationListEndpoint,
    TemplateGenerationResolveEndpoint,
    TemplateGenerationSectionRegenerateEndpoint,
    TemplateGenerationStopEndpoint,
    TemplateGenerationStreamEndpoint,
    TemplateGenerationTargetListEndpoint,
)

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
    # The old blocking generate path. It now runs the same typed pipeline in one
    # request, kept only so an older client keeps working; the create modal and
    # the work item page use the job endpoints below.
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
    # Generation jobs.
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/",
        TemplateGenerationEndpoint.as_view(),
        name="template-generations",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/list/",
        TemplateGenerationListEndpoint.as_view(),
        name="template-generation-list",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/generations/",
        TemplateGenerationTargetListEndpoint.as_view(),
        name="template-generation-target-list",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/",
        TemplateGenerationEndpoint.as_view(),
        name="template-generation",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/resolve/",
        TemplateGenerationResolveEndpoint.as_view(),
        name="template-generation-resolve",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/stream/",
        TemplateGenerationStreamEndpoint.as_view(),
        name="template-generation-stream",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/stop/",
        TemplateGenerationStopEndpoint.as_view(),
        name="template-generation-stop",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/sections/<str:key>/regenerate/",
        TemplateGenerationSectionRegenerateEndpoint.as_view(),
        name="template-generation-section-regenerate",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/sections/<str:key>/regenerate-dependants/",
        TemplateGenerationDependantsRegenerateEndpoint.as_view(),
        name="template-generation-dependants-regenerate",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/templates/<uuid:template_id>/generations/<uuid:generation_id>/flags/",
        TemplateGenerationFlagDismissEndpoint.as_view(),
        name="template-generation-flags",
    ),
]

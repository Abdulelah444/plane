# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views import (
    ProjectVaultDownloadEndpoint,
    ProjectVaultFileEndpoint,
    ProjectVaultFolderEndpoint,
    ProjectVaultUploadEndpoint,
    ProjectVaultContentEndpoint,
)

urlpatterns = [
    # Folders
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/folders/",
        ProjectVaultFolderEndpoint.as_view(),
        name="project-vault-folders",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/folders/<uuid:folder_id>/",
        ProjectVaultFolderEndpoint.as_view(),
        name="project-vault-folder",
    ),
    # Files
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/",
        ProjectVaultFileEndpoint.as_view(),
        name="project-vault-files",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/<uuid:file_id>/",
        ProjectVaultFileEndpoint.as_view(),
        name="project-vault-file",
    ),
    # Text content for client-side preview (HTML/Markdown/JSON/CSV/code)
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/<uuid:file_id>/content/",
        ProjectVaultContentEndpoint.as_view(),
        name="project-vault-file-content",
    ),
    # Upload handshake: request a presigned POST, then confirm completion
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/upload/",
        ProjectVaultUploadEndpoint.as_view(),
        name="project-vault-upload",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/download/<uuid:asset_id>/",
        ProjectVaultDownloadEndpoint.as_view(),
        name="project-vault-download",
    ),
]

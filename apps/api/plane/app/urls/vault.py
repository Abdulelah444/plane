# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views import (
    ProjectVaultActivityEndpoint,
    ProjectVaultBatchEndpoint,
    ProjectVaultContentEndpoint,
    ProjectVaultDocumentTokenEndpoint,
    ProjectVaultDownloadEndpoint,
    ProjectVaultDownloadZipEndpoint,
    ProjectVaultDuplicateEndpoint,
    ProjectVaultFileEndpoint,
    ProjectVaultFolderEndpoint,
    ProjectVaultHtmlDocumentEndpoint,
    ProjectVaultReorderEndpoint,
    ProjectVaultTrashActionEndpoint,
    ProjectVaultTrashEndpoint,
    ProjectVaultUploadEndpoint,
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
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/folders/<uuid:folder_id>/duplicate/",
        ProjectVaultDuplicateEndpoint.as_view(),
        name="project-vault-folder-duplicate",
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
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/<uuid:file_id>/duplicate/",
        ProjectVaultDuplicateEndpoint.as_view(),
        name="project-vault-file-duplicate",
    ),
    # Text content for client-side preview (HTML/Markdown/JSON/CSV/code)
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/<uuid:file_id>/content/",
        ProjectVaultContentEndpoint.as_view(),
        name="project-vault-file-content",
    ),
    # The sandboxed HTML preview document, served as text/html on the preview
    # origin so the file's own "#" links and hashchange work inside the frame.
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/<uuid:file_id>/document/",
        ProjectVaultHtmlDocumentEndpoint.as_view(),
        name="project-vault-file-document",
    ),
    # The read-only token an interactive document's frame acts with (plan 2e).
    # Minted per view and handed to the frame over postMessage, never in a URL.
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/files/<uuid:file_id>/preview-token/",
        ProjectVaultDocumentTokenEndpoint.as_view(),
        name="project-vault-file-preview-token",
    ),
    # Batch move/rename/delete (atomic)
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/batch/",
        ProjectVaultBatchEndpoint.as_view(),
        name="project-vault-batch",
    ),
    # "My order" reordering within one folder
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/reorder/",
        ProjectVaultReorderEndpoint.as_view(),
        name="project-vault-reorder",
    ),
    # Trash: list + empty on the collection, restore/delete-forever as actions
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/trash/",
        ProjectVaultTrashEndpoint.as_view(),
        name="project-vault-trash",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/trash/<str:action>/",
        ProjectVaultTrashActionEndpoint.as_view(),
        name="project-vault-trash-action",
    ),
    # Activity list
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/activity/",
        ProjectVaultActivityEndpoint.as_view(),
        name="project-vault-activity",
    ),
    # Download a zip of selected files
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/vault/download-zip/",
        ProjectVaultDownloadZipEndpoint.as_view(),
        name="project-vault-download-zip",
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
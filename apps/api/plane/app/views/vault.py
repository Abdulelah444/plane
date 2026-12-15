# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project file vault: shared, nested folders and files for a project.

Storage itself is the existing ``FileAsset`` + presigned-URL plumbing; these
endpoints add the vault's organisation (folders, names, ordering) and the
project-scoped permission checks around it.
"""

import uuid

from django.http import HttpResponse, HttpResponseRedirect
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers.vault import (
    ProjectVaultFileSerializer,
    ProjectVaultFolderSerializer,
    ProjectVaultUploadSerializer,
)
from plane.db.models import FileAsset, Project, ProjectVaultFile, ProjectVaultFolder
from plane.utils.exception_logger import log_exception
from plane.settings.storage import S3Storage, StorageUnavailable

from .base import BaseAPIView


class ProjectVaultFolderEndpoint(BaseAPIView):
    """CRUD for vault folders. Deleting a folder deletes its subtree."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        folders = ProjectVaultFolder.objects.filter(
            project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        )
        serializer = ProjectVaultFolderSerializer(
            folders, many=True, context={"project_id": project_id}
        )
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        serializer = ProjectVaultFolderSerializer(data=request.data, context={"project_id": project_id})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save(project_id=project_id)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def patch(self, request, slug, project_id, folder_id):
        folder = ProjectVaultFolder.objects.filter(
            id=folder_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).first()
        if not folder:
            return Response({"error": "Folder not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = ProjectVaultFolderSerializer(
            folder, data=request.data, partial=True, context={"project_id": project_id}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id, folder_id):
        folder = ProjectVaultFolder.objects.filter(
            id=folder_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).first()
        if not folder:
            return Response({"error": "Folder not found"}, status=status.HTTP_404_NOT_FOUND)

        # Remove the subtree explicitly with one shared timestamp: the model
        # cascade would reach already-soft-deleted rows, and everything in a
        # deleted folder must disappear together.
        deleted_at = timezone.now()
        folder_ids = [folder.id, *folder.descendant_ids()]
        ProjectVaultFile.objects.filter(
            project_id=project_id, folder_id__in=folder_ids, deleted_at__isnull=True
        ).update(deleted_at=deleted_at)
        ProjectVaultFolder.objects.filter(id__in=folder_ids, deleted_at__isnull=True).update(deleted_at=deleted_at)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectVaultFileEndpoint(BaseAPIView):
    """List, register, move and delete vault files."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        files = ProjectVaultFile.objects.filter(
            project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).select_related("asset")
        serializer = ProjectVaultFileSerializer(files, many=True, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        serializer = ProjectVaultFileSerializer(data=request.data, context={"project_id": project_id})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def patch(self, request, slug, project_id, file_id):
        file = ProjectVaultFile.objects.filter(
            id=file_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).first()
        if not file:
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)

        # Only renaming and moving: the bytes are immutable once uploaded.
        folder_id = request.data.get("folder_id", ...)
        if folder_id is not ...:
            if folder_id is not None and not ProjectVaultFolder.objects.filter(
                id=folder_id, project_id=project_id, deleted_at__isnull=True
            ).exists():
                return Response({"error": "Folder not found in this project"}, status=status.HTTP_400_BAD_REQUEST)
            file.folder_id = folder_id

        name = request.data.get("name")
        if isinstance(name, str) and name.strip():
            file.name = name.strip()

        file.save()
        serializer = ProjectVaultFileSerializer(file, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def put(self, request, slug, project_id, file_id):
        """Mark a vault file as uploaded once its bytes are in storage.

        The presigned POST flow has no server-side completion callback, and
        nothing else sets ``is_uploaded`` for this entity type, so the client
        confirms here. The download endpoint refuses files that never did.
        """
        file = ProjectVaultFile.objects.filter(
            id=file_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).select_related("asset").first()
        if not file:
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)

        file.asset.is_uploaded = True
        file.asset.save(update_fields=["is_uploaded"])

        # Storage metadata (size, content type) is filled in by the existing
        # background task, best-effort.
        try:
            from plane.bgtasks.storage_metadata_task import get_asset_object_metadata

            get_asset_object_metadata.delay(asset_id=str(file.asset_id))
        except Exception as e:
            log_exception(e)

        serializer = ProjectVaultFileSerializer(file, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id, file_id):
        file = ProjectVaultFile.objects.filter(
            id=file_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).first()
        if not file:
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)

        file.deleted_at = timezone.now()
        file.save(update_fields=["deleted_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectVaultUploadEndpoint(BaseAPIView):
    """Request a presigned upload URL for a new vault file."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = ProjectVaultUploadSerializer(data=request.data, context={"project_id": project_id})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        name = serializer.validated_data["name"]
        file_type = serializer.validated_data["type"]
        size = serializer.validated_data["size"]

        asset_key = f"{uuid.uuid4().hex}-{name}"
        asset = FileAsset.objects.create(
            attributes={"name": name, "type": file_type, "size": size},
            asset=asset_key,
            size=size,
            user=request.user,
            created_by=request.user,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
            project_id=project_id,
            workspace_id=project.workspace_id,
        )

        try:
            storage = S3Storage(request=request)
            presigned_url = storage.generate_presigned_post(
                object_name=asset_key, file_type=file_type, file_size=size
            )
        except Exception as e:
            log_exception(e)
            # Leave no orphan asset row behind when the upload cannot start.
            asset.delete()
            return Response(
                {"error": "Could not prepare the upload. Check storage configuration."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {"upload_data": presigned_url, "asset_id": str(asset.id)},
            status=status.HTTP_200_OK,
        )


# Content types safe to render inline (the browser's default viewer for
# PDFs, and native media). HTML, SVG and XML are never served inline: they can
# execute script or carry a payload, so they always force an attachment.
INLINE_SAFE_TYPES = (
    "application/pdf",
    "image/",
    "video/",
    "audio/",
)


def _inline_allowed(content_type: str | None) -> bool:
    if not content_type:
        return False
    lowered = content_type.lower().split(";")[0].strip()
    # HTML, XML and SVG can execute script or carry a payload: refuse inline
    # before the safe-prefix check (image/svg+xml would otherwise match image/).
    if lowered in (
        "text/html",
        "application/xhtml+xml",
        "application/xml",
        "text/xml",
        "image/svg+xml",
    ) or lowered.endswith("+xml"):
        return False
    return any(lowered == prefix or lowered.startswith(prefix) for prefix in INLINE_SAFE_TYPES)


class ProjectVaultDownloadEndpoint(BaseAPIView):
    """Redirect to a short-lived signed URL for a vault file.

    ``?inline=1`` returns an inline (displayable) URL, but only for PDF, images,
    video and audio — refused by content type for anything else, so an uploaded
    HTML / SVG / XML file still comes back as an attachment.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id, asset_id):
        asset = FileAsset.objects.filter(
            id=asset_id,
            project_id=project_id,
            workspace__slug=slug,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
            is_deleted=False,
        ).first()
        if not asset:
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)
        if not asset.is_uploaded:
            return Response({"error": "The file has not finished uploading."}, status=status.HTTP_404_NOT_FOUND)

        content_type = (asset.attributes or {}).get("type")
        wants_inline = request.query_params.get("inline") == "1"
        # Inline only when explicitly requested AND the content type is safe.
        disposition = "inline" if (wants_inline and _inline_allowed(content_type)) else "attachment"

        try:
            storage = S3Storage(request=request)
            signed_url = storage.generate_presigned_url(
                object_name=asset.asset.name,
                disposition=disposition,
                filename=(asset.attributes or {}).get("name"),
            )
        except Exception as e:
            log_exception(e)
            return Response(
                {"error": "Could not create a download link."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        return HttpResponseRedirect(signed_url)


# Text-like extensions this endpoint streams for client-side preview. The
# renderer on the frontend is chosen by extension too, so these two stay in
# agreement. Content type is only a fallback (uploads often land with the
# browser's generic ``application/octet-stream``).
TEXT_PREVIEW_EXTENSIONS = frozenset(
    {
        "html",
        "htm",
        "md",
        "markdown",
        "csv",
        "tsv",
        "json",
        "yaml",
        "yml",
        "toml",
        "xml",
        "js",
        "mjs",
        "cjs",
        "ts",
        "tsx",
        "jsx",
        "py",
        "go",
        "rs",
        "java",
        "sh",
        "bash",
        "zsh",
        "sql",
        "css",
        "scss",
        "less",
        "env",
        "log",
        "txt",
        "ini",
        "conf",
    }
)

CONTENT_PREVIEW_CAP = 5 * 1024 * 1024


def _text_like(file_name: str, content_type: str | None) -> bool:
    ext = (file_name.rsplit(".", 1)[-1] if "." in file_name else "").lower()
    if ext in TEXT_PREVIEW_EXTENSIONS:
        return True
    lowered = (content_type or "").split(";")[0].strip().lower()
    return lowered.startswith("text/") or lowered in ("application/json", "application/xml")


class ProjectVaultContentEndpoint(BaseAPIView):
    """Stream a vault file's text for client-side preview, same origin.

    Resolved by the vault file id (so the file's *name* decides text-likeness,
    not the stored MIME, which is often ``application/octet-stream``). The body
    is served as plain text with ``nosniff`` and a forced disposition so it can
    never execute, even on a direct navigation; ``fetch()`` reads it fine.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id, file_id):
        file = (
            ProjectVaultFile.objects.filter(
                id=file_id,
                project_id=project_id,
                workspace__slug=slug,
                deleted_at__isnull=True,
            )
            .select_related("asset")
            .first()
        )
        if file is None:
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)
        if not file.asset.is_uploaded:
            return Response({"error": "The file has not finished uploading."}, status=status.HTTP_404_NOT_FOUND)

        content_type = ((file.asset.attributes or {}).get("type") or "").split(";")[0].strip().lower()
        if not _text_like(file.name, content_type):
            return Response(
                {"error": "This file type cannot be previewed as text."},
                status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        storage = S3Storage(request=request)
        try:
            content = storage.get_object_content(file.asset.asset.name)
        except StorageUnavailable:
            return Response(
                {"error": "Storage is unreachable. Please try again shortly."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        if content is None:
            return Response({"error": "Could not read the file."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            text = content.decode("latin-1", errors="replace")

        truncated = (file.asset.size or 0) > CONTENT_PREVIEW_CAP
        return HttpResponse(
            text,
            content_type="text/plain; charset=utf-8",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "attachment",
                **({"X-Content-Truncated": "true"} if truncated else {}),
            },
        )

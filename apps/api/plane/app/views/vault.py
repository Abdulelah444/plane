# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project file vault: shared, nested folders and files for a project.

Storage itself is the existing ``FileAsset`` + presigned-URL plumbing; these
endpoints add the vault's organisation (folders, names, ordering), the
project-scoped permission checks, the trash and the activity list. All mutating
work is delegated to :mod:`plane.utils.vault_service`, so the Copilot's tools and
this screen behave identically.
"""

import os
import uuid
from urllib.parse import urlparse

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers.vault import (
    ProjectVaultActivitySerializer,
    ProjectVaultFileSerializer,
    ProjectVaultFolderSerializer,
    ProjectVaultUploadSerializer,
)
from plane.db.models import FileAsset, Project, ProjectVaultFile, ProjectVaultFolder
from plane.utils import vault_service
from plane.utils.exception_logger import log_exception
from plane.utils.vault_preview import prepare_html_document, preview_csp
from plane.settings.storage import S3Storage, StorageUnavailable

from .base import BaseAPIView


def _project(slug: str, project_id: str) -> Project | None:
    return Project.objects.filter(pk=project_id, workspace__slug=slug).first()


def _error(error: vault_service.VaultError) -> Response:
    payload = {"error": error.message}
    if error.field:
        payload["field"] = error.field
    return Response(payload, status=error.status)


class ProjectVaultFolderEndpoint(BaseAPIView):
    """CRUD for vault folders. Deleting a folder deletes its subtree."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        folders = ProjectVaultFolder.objects.filter(
            project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).order_by("sort_order", "name")
        serializer = ProjectVaultFolderSerializer(folders, many=True, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        serializer = ProjectVaultFolderSerializer(data=request.data, context={"project_id": project_id})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        folder = serializer.save(project_id=project_id)
        project = _project(slug, project_id)
        if project is not None:
            vault_service.log_activity(
                project,
                request.user,
                vault_service.ProjectVaultActivity.Verb.CREATED,
                vault_service.ProjectVaultActivity.ItemType.FOLDER,
                folder.id,
                folder.name,
                from_folder=folder.parent,
            )
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def patch(self, request, slug, project_id, folder_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        on_clash = request.data.get("on_clash", "error")
        try:
            if "parent_id" in request.data:
                parent_id = request.data.get("parent_id")
                vault_service.move_items(
                    project, request.user, [{"type": "folder", "id": folder_id}], parent_id, on_clash
                )
            if "name" in request.data:
                name = request.data.get("name")
                if isinstance(name, str) and name.strip():
                    vault_service.rename_item(project, request.user, "folder", folder_id, name.strip(), on_clash)
        except vault_service.VaultError as exc:
            return _error(exc)

        folder = ProjectVaultFolder.objects.filter(id=folder_id, project_id=project_id, deleted_at__isnull=True).first()
        if folder is None:
            return Response({"error": "Folder not found"}, status=status.HTTP_404_NOT_FOUND)
        serializer = ProjectVaultFolderSerializer(folder, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id, folder_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        try:
            vault_service.delete_items(project, request.user, [{"type": "folder", "id": folder_id}])
        except vault_service.VaultError as exc:
            return _error(exc)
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
        asset_id = request.data.get("asset_id")
        asset = FileAsset.objects.filter(
            id=asset_id, project_id=project_id, entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT
        ).first()
        if asset is None:
            return Response(
                {"error": "Asset not found in this project's vault"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        name = (request.data.get("name") or "").strip() or (asset.attributes or {}).get("name") or "Untitled"
        folder_id = request.data.get("folder_id")
        on_clash = request.data.get("on_clash", "error")

        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        try:
            result = vault_service.register_file(project, request.user, asset, name, folder_id, on_clash)
        except vault_service.VaultError as exc:
            return _error(exc)

        file = result["file"]
        if file is None:
            # The caller chose to skip the clash; clean the orphaned asset.
            asset.delete()
            return Response({"skipped": True, "name": name}, status=status.HTTP_200_OK)

        serializer = ProjectVaultFileSerializer(file, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def patch(self, request, slug, project_id, file_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        on_clash = request.data.get("on_clash", "error")
        try:
            if "folder_id" in request.data:
                folder_id = request.data.get("folder_id")
                vault_service.move_items(project, request.user, [{"type": "file", "id": file_id}], folder_id, on_clash)
            if "name" in request.data:
                name = request.data.get("name")
                if isinstance(name, str) and name.strip():
                    vault_service.rename_item(project, request.user, "file", file_id, name.strip(), on_clash)
        except vault_service.VaultError as exc:
            return _error(exc)

        file = ProjectVaultFile.objects.filter(
            id=file_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
        ).first()
        if file is None:
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)
        serializer = ProjectVaultFileSerializer(file, context={"project_id": project_id})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def put(self, request, slug, project_id, file_id):
        """Mark a vault file as uploaded once its bytes are in storage.

        The presigned POST flow has no server-side completion callback, and
        nothing else sets ``is_uploaded`` for this entity type, so the client
        confirms here. The download endpoint refuses files that never did.
        """
        file = (
            ProjectVaultFile.objects.filter(
                id=file_id, project_id=project_id, workspace__slug=slug, deleted_at__isnull=True
            )
            .select_related("asset")
            .first()
        )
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
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        try:
            vault_service.delete_items(project, request.user, [{"type": "file", "id": file_id}])
        except vault_service.VaultError as exc:
            return _error(exc)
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
            presigned_url = storage.generate_presigned_post(object_name=asset_key, file_type=file_type, file_size=size)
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


class ProjectVaultDuplicateEndpoint(BaseAPIView):
    """Duplicate a vault file or folder."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, folder_id=None, file_id=None):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        try:
            if folder_id is not None:
                result = vault_service.duplicate_folder(project, request.user, folder_id)
                folder = ProjectVaultFolder.objects.filter(id=result["duplicated"]).first()
                serializer = ProjectVaultFolderSerializer(folder, context={"project_id": project_id})
            else:
                result = vault_service.duplicate_file(project, request.user, file_id)
                file = ProjectVaultFile.objects.filter(id=result["duplicated"]).first()
                serializer = ProjectVaultFileSerializer(file, context={"project_id": project_id})
        except vault_service.VaultError as exc:
            return _error(exc)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProjectVaultBatchEndpoint(BaseAPIView):
    """Run a list of move/rename/delete operations as one atomic unit."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        operations = request.data.get("operations", [])
        if not isinstance(operations, list) or not operations:
            return Response({"error": "No operations given"}, status=status.HTTP_400_BAD_REQUEST)

        on_clash = request.data.get("on_clash", "error")
        moved, renamed, deleted, skipped = 0, 0, 0, 0
        from django.db import transaction

        try:
            with transaction.atomic():
                for op in operations:
                    action = op.get("action")
                    if action == "move":
                        result = vault_service.move_items(project, request.user, [op], op.get("folder_id"), on_clash)
                        moved += result["moved"]
                        skipped += result["skipped"]
                    elif action == "rename":
                        result = vault_service.rename_item(
                            project, request.user, op.get("type"), str(op.get("id")), op.get("name", ""), on_clash
                        )
                        if result.get("renamed"):
                            renamed += 1
                        else:
                            skipped += 1
                    elif action == "delete":
                        vault_service.delete_items(project, request.user, [op])
                        deleted += 1
                    else:
                        raise vault_service.VaultError(f"Unknown operation: {action}")
        except vault_service.VaultError as exc:
            return _error(exc)

        return Response({"moved": moved, "renamed": renamed, "deleted": deleted, "skipped": skipped})


class ProjectVaultReorderEndpoint(BaseAPIView):
    """Persist the client's "My order" for the children of one folder."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        try:
            result = vault_service.reorder_items(
                project,
                request.user,
                request.data.get("folder_id"),
                request.data.get("folder_ids", []),
                request.data.get("file_ids", []),
            )
        except vault_service.VaultError as exc:
            return _error(exc)
        return Response(result, status=status.HTTP_200_OK)


class ProjectVaultTrashEndpoint(BaseAPIView):
    """List the trash, or empty it."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(vault_service.trash_items(project), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def delete(self, request, slug, project_id):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(vault_service.empty_trash(project, request.user), status=status.HTTP_200_OK)


class ProjectVaultTrashActionEndpoint(BaseAPIView):
    """Restore or permanently delete trashed items."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, action):
        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        items = request.data.get("items", [])
        if not isinstance(items, list) or not items:
            return Response({"error": "No items given"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if action == "restore":
                result = vault_service.restore_items(project, request.user, items)
            elif action == "delete-forever":
                result = vault_service.delete_forever_items(project, request.user, items)
            else:
                return Response({"error": "Unknown trash action"}, status=status.HTTP_404_NOT_FOUND)
        except vault_service.VaultError as exc:
            return _error(exc)
        return Response(result, status=status.HTTP_200_OK)


class ProjectVaultActivityEndpoint(BaseAPIView):
    """The vault's activity list: who did what, when."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        from plane.db.models import ProjectVaultActivity

        activities = ProjectVaultActivity.objects.filter(project_id=project_id, workspace__slug=slug).select_related(
            "created_by"
        )[:100]
        serializer = ProjectVaultActivitySerializer(activities, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class ProjectVaultDownloadZipEndpoint(BaseAPIView):
    """Stream a zip of the selected vault files."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id):
        import io
        import zipfile

        file_ids = request.data.get("file_ids", [])
        if not isinstance(file_ids, list) or not file_ids:
            return Response({"error": "No files given"}, status=status.HTTP_400_BAD_REQUEST)

        files = ProjectVaultFile.objects.filter(
            project_id=project_id, workspace__slug=slug, deleted_at__isnull=True, id__in=file_ids
        ).select_related("asset")

        storage = S3Storage(request=request)
        buffer = io.BytesIO()
        used_names: set[str] = set()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in files:
                try:
                    content = storage.get_object_content(file.asset.asset.name)
                except Exception as e:
                    log_exception(e)
                    continue
                if content is None:
                    continue
                name = file.name
                index = 2
                while name in used_names:
                    stem, _, ext = file.name.rpartition(".") if "." in file.name else (file.name, "", "")
                    name = f"{stem} ({index})" + (f".{ext}" if ext else "")
                    index += 1
                used_names.add(name)
                archive.writestr(name, content)

        buffer.seek(0)
        return HttpResponse(
            buffer.getvalue(),
            content_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="vault-download.zip"'},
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


HTML_PREVIEW_EXTENSIONS = {"html", "htm"}
HTML_PREVIEW_CAP = 5 * 1024 * 1024


def _preview_ancestors() -> list[str]:
    """The origins allowed to frame a preview document: the web app's own.

    ``WEB_URL`` is the app's public origin. A dev server on another port
    (``localhost:3001``) is also allowed so local QA works without weakening the
    default.
    """
    origins: list[str] = []
    for value in (settings.WEB_URL, os.environ.get("PREVIEW_FRAME_ANCESTORS")):
        for part in (value or "").split(","):
            origin = part.strip().rstrip("/")
            if origin and origin not in origins:
                origins.append(origin)
    return origins


def preview_api_origin() -> str:
    """The one origin a preview document may ``fetch`` when its block allows it.

    It is the API's own public origin when the app is served from a different
    host than the API (``API_BASE_URL``), and the web app's origin otherwise —
    the same origin the app itself calls, so a document reaches exactly what its
    reader's own page reaches. Never a wildcard: ``connect-src`` names this one
    origin and nothing else (see ``preview_csp``).
    """
    for value in (os.environ.get("API_BASE_URL"), os.environ.get("NEXT_PUBLIC_API_BASE_URL"), settings.WEB_URL):
        origin = (value or "").strip().rstrip("/")
        if not origin:
            continue
        parsed = urlparse(origin if "//" in origin else f"//{origin}")
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return ""


class ProjectVaultHtmlDocumentEndpoint(BaseAPIView):
    """Serve a vault HTML file as the preview document, on its own origin.

    The preview iframe needs a **real document URL** of its own: a ``blob:`` URL
    cannot take a fragment navigation, so an in-document ``#tab`` link turns into
    ``Not allowed to load local resource`` and ``hashchange`` never fires. This
    endpoint serves the file as ``text/html`` (the API lives on its own origin, so
    the document is cross-origin to the app) with a strict CSP, and prepends the
    in-memory storage stand-in from :mod:`plane.utils.vault_preview` so documents
    that read ``localStorage`` on start keep working in a sandboxed frame.

    The path carries the file id; the body is what ``HtmlPreview`` loads in its
    ``src``. It is never embedded by another site (``frame-ancestors 'self'``).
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

        ext = (file.name.rsplit(".", 1)[-1] if "." in file.name else "").lower()
        if ext not in HTML_PREVIEW_EXTENSIONS:
            return Response(
                {"error": "This file is not an HTML document."},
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

        document = prepare_html_document(text)
        response = HttpResponse(
            document,
            content_type="text/html; charset=utf-8",
            headers={
                "X-Content-Type-Options": "nosniff",
                # A Vault file carries no block, so it never asks for the API:
                # `connect-src` stays closed (plan 2e — the grant is per block).
                "Content-Security-Policy": preview_csp(_preview_ancestors()),
                # This document is a preview surface, not a page of the app.
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "private, max-age=60",
            },
        )
        # The preview iframe is embedded by the web app, which is a different
        # origin. The default middleware answer would be DENY; this endpoint
        # exists to be framed by the app and by nothing else (the CSP's
        # frame-ancestors allow-list is the authoritative check).
        response.xframe_options_exempt = True
        return response


class ProjectVaultDocumentTokenEndpoint(BaseAPIView):
    """Mint the read-only token an interactive document's frame acts with.

    Minted per view, bound to ``(user, block id)`` and good for minutes (plan 2e,
    :mod:`plane.utils.preview_token`). The app hands it to the frame over
    ``postMessage`` after the document has loaded — never in the document's URL,
    which would leak into ``Referer`` headers, history and access logs. The frame
    only gets one when its block sets ``allow_api``; a block that did not ask for
    the API has no business holding a credential, so this refuses it.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id, file_id):
        from plane.utils import preview_token

        project = _project(slug, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        # Only a live document of this project, for a member who may see the vault.
        if not ProjectVaultFile.objects.filter(id=file_id, project=project, deleted_at__isnull=True).exists():
            return Response({"error": "File not found"}, status=status.HTTP_404_NOT_FOUND)

        block_id = str(request.data.get("block_id") or "").strip()
        if not block_id:
            return Response({"error": "block_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        if not request.data.get("allow_api"):
            return Response(
                {"error": "This document's block does not ask for API access.", "code": "PREVIEW_API_NOT_ALLOWED"},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            return Response(
                preview_token.mint_preview_token(
                    user=request.user, block_id=block_id, slug=slug, project_id=project.id
                )
            )
        except preview_token.PreviewTokenError as error:
            return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)

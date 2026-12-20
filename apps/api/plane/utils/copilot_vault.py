# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Vault access for the Copilot.

Everything here resolves against the acting user's own project membership, so the
assistant can see exactly what that person could see in the Vault screen, and no
more. Reads run immediately; writes are proposed and approved like every other
tool.

File bytes are read through the *internal* storage client (``S3Storage``), never
through the request host: a server-side reader that used the public URL broke
vault previews once already. Text is extracted with the same extractor template
generation uses, so both accept the same types with the same limits.
"""

from __future__ import annotations

import base64
import json
from typing import Optional

from plane.db.models import Project, ProjectVaultFile, ProjectVaultFolder
from plane.utils.copilot_text import (
    DEFAULT_RESULT_CHARS,
    current_result_cap,
    page_into,
)
from plane.utils.source_extraction import ExtractionError, add_hidden_content_meta, extract_text, extract_text_with_meta

# Kept for callers that still reference the old module constant, including
# tests that monkeypatch it to force paging. The effective slice size otherwise
# follows the provider's configurable result cap.
READ_CHARS = DEFAULT_RESULT_CHARS

# How many entries (folders + files) a single ``vault_list`` page returns. The
# caller walks pages with the ``next_cursor`` this returns.
VAULT_LIST_PAGE_SIZE = 100


def _encode_cursor(offset: int) -> str:
    """An opaque, url-safe cursor encoding the next offset (same format as the
    entity registry's, so a vault cursor and a registry cursor are interchangeable)."""
    data = json.dumps({"o": offset}, separators=(",", ":"))
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(cursor: Optional[str]) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        offset = data.get("o", 0)
        return offset if isinstance(offset, int) and offset >= 0 else 0
    except Exception:
        return 0


def _folders(project: Project):
    return ProjectVaultFolder.objects.filter(project=project, deleted_at__isnull=True)


def _files(project: Project):
    return ProjectVaultFile.objects.filter(project=project, deleted_at__isnull=True).select_related("asset")


def _folder_path(folder: Optional[ProjectVaultFolder]) -> str:
    """A folder's readable path, root → leaf ("Specs/Designs")."""
    if folder is None:
        return "/"
    parts = []
    current = folder
    seen = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        parts.append(current.name)
        current = current.parent
    return "/" + "/".join(reversed(parts))


def resolve_folder(project: Project, path: str) -> Optional[ProjectVaultFolder] | str:
    """A folder by path ("Specs/Designs", "/" for root), or an error sentence."""
    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return None  # the root
    current: Optional[ProjectVaultFolder] = None
    for part in cleaned.split("/"):
        part = part.strip()
        if not part:
            continue
        candidate = _folders(project).filter(name=part, parent=current).first()
        if candidate is None:
            return f"There is no folder “{part}” in this project's vault."
        current = candidate
    return current


def vault_list(
    project: Project,
    folder_path: str = "",
    limit: int = VAULT_LIST_PAGE_SIZE,
    cursor: Optional[str] = None,
) -> dict:
    """List one folder: its sub-folders and files, paged.

    ``limit`` caps how many entries (folders + files) a page returns and
    ``cursor`` continues from a previous page's ``next_cursor``. When there are
    more entries than the page holds, the result carries ``truncated: true``,
    the true ``count`` and a ``next_cursor`` — never a silently capped list.
    """
    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return {"error": folder}

    folders = list(_folders(project).filter(parent=folder).order_by("name"))
    files = list(_files(project).filter(folder=folder).order_by("name"))

    folder_rows = [{"name": item.name, "path": _folder_path(item)} for item in folders]
    file_rows = [
        {
            "name": file.name,
            "path": f"{_folder_path(folder).rstrip('/')}/{file.name}",
            "type": (file.asset.attributes or {}).get("type") or "",
            "size": file.asset.size or 0,
            "description": file.description or "",
        }
        for file in files
    ]

    # A stable combined order — folders first, then files, each name-sorted —
    # so a cursor pages the same sequence every time.
    combined = [("folder", row) for row in folder_rows] + [("file", row) for row in file_rows]
    total = len(combined)
    offset = _decode_cursor(cursor)
    page = combined[offset : offset + max(1, int(limit or VAULT_LIST_PAGE_SIZE))]
    next_offset = offset + len(page)
    truncated = next_offset < total

    result = {
        "path": _folder_path(folder),
        "folders": [row for kind, row in page if kind == "folder"],
        "files": [row for kind, row in page if kind == "file"],
        "count": total,
        "truncated": truncated,
        "next_cursor": _encode_cursor(next_offset) if truncated else None,
    }
    if truncated:
        result["hint"] = "Pass `next_cursor` to page, or list a sub-folder with `path`."
    return result


def vault_file_info(project: Project, path: str) -> dict:
    """One file's details, by path."""
    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return {"error": "A file path is required"}
    folder_path, _, name = cleaned.rpartition("/")
    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return {"error": folder}
    file = _files(project).filter(folder=folder, name=name).first()
    if file is None:
        return {"error": f"There is no file “{cleaned}” in this project's vault."}
    return {
        "name": file.name,
        "path": f"{_folder_path(folder).rstrip('/')}/{file.name}",
        "type": (file.asset.attributes or {}).get("type") or "",
        "size": file.asset.size or 0,
        "description": file.description or "",
        "uploaded": bool(file.asset.is_uploaded),
        "added_by": file.created_by.email if file.created_by else None,
    }


def vault_file_asset(project: Project, path: str) -> dict:
    """The stored asset details of one vault file, for attaching it elsewhere.

    Returns the file's name, content type, size and the internal storage key,
    so a caller can create a ``FileAsset`` entry (e.g. an issue attachment)
    that points at the same bytes without re-reading them.
    """
    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return {"error": "A file path is required"}
    folder_path, _, name = cleaned.rpartition("/")
    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return {"error": folder}
    file = _files(project).filter(folder=folder, name=name).first()
    if file is None:
        return {"error": f"There is no file “{cleaned}” in this project's vault."}
    if not file.asset.is_uploaded:
        return {"error": "That file has not finished uploading."}
    return {
        "name": file.name,
        "type": (file.asset.attributes or {}).get("type") or "",
        "size": file.asset.size or 0,
        "asset_key": file.asset.asset.name if file.asset.asset else None,
        "description": file.description or "",
    }


def vault_search(project: Project, query: str) -> dict:
    """Files and folders whose name (or description) contains the query.

    The result is capped at ``VAULT_LIST_PAGE_SIZE`` entries per kind, but the
    cap is reported: ``count`` is the true total and ``truncated`` is true when
    matches were dropped, with a hint on how to narrow the search.
    """
    needle = (query or "").strip().lower()
    if not needle:
        return {"error": "A search query is required"}
    files = [
        file for file in _files(project) if needle in file.name.lower() or needle in (file.description or "").lower()
    ]
    folders = [folder for folder in _folders(project) if needle in folder.name.lower()]
    file_total = len(files)
    folder_total = len(folders)
    truncated = file_total > VAULT_LIST_PAGE_SIZE or folder_total > VAULT_LIST_PAGE_SIZE
    result = {
        "query": query,
        "files": [
            {
                "name": file.name,
                "path": f"{_folder_path(file.folder).rstrip('/')}/{file.name}",
                "type": (file.asset.attributes or {}).get("type") or "",
                "size": file.asset.size or 0,
            }
            for file in files[:VAULT_LIST_PAGE_SIZE]
        ],
        "folders": [{"name": folder.name, "path": _folder_path(folder)} for folder in folders[:VAULT_LIST_PAGE_SIZE]],
        "count": file_total + folder_total,
        "truncated": truncated,
    }
    if truncated:
        result["hint"] = "Narrow the search with a more specific query, or list a folder with `vault_list`."
    return result


def vault_read_file(
    project: Project,
    path: str,
    offset: int = 0,
    request=None,
    section: Optional[str] = None,
    cursor: Optional[str] = None,
) -> dict:
    """A file's extracted Markdown/text, paged with an outline, section and cursor.

    Never uses the public URL: the bytes come from the internal storage client, so
    a server-side read works the same in every deployment.
    """
    from plane.settings.storage import S3Storage, StorageUnavailable

    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return {"error": "A file path is required"}
    folder_path, _, name = cleaned.rpartition("/")
    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return {"error": folder}
    file = _files(project).filter(folder=folder, name=name).first()
    if file is None:
        return {"error": f"There is no file “{cleaned}” in this project's vault."}
    if not file.asset.is_uploaded:
        return {"error": "That file has not finished uploading."}

    try:
        storage = S3Storage(request=request)
        content = storage.get_object_content(file.asset.asset.name)
    except StorageUnavailable:
        return {"error": "Storage is unreachable, so the file could not be read. Try again shortly."}
    if content is None:
        return {"error": "The stored file could not be found."}

    content_type = ((file.asset.attributes or {}).get("type") or "").split(";")[0].strip()
    try:
        text, truncated, meta = extract_text_with_meta(name=file.name, data=content)
    except ExtractionError as exc:
        return {"error": exc.message, "type": content_type, "name": file.name}

    start = max(0, int(offset or 0))
    cap = current_result_cap()
    if READ_CHARS != DEFAULT_RESULT_CHARS:
        cap = min(cap, READ_CHARS)
    payload = {
        "name": file.name,
        "path": f"{_folder_path(folder).rstrip('/')}/{file.name}",
        "type": content_type,
        "characters": len(text),
        "truncated_on_extract": truncated,
    }
    add_hidden_content_meta(payload, meta)
    return page_into(
        payload,
        text,
        "text",
        section=section,
        cursor=cursor,
        offset=None if cursor else start,
        cap=cap,
    )


def vault_read_full_text(project: Project, path: str) -> Optional[str]:
    """A file's full extracted text, unpaged, for structure extraction.

    Returns ``None`` when the file cannot be found or read; the caller turns
    that into its own error. Unlike :func:`vault_read_file`, this never pages,
    so a caller that needs every heading (not just the first page) gets it.
    """
    from plane.settings.storage import S3Storage, StorageUnavailable

    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return None
    folder_path, _, name = cleaned.rpartition("/")
    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return None
    file = _files(project).filter(folder=folder, name=name).first()
    if file is None or not file.asset.is_uploaded:
        return None
    try:
        storage = S3Storage(request=None)
        content = storage.get_object_content(file.asset.asset.name)
    except StorageUnavailable:
        return None
    if content is None:
        return None
    try:
        text, _ = extract_text(name=file.name, data=content)
    except ExtractionError:
        return None
    return text


# --------------------------------------------------------------------------
# Writes. These change the vault, so they are proposed and approved like every
# other write; the destructive ones get their own red card.
# --------------------------------------------------------------------------


def _find_file(project: Project, cleaned_path: str):
    """A file by full path ("/Specs/x.md"), or None."""
    folder_path, _, name = cleaned_path.rpartition("/")
    folder = resolve_folder(project, folder_path) if folder_path else None
    if isinstance(folder, str):
        return None
    return _files(project).filter(folder=folder, name=name).first()


def _storage_key(name: str) -> str:
    import uuid

    return f"{uuid.uuid4().hex}-{name}"


def vault_create_folder(project: Project, path: str, user) -> dict:
    """Create a folder, including any missing parents ("/Specs/Designs")."""
    from plane.utils import vault_service

    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return {"error": "A folder path is required"}
    parts = [part for part in cleaned.split("/") if part.strip()]

    parent: Optional[ProjectVaultFolder] = None
    for part in parts:
        existing = _folders(project).filter(name=part, parent=parent).first()
        if existing is None:
            existing = ProjectVaultFolder.objects.create(
                project=project,
                workspace=project.workspace,
                name=part[:255],
                parent=parent,
                created_by=user,
                updated_by=user,
            )
            vault_service.log_activity(
                project,
                user,
                vault_service.ProjectVaultActivity.Verb.CREATED,
                vault_service.ProjectVaultActivity.ItemType.FOLDER,
                existing.id,
                existing.name,
                from_folder=existing.parent,
            )
        parent = existing
    return {"created": _folder_path(parent), "name": parent.name if parent else None}


def vault_save_file(
    project: Project,
    folder_path: str,
    name: str,
    user,
    *,
    text: Optional[str] = None,
    content: Optional[bytes] = None,
    content_type: Optional[str] = None,
    description: str = "",
) -> dict:
    """Save a file into a folder, from text the assistant wrote or from bytes.

    Overwrites nothing: an existing name is refused so an approval can never
    silently replace someone's file.
    """
    from django.core.files.base import ContentFile

    from plane.db.models import FileAsset

    if not name or not name.strip():
        return {"error": "A file name is required"}
    name = name.strip()[:255]

    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return {"error": folder}
    if _files(project).filter(folder=folder, name=name).exists():
        return {"error": f"“{name}” already exists there. Choose another name or move the existing file."}

    if content is None:
        if text is None:
            return {"error": "There is nothing to save"}
        content = text.encode("utf-8")
    if content_type is None:
        content_type = "text/markdown" if name.lower().endswith((".md", ".markdown")) else "text/plain"

    asset_key = _storage_key(name)
    asset = FileAsset.objects.create(
        attributes={"name": name, "type": content_type, "size": len(content)},
        asset=asset_key,
        size=len(content),
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=project.workspace,
    )
    try:
        # Written through the storage backend's own file field, so it lands in the
        # same bucket and under the same naming as an uploaded file.
        asset.asset.save(name, ContentFile(content), save=False)
        asset.is_uploaded = True
        asset.save(update_fields=["asset", "is_uploaded"])
    except Exception as exc:  # noqa: BLE001 - storage failure becomes a sentence
        from plane.utils.exception_logger import log_exception

        log_exception(exc)
        asset.delete()
        return {"error": "The file could not be written to storage."}

    vault_file = ProjectVaultFile.objects.create(
        project=project,
        workspace=project.workspace,
        asset=asset,
        folder=folder,
        name=name,
        description=description or "",
        created_by=user,
        updated_by=user,
    )
    from plane.utils import vault_service

    vault_service.log_activity(
        project,
        user,
        vault_service.ProjectVaultActivity.Verb.UPLOADED,
        vault_service.ProjectVaultActivity.ItemType.FILE,
        vault_file.id,
        vault_file.name,
        from_folder=folder,
    )
    return {
        "saved": f"{_folder_path(folder).rstrip('/')}/{vault_file.name}",
        "size": len(content),
        "type": content_type,
    }


def vault_rename(project: Project, path: str, new_name: str, user) -> dict:
    """Rename a file or folder in place."""
    from plane.utils import vault_service

    new_name = (new_name or "").strip().strip("/")
    if not new_name:
        return {"error": "A new name is required"}

    cleaned = (path or "").strip().strip("/")
    file = _find_file(project, cleaned)
    if file is not None:
        try:
            result = vault_service.rename_item(project, user, "file", str(file.id), new_name)
        except vault_service.VaultError as exc:
            return {"error": exc.message}
        return {
            "renamed": f"{result['from']} → {result['to']}",
            "path": f"{_folder_path(file.folder).rstrip('/')}/{result['to']}",
        }

    folder = resolve_folder(project, cleaned)
    if isinstance(folder, str) or folder is None:
        return {"error": f"There is no file or folder “{cleaned}” in this project's vault."}
    try:
        result = vault_service.rename_item(project, user, "folder", str(folder.id), new_name)
    except vault_service.VaultError as exc:
        return {"error": exc.message}
    return {"renamed": f"{result['from']} → {result['to']}", "path": _folder_path(folder)}


def vault_move(project: Project, path: str, folder_path: str, user) -> dict:
    """Move a file (or folder) into another folder."""
    from plane.utils import vault_service

    cleaned = (path or "").strip().strip("/")
    destination = resolve_folder(project, folder_path)
    if isinstance(destination, str):
        return {"error": destination}

    file = _find_file(project, cleaned)
    if file is not None:
        try:
            vault_service.move_items(
                project, user, [{"type": "file", "id": str(file.id)}], destination.id if destination else None
            )
        except vault_service.VaultError as exc:
            return {"error": exc.message}
        return {"moved": file.name, "to": _folder_path(destination)}

    folder = resolve_folder(project, cleaned)
    if isinstance(folder, str) or folder is None:
        return {"error": f"There is no file or folder “{cleaned}” in this project's vault."}
    try:
        vault_service.move_items(
            project, user, [{"type": "folder", "id": str(folder.id)}], destination.id if destination else None
        )
    except vault_service.VaultError as exc:
        return {"error": exc.message}
    return {"moved": folder.name, "to": _folder_path(destination)}


def vault_delete_preview(project: Project, path: str) -> dict:
    """What a delete would remove, listed by name with a count.

    The destructive approval card shows this, so a person sees every file before
    anything goes.
    """
    cleaned = (path or "").strip().strip("/")
    if not cleaned:
        return {"error": "Refusing to delete the vault root"}

    file = _find_file(project, cleaned)
    if file is not None:
        return {
            "kind": "file",
            "path": f"{_folder_path(file.folder).rstrip('/')}/{file.name}",
            "files": [file.name],
            "count": 1,
        }

    folder = resolve_folder(project, cleaned)
    if isinstance(folder, str) or folder is None:
        return {"error": f"There is no file or folder “{cleaned}” in this project's vault."}

    folder_ids = [folder.id, *folder.descendant_ids()]
    files = list(_files(project).filter(folder_id__in=folder_ids).order_by("name"))
    return {
        "kind": "folder",
        "path": _folder_path(folder),
        "folders": _folders(project).filter(id__in=folder_ids).count(),
        "files": [item.name for item in files],
        "count": len(files),
    }


def vault_delete(project: Project, path: str, user) -> dict:
    """Delete a file or a folder subtree (soft delete, same as the UI)."""
    from plane.utils import vault_service

    preview = vault_delete_preview(project, path)
    if "error" in preview:
        return preview

    if preview["kind"] == "file":
        file = _find_file(project, preview["path"].strip("/"))
        if file is None:
            return {"error": "That file is no longer there."}
        try:
            result = vault_service.delete_items(project, user, [{"type": "file", "id": str(file.id)}])
        except vault_service.VaultError as exc:
            return {"error": exc.message}
        return {"deleted": preview["path"], "files": result["files"]}

    folder = resolve_folder(project, preview["path"])
    if isinstance(folder, str) or folder is None:
        return {"error": "That folder is no longer there."}
    try:
        result = vault_service.delete_items(project, user, [{"type": "folder", "id": str(folder.id)}])
    except vault_service.VaultError as exc:
        return {"error": exc.message}
    folder_ids = [folder.id, *folder.descendant_ids()]
    return {"deleted": preview["path"], "files": result["files"], "folders": len(folder_ids)}

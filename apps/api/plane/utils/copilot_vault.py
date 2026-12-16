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

from typing import Optional

from plane.db.models import Project, ProjectVaultFile, ProjectVaultFolder
from plane.utils.source_extraction import ExtractionError, extract_text

# A readable slice at a time; the model gets told how much more there is.
READ_CHARS = 12_000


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


def vault_list(project: Project, folder_path: str = "") -> dict:
    """List one folder: its sub-folders and files."""
    folder = resolve_folder(project, folder_path)
    if isinstance(folder, str):
        return {"error": folder}

    folders = _folders(project).filter(parent=folder).order_by("name")
    files = _files(project).filter(folder=folder).order_by("name")
    return {
        "path": _folder_path(folder),
        "folders": [{"name": item.name, "path": _folder_path(item)} for item in folders],
        "files": [
            {
                "name": file.name,
                "path": f"{_folder_path(folder).rstrip('/')}/{file.name}",
                "type": (file.asset.attributes or {}).get("type") or "",
                "size": file.asset.size or 0,
                "description": file.description or "",
            }
            for file in files
        ],
    }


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


def vault_search(project: Project, query: str) -> dict:
    """Files and folders whose name (or description) contains the query."""
    needle = (query or "").strip().lower()
    if not needle:
        return {"error": "A search query is required"}
    files = [
        file
        for file in _files(project)
        if needle in file.name.lower() or needle in (file.description or "").lower()
    ]
    folders = [folder for folder in _folders(project) if needle in folder.name.lower()]
    return {
        "query": query,
        "files": [
            {
                "name": file.name,
                "path": f"{_folder_path(file.folder).rstrip('/')}/{file.name}",
                "type": (file.asset.attributes or {}).get("type") or "",
                "size": file.asset.size or 0,
            }
            for file in files[:50]
        ],
        "folders": [{"name": folder.name, "path": _folder_path(folder)} for folder in folders[:50]],
        "truncated": len(files) > 50 or len(folders) > 50,
    }


def vault_read_file(project: Project, path: str, offset: int = 0, request=None) -> dict:
    """A file's extracted text, one readable slice at a time.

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
        text, truncated = extract_text(name=file.name, data=content)
    except ExtractionError as exc:
        return {"error": exc.message, "type": content_type, "name": file.name}

    start = max(0, int(offset or 0))
    window = text[start : start + READ_CHARS]
    return {
        "name": file.name,
        "path": f"{_folder_path(folder).rstrip('/')}/{file.name}",
        "type": content_type,
        "characters": len(text),
        "offset": start,
        "text": window,
        "has_more": start + len(window) < len(text),
        "next_offset": start + len(window) if start + len(window) < len(text) else None,
        "truncated_on_extract": truncated,
    }

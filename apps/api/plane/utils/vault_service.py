# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Shared operations for the project file vault.

Every mutation in the vault funnels through here — the REST views *and* the
Copilot's vault tools — so name-clash resolution, permission-shaped queries, the
trash and the activity list behave identically no matter who asked. Being shared
means the Copilot can never invent its own subtly different move or delete.

Conventions:

- Items are addressed by ``{"type": "file" | "folder", "id": "<uuid>"}``
  dictionaries, which is the wire shape the batch endpoint uses too.
- Mutations run in a transaction. The batch helpers take the whole list at once,
  so a multi-item move/rename/delete either fully succeeds or fully fails.
- Deleting is always *soft*: it moves the item into the vault trash. Trash is
  kept for ``VAULT_TRASH_DAYS`` and lazily purged whenever the trash is read.
- Everything is recorded in ``ProjectVaultActivity`` (who, what, when), so the
  activity list covers both the screen and the assistant.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from django.db import transaction
from django.utils import timezone

from plane.db.models import (
    FileAsset,
    Project,
    ProjectVaultActivity,
    ProjectVaultFile,
    ProjectVaultFolder,
)

# How long a trashed item is kept before the lazy purge removes it for good.
VAULT_TRASH_DAYS = 30


class VaultError(Exception):
    """A domain error worth surfacing to a caller as an ``{error: ...}`` body."""

    def __init__(self, message: str, field: Optional[str] = None, status: int = 400):
        super().__init__(message)
        self.message = message
        self.field = field
        self.status = status


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def _folders(project: Project, *, include_deleted: bool = False):
    manager = ProjectVaultFolder.all_objects if include_deleted else ProjectVaultFolder.objects
    return manager.filter(project=project)


def _files(project: Project, *, include_deleted: bool = False):
    manager = ProjectVaultFile.all_objects if include_deleted else ProjectVaultFile.objects
    return manager.filter(project=project).select_related("asset")


def get_folder(project: Project, folder_id: Optional[str]):
    """A live folder by id (``None``/``""`` = root), or raise ``VaultError``."""
    if folder_id in (None, ""):
        return None
    folder = _folders(project).filter(id=folder_id).first()
    if folder is None:
        raise VaultError("Folder not found in this project", status=400)
    return folder


def _get_file(project: Project, file_id: str) -> ProjectVaultFile:
    file = _files(project).filter(id=file_id).first()
    if file is None:
        raise VaultError("File not found in this project", status=400)
    return file


def _descendant_folder_ids(folder: ProjectVaultFolder, include_deleted: bool = False) -> list:
    """Ids of every nested folder (live by default; all when ``include_deleted``)."""
    manager = ProjectVaultFolder.all_objects if include_deleted else ProjectVaultFolder.objects
    ids: list = []
    frontier = [folder.id]
    while frontier:
        children = list(manager.filter(parent_id__in=frontier).values_list("id", flat=True))
        if not children:
            break
        ids.extend(children)
        frontier = children
    return ids


# ---------------------------------------------------------------------------
# Name clashes
# ---------------------------------------------------------------------------


def _stem_ext(name: str) -> tuple[str, str]:
    if "." in name:
        stem, _, ext = name.rpartition(".")
        return stem, f".{ext}"
    return name, ""


def _taken_names(project: Project, parent_id: Optional[str], kind: str) -> set[str]:
    if kind == "folder":
        return set(_folders(project).filter(parent_id=parent_id).values_list("name", flat=True))
    return set(_files(project).filter(folder_id=parent_id).values_list("name", flat=True))


def _keep_both_name(name: str, taken: set[str]) -> str:
    stem, ext = _stem_ext(name)
    index = 2
    while True:
        candidate = f"{stem} ({index}){ext}"
        if candidate not in taken:
            return candidate
        index += 1


def resolve_clash(
    project: Project,
    parent: Optional[ProjectVaultFolder],
    kind: str,
    name: str,
    on_clash: str = "error",
    exclude_id: Optional[str] = None,
):
    """Resolve a potential name clash in one folder.

    Returns ``(name, conflict)``:
    - ``name`` is the final name to use, or ``None`` when the caller must *skip*.
    - ``conflict`` is the existing live file/folder to replace, or ``None``.

    ``on_clash`` is ``"error"`` (default), ``"keep_both"``, ``"replace"`` or
    ``"skip"``. Folder and file namespaces are independent (a file and a folder
    may share a name), matching the DB's separate uniqueness constraints.
    """
    name = (name or "").strip()
    parent_id = parent.id if parent else None
    if kind == "folder":
        conflict = _folders(project).filter(parent_id=parent_id, name=name)
    else:
        conflict = _files(project).filter(folder_id=parent_id, name=name)
    if exclude_id:
        conflict = conflict.exclude(pk=exclude_id)
    conflict = conflict.first()

    if conflict is None:
        return name, None
    if on_clash == "keep_both":
        taken = _taken_names(project, parent_id, kind)
        return _keep_both_name(name, taken), None
    if on_clash == "skip":
        return None, conflict
    if on_clash == "replace":
        return name, conflict
    raise VaultError(f"A {kind} named “{name}” already exists here", field="name")


def _replace_existing(project: Project, conflict, actor) -> None:
    """Soft-delete the conflicting live item so a replace can proceed."""
    now = timezone.now()
    if isinstance(conflict, ProjectVaultFolder):
        folder_ids = [conflict.id, *_descendant_folder_ids(conflict)]
        ProjectVaultFile.objects.filter(
            project=project, folder_id__in=folder_ids, deleted_at__isnull=True
        ).update(deleted_at=now)
        ProjectVaultFolder.objects.filter(id__in=folder_ids, deleted_at__isnull=True).update(deleted_at=now)
    else:
        ProjectVaultFile.objects.filter(pk=conflict.pk, deleted_at__isnull=True).update(
            deleted_at=now, updated_by=actor
        )
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.DELETED,
        ProjectVaultActivity.ItemType("folder" if isinstance(conflict, ProjectVaultFolder) else "file"),
        conflict.id,
        conflict.name,
        from_folder=conflict.parent if isinstance(conflict, ProjectVaultFolder) else conflict.folder,
    )


# ---------------------------------------------------------------------------
# Activity
# ---------------------------------------------------------------------------


def log_activity(
    project: Project,
    actor,
    verb: ProjectVaultActivity.Verb,
    item_type: ProjectVaultActivity.ItemType,
    item_id,
    item_name: str = "",
    *,
    from_name: str = "",
    to_name: str = "",
    from_folder: Optional[ProjectVaultFolder] = None,
    to_folder: Optional[ProjectVaultFolder] = None,
    count: int = 1,
    metadata: Optional[dict] = None,
) -> ProjectVaultActivity:
    return ProjectVaultActivity.objects.create(
        project=project,
        workspace=project.workspace,
        verb=verb,
        item_type=item_type,
        item_id=item_id,
        item_name=item_name or "",
        from_name=from_name or "",
        to_name=to_name or "",
        from_folder=from_folder,
        to_folder=to_folder,
        count=count,
        metadata=metadata or {},
        created_by=actor,
        updated_by=actor,
    )


# ---------------------------------------------------------------------------
# Item references
# ---------------------------------------------------------------------------


def _parse_ref(ref) -> tuple[str, str]:
    item_type = ref.get("type")
    item_id = str(ref.get("id")) if ref.get("id") else None
    if item_type not in ("file", "folder") or not item_id:
        raise VaultError("Each item needs a type (file|folder) and an id")
    return item_type, item_id


def resolve_live(project: Project, ref) -> tuple[str, object]:
    """A live file/folder from an item reference."""
    item_type, item_id = _parse_ref(ref)
    item = _get_file(project, item_id) if item_type == "file" else get_folder(project, item_id)
    return item_type, item


# ---------------------------------------------------------------------------
# Move
# ---------------------------------------------------------------------------


def _move_one(project: Project, actor, item_type: str, item, destination, on_clash: str) -> tuple[bool, str]:
    """Move a single live item into ``destination`` (``None`` = root).

    Returns ``(moved: bool, name)``; ``moved`` is False only for a skip.
    """
    if item_type == "folder":
        if destination is not None and (
            destination.id == item.id or destination.id in _descendant_folder_ids(item)
        ):
            raise VaultError("A folder cannot be moved inside itself", field="folder_id")
        name, conflict = resolve_clash(project, destination, "folder", item.name, on_clash, exclude_id=item.id)
        previous_parent = item.parent
    else:
        name, conflict = resolve_clash(project, destination, "file", item.name, on_clash, exclude_id=item.id)
        previous_parent = item.folder

    if name is None:
        return False, item.name
    if conflict is not None:
        _replace_existing(project, conflict, actor)

    item.updated_by = actor
    if item_type == "folder":
        item.parent = destination
        item.save(update_fields=["parent", "updated_by", "updated_at"])
    else:
        item.folder = destination
        dirty = ["folder", "updated_by", "updated_at"]
        if name != item.name:
            item.name = name
            dirty.append("name")
        item.save(update_fields=dirty)

    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.MOVED,
        ProjectVaultActivity.ItemType(item_type),
        item.id,
        name,
        from_folder=previous_parent,
        to_folder=destination,
    )
    return True, name


def move_items(
    project: Project, actor, items: list[dict], destination_id: Optional[str], on_clash: str = "error"
) -> dict:
    """Move many items into one folder, atomically."""
    destination = get_folder(project, destination_id)
    if destination is not None:
        for ref in items:
            if ref.get("type") == "folder" and str(ref.get("id")) == str(destination.id):
                raise VaultError("A folder cannot be moved inside itself", field="folder_id")

    moved, skipped = 0, 0
    with transaction.atomic():
        for ref in items:
            item_type, item = resolve_live(project, ref)
            ok, _name = _move_one(project, actor, item_type, item, destination, on_clash)
            if ok:
                moved += 1
            else:
                skipped += 1
    return {"moved": moved, "skipped": skipped}


# ---------------------------------------------------------------------------
# Rename
# ---------------------------------------------------------------------------


def rename_item(project: Project, actor, item_type: str, item_id: str, new_name: str, on_clash: str = "error") -> dict:
    """Rename a file or folder in place. Returns ``{renamed, from, to}`` or ``{renamed: False, skipped}``."""
    new_name = (new_name or "").strip()
    if not new_name:
        raise VaultError("A name is required", field="name")

    item = _get_file(project, item_id) if item_type == "file" else get_folder(project, item_id)
    parent = item.folder if item_type == "file" else item.parent
    kind = "file" if item_type == "file" else "folder"

    name, conflict = resolve_clash(project, parent, kind, new_name, on_clash, exclude_id=item.id)
    if name is None:
        return {"renamed": False, "skipped": True, "name": item.name}
    if conflict is not None:
        _replace_existing(project, conflict, actor)

    old_name = item.name
    item.name = name[:255]
    item.updated_by = actor
    item.save(update_fields=["name", "updated_by", "updated_at"])

    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.RENAMED,
        ProjectVaultActivity.ItemType(item_type),
        item.id,
        item.name,
        from_name=old_name,
        to_name=item.name,
        from_folder=parent,
    )
    return {"renamed": True, "from": old_name, "to": item.name}


def rename_items(project: Project, actor, operations: list[dict], on_clash: str = "error") -> dict:
    """Rename many items atomically, from ``{type, id, name}`` operations."""
    results = []
    with transaction.atomic():
        for op in operations:
            item_type, item_id = _parse_ref(op)
            results.append(rename_item(project, actor, item_type, item_id, op.get("name", ""), on_clash))
    return {"results": results}


# ---------------------------------------------------------------------------
# Delete (to trash) / restore / delete forever
# ---------------------------------------------------------------------------


def _soft_delete_file(project: Project, actor, file: ProjectVaultFile, now) -> None:
    ProjectVaultFile.objects.filter(pk=file.pk, deleted_at__isnull=True).update(deleted_at=now, updated_by=actor)
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.DELETED,
        ProjectVaultActivity.ItemType.FILE,
        file.id,
        file.name,
        from_folder=file.folder,
    )


def _soft_delete_folder(project: Project, actor, folder: ProjectVaultFolder, now) -> int:
    folder_ids = [folder.id, *_descendant_folder_ids(folder)]
    removed = ProjectVaultFile.objects.filter(
        project=project, folder_id__in=folder_ids, deleted_at__isnull=True
    ).update(deleted_at=now, updated_by=actor)
    ProjectVaultFolder.objects.filter(id__in=folder_ids, deleted_at__isnull=True).update(
        deleted_at=now, updated_by=actor
    )
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.DELETED,
        ProjectVaultActivity.ItemType.FOLDER,
        folder.id,
        folder.name,
        from_folder=folder.parent,
        count=len(folder_ids),
        metadata={"files": removed},
    )
    return removed


def delete_items(project: Project, actor, items: list[dict]) -> dict:
    """Soft-delete items (move to trash), atomically."""
    now = timezone.now()
    removed_files = 0
    with transaction.atomic():
        for ref in items:
            item_type, item_id = _parse_ref(ref)
            if item_type == "file":
                _soft_delete_file(project, actor, _get_file(project, item_id), now)
                removed_files += 1
            else:
                removed_files += _soft_delete_folder(project, actor, get_folder(project, item_id), now)
    return {"deleted": len(items), "files": removed_files}


def _purge_expired(project: Project) -> None:
    """Lazily hard-delete trashed items past their keep window."""
    cutoff = timezone.now() - timedelta(days=VAULT_TRASH_DAYS)
    files = list(
        _files(project, include_deleted=True).filter(deleted_at__isnull=False, deleted_at__lt=cutoff)
    )
    folders = list(
        _folders(project, include_deleted=True).filter(deleted_at__isnull=False, deleted_at__lt=cutoff)
    )
    # Folders may cover descendants that are also expired; delete files first so
    # a folder tombstone cannot leave dangling file rows behind.
    for file in files:
        asset_id = file.asset_id
        file.delete(soft=False)
        if asset_id:
            FileAsset.objects.filter(id=asset_id).delete()
    for folder in folders:
        ids = [folder.id, *_descendant_folder_ids(folder, include_deleted=True)]
        ProjectVaultFile.all_objects.filter(folder_id__in=ids).delete()
        ProjectVaultFolder.all_objects.filter(id__in=ids).delete()


def _top_level_trash(project: Project):
    folders = _folders(project, include_deleted=True).filter(deleted_at__isnull=False)
    files = _files(project, include_deleted=True).filter(deleted_at__isnull=False)
    live_folder_ids = set(_folders(project).values_list("id", flat=True)) | {None}
    top_folders = [f for f in folders if f.parent_id in live_folder_ids]
    top_files = [f for f in files if f.folder_id in live_folder_ids]
    return top_folders, top_files


def trash_items(project: Project) -> dict:
    """Top-level trash: folders whose parent is live, files whose folder is live.

    A folder delete also soft-deletes its whole subtree with one timestamp; those
    descendants are *not* listed again here — restoring the folder restores them.
    """
    _purge_expired(project)
    top_folders, top_files = _top_level_trash(project)

    folder_payloads = []
    for folder in top_folders:
        ids = [folder.id, *_descendant_folder_ids(folder, include_deleted=True)]
        file_count = ProjectVaultFile.all_objects.filter(folder_id__in=ids).count()
        folder_payloads.append(
            {
                "id": folder.id,
                "name": folder.name,
                "parent_id": folder.parent_id,
                "deleted_at": folder.deleted_at.isoformat() if folder.deleted_at else None,
                "files": file_count,
                "folders": len(ids) - 1,
            }
        )

    file_payloads = [
        {
            "id": file.id,
            "name": file.name,
            "folder_id": file.folder_id,
            "size": file.asset.size or 0 if file.asset_id else 0,
            "deleted_at": file.deleted_at.isoformat() if file.deleted_at else None,
        }
        for file in top_files
    ]

    return {"folders": folder_payloads, "files": file_payloads}


def _folder_via_all(project: Project, folder_id: Optional[str]) -> Optional[ProjectVaultFolder]:
    """A folder by id without the live-only filter (safe on trashed parents)."""
    if folder_id in (None, ""):
        return None
    return ProjectVaultFolder.all_objects.filter(id=folder_id, project=project).first()


def _restore_ancestor_chain(project: Project, actor, folder: Optional[ProjectVaultFolder]) -> None:
    """Recreate a folder's deleted ancestry (the chain nodes only), shallowest first."""
    if folder is None:
        return
    chain = []
    cursor_id: Optional[str] = folder.id
    seen = set()
    while cursor_id is not None and cursor_id not in seen:
        seen.add(cursor_id)
        node = ProjectVaultFolder.all_objects.filter(id=cursor_id).first()
        if node is None or node.deleted_at is None:
            break
        chain.append(node)
        cursor_id = node.parent_id
    for ancestor in reversed(chain):
        ProjectVaultFolder.all_objects.filter(pk=ancestor.pk).update(deleted_at=None)
        log_activity(
            project,
            actor,
            ProjectVaultActivity.Verb.RESTORED,
            ProjectVaultActivity.ItemType.FOLDER,
            ancestor.id,
            ancestor.name,
            from_folder=_folder_via_all(project, ancestor.parent_id),
        )


def _restore_folder_subtree(project: Project, actor, folder: ProjectVaultFolder) -> None:
    """Restore a folder and every deleted descendant (files and subfolders)."""
    ids = [folder.id, *_descendant_folder_ids(folder, include_deleted=True)]
    ProjectVaultFolder.all_objects.filter(id__in=ids).update(deleted_at=None)
    ProjectVaultFile.all_objects.filter(project=project, folder_id__in=ids).update(deleted_at=None)
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.RESTORED,
        ProjectVaultActivity.ItemType.FOLDER,
        folder.id,
        folder.name,
        from_folder=_folder_via_all(project, folder.parent_id),
        count=len(ids),
    )


def restore_items(project: Project, actor, items: list[dict]) -> dict:
    """Restore trashed items to their original place, recreating folders as needed."""
    restored = 0
    with transaction.atomic():
        for ref in items:
            item_type, item_id = _parse_ref(ref)
            if item_type == "folder":
                folder = ProjectVaultFolder.all_objects.filter(id=item_id, deleted_at__isnull=False).first()
                if folder is None:
                    raise VaultError("Trashed folder not found", status=404)
                _restore_ancestor_chain(project, actor, folder.parent)
                _restore_folder_subtree(project, actor, folder)
            else:
                file = ProjectVaultFile.all_objects.filter(id=item_id, deleted_at__isnull=False).first()
                if file is None:
                    raise VaultError("Trashed file not found", status=404)
                containing = _folder_via_all(project, file.folder_id)
                if containing is not None and containing.deleted_at is not None:
                    _restore_ancestor_chain(project, actor, containing)
                ProjectVaultFile.all_objects.filter(pk=file.pk).update(deleted_at=None, updated_by=actor)
                log_activity(
                    project,
                    actor,
                    ProjectVaultActivity.Verb.RESTORED,
                    ProjectVaultActivity.ItemType.FILE,
                    file.id,
                    file.name,
                    from_folder=containing,
                )
            restored += 1
    return {"restored": restored}


def _hard_delete_file_rows(project: Project, file_ids: list) -> None:
    asset_ids = list(ProjectVaultFile.all_objects.filter(id__in=file_ids).values_list("asset_id", flat=True))
    ProjectVaultFile.all_objects.filter(id__in=file_ids).delete()
    # Clean the orphaned asset rows; their storage bytes follow the same rule as
    # every other hard-deleted attachment.
    FileAsset.objects.filter(id__in=[a for a in asset_ids if a]).delete()


def delete_forever_items(project: Project, actor, items: list[dict]) -> dict:
    """Permanently remove trashed items (and, for folders, their whole subtree)."""
    removed = 0
    with transaction.atomic():
        for ref in items:
            item_type, item_id = _parse_ref(ref)
            if item_type == "file":
                file = ProjectVaultFile.all_objects.filter(id=item_id, deleted_at__isnull=False).first()
                if file is None:
                    raise VaultError("Trashed file not found", status=404)
                _hard_delete_file_rows(project, [file.id])
                log_activity(
                    project,
                    actor,
                    ProjectVaultActivity.Verb.DELETED_FOREVER,
                    ProjectVaultActivity.ItemType.FILE,
                    file.id,
                    file.name,
                )
            else:
                folder = ProjectVaultFolder.all_objects.filter(id=item_id, deleted_at__isnull=False).first()
                if folder is None:
                    raise VaultError("Trashed folder not found", status=404)
                ids = [folder.id, *_descendant_folder_ids(folder, include_deleted=True)]
                file_ids = list(
                    ProjectVaultFile.all_objects.filter(folder_id__in=ids).values_list("id", flat=True)
                )
                _hard_delete_file_rows(project, file_ids)
                ProjectVaultFolder.all_objects.filter(id__in=ids).delete()
                log_activity(
                    project,
                    actor,
                    ProjectVaultActivity.Verb.DELETED_FOREVER,
                    ProjectVaultActivity.ItemType.FOLDER,
                    folder.id,
                    folder.name,
                    count=len(ids),
                )
            removed += 1
    return {"deleted_forever": removed}


def empty_trash(project: Project, actor) -> dict:
    """Permanently remove everything in the trash."""
    _purge_expired(project)
    top_folders, top_files = _top_level_trash(project)
    all_folders = list(_folders(project, include_deleted=True).filter(deleted_at__isnull=False))

    with transaction.atomic():
        ids = [folder.id for folder in top_folders]
        ids += [i for folder in top_folders for i in _descendant_folder_ids(folder, include_deleted=True)]
        # Hard-delete files belonging to trashed folders, then the trashed files at live roots.
        _hard_delete_file_rows(
            project, list(ProjectVaultFile.all_objects.filter(folder_id__in=ids).values_list("id", flat=True))
        )
        _hard_delete_file_rows(project, [f.id for f in top_files])
        ProjectVaultFolder.all_objects.filter(deleted_at__isnull=False).delete()

    count = len(all_folders) + len(top_files)
    if count:
        log_activity(
            project,
            actor,
            ProjectVaultActivity.Verb.DELETED_FOREVER,
            ProjectVaultActivity.ItemType.FOLDER,
            None,
            "vault trash",
            count=count,
            metadata={"emptied_trash": True},
        )
    return {"emptied": count}


# ---------------------------------------------------------------------------
# Register a file (upload handshake completion)
# ---------------------------------------------------------------------------


def register_file(
    project: Project,
    actor,
    asset: FileAsset,
    name: str,
    folder_id: Optional[str],
    on_clash: str = "error",
) -> dict:
    """Create a vault file row for an uploaded asset, resolving a name clash.

    Returns ``{file, skipped}`` where ``file`` is the created ``ProjectVaultFile``
    or ``None`` for a skip, and ``skipped`` a bool.
    """
    folder = get_folder(project, folder_id)
    final_name, conflict = resolve_clash(project, folder, "file", name, on_clash)
    if final_name is None:
        # Skip: the orphaned asset is cleared by the caller.
        return {"file": None, "skipped": True}

    with transaction.atomic():
        if conflict is not None:
            _replace_existing(project, conflict, actor)
        asset.entity_identifier = str(folder.id) if folder else ""
        asset.save(update_fields=["entity_identifier"])
        file = ProjectVaultFile.objects.create(
            project=project,
            workspace=project.workspace,
            folder=folder,
            asset=asset,
            name=final_name[:255],
            created_by=actor,
            updated_by=actor,
        )
        log_activity(
            project,
            actor,
            ProjectVaultActivity.Verb.UPLOADED,
            ProjectVaultActivity.ItemType.FILE,
            file.id,
            file.name,
            from_folder=folder,
        )
    return {"file": file, "skipped": False}


# ---------------------------------------------------------------------------
# Duplicate
# ---------------------------------------------------------------------------


def _duplicate_name(project: Project, parent, kind: str, name: str) -> str:
    stem, ext = _stem_ext(name)
    base = f"{stem} (copy){ext}"
    taken = _taken_names(project, parent.id if parent else None, kind)
    return base if base not in taken else _keep_both_name(base, taken)


def _copy_asset(project: Project, source: FileAsset, actor) -> FileAsset:
    return FileAsset.objects.create(
        attributes=dict(source.attributes or {}),
        asset=source.asset.name,
        user=actor,
        created_by=actor,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=project.workspace,
        size=source.size,
        is_uploaded=source.is_uploaded,
        storage_metadata=dict(source.storage_metadata or {}),
    )


def duplicate_file(project: Project, actor, file_id: str) -> dict:
    file = _get_file(project, file_id)
    name = _duplicate_name(project, file.folder, "file", file.name)
    new_asset = _copy_asset(project, file.asset, actor)
    copy = ProjectVaultFile.objects.create(
        project=project,
        workspace=project.workspace,
        folder=file.folder,
        asset=new_asset,
        name=name,
        description=file.description,
        sort_order=file.sort_order + 10000,
        created_by=actor,
    )
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.DUPLICATED,
        ProjectVaultActivity.ItemType.FILE,
        copy.id,
        copy.name,
        from_folder=copy.folder,
        metadata={"source_id": str(file.id)},
    )
    return {"duplicated": str(copy.id), "name": copy.name}


def duplicate_folder(project: Project, actor, folder_id: str) -> dict:
    folder = get_folder(project, folder_id)
    with transaction.atomic():
        new_id = _duplicate_folder_tree(project, actor, folder, folder.parent)
    return {"duplicated": new_id, "name": folder.name}


def _duplicate_folder_tree(project: Project, actor, folder: ProjectVaultFolder, new_parent) -> str:
    name = _duplicate_name(project, new_parent, "folder", folder.name)
    copy = ProjectVaultFolder.objects.create(
        project=project,
        workspace=project.workspace,
        parent=new_parent,
        name=name,
        sort_order=folder.sort_order + 10000,
        created_by=actor,
    )
    for child in _folders(project).filter(parent=folder).order_by("sort_order", "name"):
        _duplicate_folder_tree(project, actor, child, copy)
    for file in _files(project).filter(folder=folder).order_by("sort_order", "name"):
        new_asset = _copy_asset(project, file.asset, actor)
        ProjectVaultFile.objects.create(
            project=project,
            workspace=project.workspace,
            folder=copy,
            asset=new_asset,
            name=file.name,
            description=file.description,
            sort_order=file.sort_order,
            created_by=actor,
        )
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.DUPLICATED,
        ProjectVaultActivity.ItemType.FOLDER,
        copy.id,
        copy.name,
        from_folder=copy.parent,
        metadata={"source_id": str(folder.id)},
    )
    return str(copy.id)


# ---------------------------------------------------------------------------
# Reorder ("My order")
# ---------------------------------------------------------------------------


def reorder_items(
    project: Project, actor, folder_id: Optional[str], folder_ids: list[str], file_ids: list[str]
) -> dict:
    """Persist the client's "My order" for one folder.

    Folders and files keep separate sequences (folders always render above files);
    each provided id is placed at its index in that sequence.
    """
    folder = get_folder(project, folder_id)
    parent_id = folder.id if folder else None
    with transaction.atomic():
        for index, fid in enumerate(folder_ids):
            ProjectVaultFolder.objects.filter(id=fid, project=project, parent_id=parent_id).update(
                sort_order=index * 10000
            )
        for index, fid in enumerate(file_ids):
            ProjectVaultFile.objects.filter(id=fid, project=project, folder_id=parent_id).update(
                sort_order=index * 10000
            )
    log_activity(
        project,
        actor,
        ProjectVaultActivity.Verb.REORDERED,
        ProjectVaultActivity.ItemType.FOLDER,
        folder.id if folder else None,
        folder.name if folder else "/",
        to_folder=folder,
        count=len(folder_ids) + len(file_ids),
    )
    return {"folders": len(folder_ids), "files": len(file_ids)}
# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""File assets for the Copilot's comment and page attachments.

The app already stores every file a comment box or a page editor inserts as a
``FileAsset``: a comment upload is ``entity_type=COMMENT_DESCRIPTION`` bound to
the ``comment_id``, and a page upload is ``entity_type=PAGE_DESCRIPTION`` bound
to the ``page_id`` (see ``plane.app.views.asset.v2.WorkspaceFileAssetEndpoint``).
The editor then references the file by ``${asset_url}`` inside an
``<image-component>`` (or an ``<img src>``).

The Copilot reuses that exact flow instead of inventing a parallel storage
path: the bytes come from whatever file the user named (a vault file or a chat
attachment), and the helper here creates the same ``FileAsset`` row the upload
endpoint would have created, pointing at the *same* stored bytes — no copy is
made, exactly like ``add_work_item_attachment`` already does for issue
attachments. The asset is readable through the app's normal asset download
route, so the inserted markup renders in the editor for every member.
"""

from __future__ import annotations

import re
from typing import Optional

from plane.db.models import FileAsset, IssueComment, Page

#: The editor's asset URL, ``/api/assets/v2/workspaces/<ws>/projects/<id>/<asset_id>/``.
_ASSET_URL_RE = re.compile(r"/assets/v2/workspaces/[^/\"]+/projects/[^/\"]+/([0-9a-f-]{36})/")


#: The stored file a caller named, ready to become a ``FileAsset``.
FILE_SOURCES = ("vault", "chat")


def _file_from_vault(project, path: str) -> dict:
    from plane.utils import copilot_vault

    info = copilot_vault.vault_file_asset(project, path or "")
    if info.get("error"):
        return info
    if not info.get("asset_key"):
        return {"error": "That vault file has no stored bytes."}
    return info


def _file_from_chat(user, slug: str, attachment_id: str) -> dict:
    from plane.utils import copilot_attachment

    info = copilot_attachment.attachment_asset(user, slug, attachment_id or "")
    if info.get("error"):
        return info
    if not info.get("asset_key"):
        return {"error": "That chat attachment has no stored file."}
    return info


def resolve_file(user, slug: str, project, source: str, *, vault_path: str = "", attachment_id: str = "") -> dict:
    """Name / type / size / storage key of the file the caller named.

    ``source`` is ``"vault"`` (a project vault path) or ``"chat"`` (a file the
    user dropped into the chat). Anything else is refused by name so the model
    corrects itself instead of silently attaching the wrong file.
    """
    if source == "vault":
        return _file_from_vault(project, vault_path)
    if source == "chat":
        return _file_from_chat(user, slug, attachment_id)
    return {"error": "source must be 'vault' or 'chat'"}


def _create_asset(
    user,
    project,
    info: dict,
    entity_type: str,
    **entity_fields,
) -> FileAsset:
    """The ``FileAsset`` the app's upload endpoint would create for these bytes.

    The ``workspace/<hex>-<name>`` key mirrors ``WorkspaceFileAssetEndpoint``,
    and the entity field (``comment_id`` / ``page_id``) mirrors
    ``get_entity_id_field`` so the app's asset download route resolves it.
    """
    from uuid import uuid4

    from plane.utils.path_validator import sanitize_filename

    name = sanitize_filename(info["name"]) or "file"
    asset_key = f"{project.workspace_id}/{uuid4().hex}-{name}"
    return FileAsset.objects.create(
        attributes={"name": name, "type": info["type"], "size": info["size"]},
        asset=asset_key,
        size=info["size"] or 0,
        user=user,
        workspace=project.workspace,
        project=project,
        entity_type=entity_type,
        created_by=user,
        # The bytes already exist in internal storage (they came from the vault
        # or a chat upload), so the asset is complete the moment it is linked.
        is_uploaded=True,
        **entity_fields,
    )


def comment_attachment(user, project, comment: IssueComment, info: dict) -> Optional[FileAsset]:
    """Link a stored file to a work item comment, as the comment box's upload does."""
    return _create_asset(
        user,
        project,
        info,
        FileAsset.EntityTypeContext.COMMENT_DESCRIPTION,
        comment_id=comment.id,
    )


def page_attachment(user, project, page: Page, info: dict) -> Optional[FileAsset]:
    """Link a stored file to a page, as the page editor's upload does."""
    return _create_asset(
        user,
        project,
        info,
        FileAsset.EntityTypeContext.PAGE_DESCRIPTION,
        page_id=page.id,
    )


def asset_reference(asset: FileAsset) -> dict:
    """The id, URL and markup the editor uses to show an attached file."""
    attributes = asset.attributes or {}
    return {
        "asset_id": str(asset.id),
        "url": asset.asset_url,
        "name": attributes.get("name") or "",
        "type": attributes.get("type") or "",
    }


def page_asset_markup(asset: FileAsset) -> str:
    """The ``<image-component>`` the page editor stores for an uploaded image.

    Exactly the node shape the editor emits (``src`` = the asset URL, with the
    editor's default sizing), so the attachment renders in the page like any
    other inserted image.
    """
    url = asset.asset_url or ""
    name = (asset.attributes or {}).get("name") or "attachment"
    return (
        f'<image-component id="{asset.id}" src="{url}" width="35%" height="auto" '
        f'aspectratio="1.5" alignment="center" data-node-type="image-component" '
        f'title="{name}"></image-component>'
    )


def page_asset_ids(page: Page) -> set[str]:
    """The ids of page files that an undo must not delete by accident.

    A page body can reference an asset more than once; the ids still present
    in the body belong to the page, not to the block being removed.
    """
    return set(_ASSET_URL_RE.findall(page.description_html or ""))


def page_assets(page: Page) -> list[FileAsset]:
    """The page's stored files (``PAGE_DESCRIPTION`` assets bound to the page)."""
    return list(
        FileAsset.objects.filter(
            page_id=page.id,
            entity_type=FileAsset.EntityTypeContext.PAGE_DESCRIPTION,
            is_deleted=False,
        ).order_by("created_at")
    )

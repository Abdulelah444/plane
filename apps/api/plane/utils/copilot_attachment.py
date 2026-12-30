# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Chat attachments for the Copilot.

A file dropped into the chat is stored as a ``FileAsset`` with
``entity_type=COPILOT_ATTACHMENT``, scoped to the workspace and owned by whoever
uploaded it. The assistant reads its text through ``read_attachment`` exactly
like a vault file (``extract_text`` + paging), and — with approval — can save the
same bytes into the vault or attach them to a work item, without re-reading the
public URL: the bytes come from the *internal* storage client.
"""

from __future__ import annotations

from typing import Optional

from plane.db.models import FileAsset
from plane.utils.copilot_text import current_result_cap, page_into
from plane.utils.source_extraction import ExtractionError, add_hidden_content_meta, extract_text, extract_text_with_meta


def resolve(user, slug: str, attachment_id: str) -> Optional[FileAsset]:
    """The caller's own chat attachment in this workspace, or ``None``.

    Scoped by the owner and workspace so one turn can never reach a file someone
    else uploaded, and never a file from another workspace. Deleted or
    not-fully-uploaded assets are refused the same as the vault does.
    """
    if not attachment_id:
        return None
    try:
        return FileAsset.objects.filter(
            pk=attachment_id,
            workspace__slug=slug,
            user=user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            is_deleted=False,
            is_uploaded=True,
        ).first()
    except Exception:  # noqa: BLE001 - a bad UUID must resolve to "not found"
        return None


def resolve_by_id(slug: str, attachment_id: str) -> Optional[FileAsset]:
    """A chat attachment in this workspace by id alone, or ``None``.

    Used only to *name* an attachment in a step line, where there is no acting
    user to scope by. It is never used to read bytes: :func:`resolve` stays the
    gate for content.
    """
    if not attachment_id:
        return None
    try:
        return FileAsset.objects.filter(
            pk=attachment_id,
            workspace__slug=slug,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            is_deleted=False,
        ).first()
    except Exception:  # noqa: BLE001 - a bad UUID must resolve to "not found"
        return None


def read_bytes(asset: FileAsset) -> Optional[bytes]:
    """The stored bytes of an attachment, through the internal storage client."""
    from plane.settings.storage import S3Storage, StorageUnavailable

    try:
        storage = S3Storage(request=None)
        return storage.get_object_content(asset.asset.name)
    except StorageUnavailable:
        return None


def attachment_asset(user, slug: str, attachment_id: str) -> dict:
    """Name / type / size / storage key of one chat attachment.

    Used by write tools (``add_work_item_attachment``) to create a new
    ``FileAsset`` pointing at the same stored bytes without re-reading them.
    """
    asset = resolve(user, slug, attachment_id)
    if asset is None:
        return {"error": "That chat attachment could not be found."}
    attributes = asset.attributes or {}
    return {
        "name": attributes.get("name") or "attachment",
        "type": attributes.get("type") or "",
        "size": asset.size or 0,
        "asset_key": asset.asset.name if asset.asset else None,
    }


def read_attachment(
    user,
    slug: str,
    attachment_id: str,
    section: Optional[str] = None,
    cursor: Optional[str] = None,
    offset: int = 0,
) -> dict:
    """An attachment's extracted text, paged with an outline, section and cursor."""
    asset = resolve(user, slug, attachment_id)
    if asset is None:
        return {"error": "That chat attachment could not be found."}

    content = read_bytes(asset)
    if content is None:
        return {"error": "The stored file could not be found."}

    attributes = asset.attributes or {}
    name = attributes.get("name") or "attachment"
    content_type = (attributes.get("type") or "").split(";")[0].strip()
    # A pasted-text attachment is already plain UTF-8 text: read it whole, never
    # through the file-extraction cap, so a long paste keeps its last line.
    if attributes.get("pasted_text"):
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            text = content.decode("utf-8", errors="replace")
        payload = {
            "name": name,
            "type": content_type,
            "characters": len(text),
            "truncated_on_extract": False,
        }
        return page_into(
            payload,
            text,
            "text",
            section=section,
            cursor=cursor,
            offset=None if cursor else int(offset or 0),
            cap=current_result_cap(),
        )
    try:
        text, truncated, meta = extract_text_with_meta(name=name, data=content)
    except ExtractionError as exc:
        return {"error": exc.message, "type": content_type, "name": name}

    payload = {
        "name": name,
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
        offset=None if cursor else int(offset or 0),
        cap=current_result_cap(),
    )


def read_attachment_full_text(user, slug: str, attachment_id: str) -> Optional[str]:
    """An attachment's full extracted text, unpaged, for structure extraction.

    Returns ``None`` when the attachment cannot be found or read; the caller
    turns that into its own error. Unlike :func:`read_attachment`, this never
    pages, so a caller that needs every heading gets the whole document.
    """
    asset = resolve(user, slug, attachment_id)
    if asset is None:
        return None
    content = read_bytes(asset)
    if content is None:
        return None
    attributes = asset.attributes or {}
    name = attributes.get("name") or "attachment"
    try:
        text, _ = extract_text(name=name, data=content)
    except ExtractionError:
        return None
    return text

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Where an interactive HTML document lives: inside its block, or in the Vault.

One rule, no tiers to explain to anyone:

* up to :data:`INLINE_DOCUMENT_LIMIT` of document source, the document is stored
  **inline** in the block's ``data-block-data`` payload (``html``);
* above it, the document is written to the **project Vault** and the block holds
  a **reference** (``ref: "vault:<file_id>"``) instead.

Both render in the same sandboxed frame; the only difference is where the source
comes from. The threshold exists because a multi-page document is far too large
to repeat inside every save, search hit and export of the work item it sits in.

Why a reference is safe to store as text: the sanitizer treats ``data-block-data``
as an attribute value and never descends into its JSON (see
``TestHtmlDocumentInAttribute`` in ``tests/unit/utils/test_template_section_sanitizer.py``),
so a payload carrying a file id survives a save exactly like one carrying source.

The pointed-at document is served by the endpoint that already exists for vault
HTML — ``ProjectVaultHtmlDocumentEndpoint`` (``app/views/vault.py``), which adds
the storage shim and a strict CSP and lets the frame's own ``#fragment``
navigation work — so there is no second preview path here.
"""

from __future__ import annotations

import re
from typing import Optional

#: Document source up to this many bytes stays inline in the block.
INLINE_DOCUMENT_LIMIT = 64 * 1024

#: The prefix every Vault reference carries, so a stray string in ``ref`` is not
#: mistaken for a file id.
REF_PREFIX = "vault:"

#: The folder a generated document is written to. A fixed, obvious place: it is
#: the project's Vault, and a person looking for "that page the copilot made"
#: has one place to look.
DOCUMENT_FOLDER = "/Visuals"

#: A vault file id, as the app writes it.
_FILE_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

#: Characters a file name may not carry, on any of the platforms a vault is
#: downloaded to.
_UNSAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def document_bytes(source: str) -> int:
    """The size of a document's source, in UTF-8 bytes."""
    return len((source or "").encode("utf-8"))


def is_inline(source: str) -> bool:
    """``True`` when a document this size is stored in its block."""
    return document_bytes(source) <= INLINE_DOCUMENT_LIMIT


def vault_ref(file_id) -> str:
    """The ``ref`` value for a vault file."""
    return f"{REF_PREFIX}{file_id}"


def parse_ref(ref) -> Optional[str]:
    """The file id inside a reference, or ``None`` when it is not one."""
    if not isinstance(ref, str):
        return None
    text = ref.strip()
    if not text.startswith(REF_PREFIX):
        return None
    file_id = text[len(REF_PREFIX) :].strip()
    return file_id if _FILE_ID_RE.match(file_id) else None


def document_file_name(title: str, *, extension: str = "html") -> str:
    """A vault file name for a generated document.

    Readable and safe: the block's caption/title if it has one, otherwise a
    neutral name. Never empty, never path-like, never over the column's length.
    """
    stem = _UNSAFE_NAME_RE.sub(" ", (title or "").strip()).strip(" .")
    stem = re.sub(r"\s+", " ", stem)[:120].strip(" .")
    if not stem:
        stem = "Visual"
    if stem.lower().endswith(f".{extension}"):
        return stem
    return f"{stem}.{extension}"


def store_document(project, source: str, *, title: str = "", user) -> dict:
    """Write a document to the project's Vault and return its reference payload.

    Returns ``{"ref", "name"}`` on success, or ``{"error": "<sentence>"}`` when
    the document could not be stored — a caller must treat an error as a failed
    write, never as "carry on with no visual".

    Nothing here builds a second storage path: it goes through
    :func:`plane.utils.copilot_vault.vault_save_file`, the same writer the
    copilot's own ``vault_save_file`` tool uses, so the file lands in the same
    bucket, with the same activity log entry and the same clash rules.
    """
    from plane.utils import copilot_vault

    # The folder is where generated documents collect; create it on first use
    # rather than failing a save because nobody made a folder by hand.
    folder = copilot_vault.vault_create_folder(project, DOCUMENT_FOLDER, user)
    if isinstance(folder, dict) and "error" in folder:
        return {"error": folder["error"].rstrip(".") + "."}

    name = document_file_name(title)
    saved = copilot_vault.vault_save_file(
        project,
        DOCUMENT_FOLDER,
        name,
        user,
        text=source,
        content_type="text/html; charset=utf-8",
        description="An interactive document from the Copilot.",
    )
    if "error" in saved:
        return {"error": saved["error"].rstrip(".") + "."}

    # `vault_save_file` reports the path it wrote. The ref needs the file id, so
    # read the row back by the path it just reported — never by the name we
    # asked for, which a clash may have changed.
    info = copilot_vault.vault_file_info(project, saved["saved"])
    file_id = _file_id_at(project, saved["saved"])
    if "error" in info or file_id is None:
        return {"error": "The document was saved but could not be linked to its block."}
    return {"ref": vault_ref(file_id), "name": info["name"]}


def _file_id_at(project, path: str) -> Optional[str]:
    """The id of the live vault file at ``path``."""
    from plane.db.models import ProjectVaultFile
    from plane.utils import copilot_vault

    folder_path, _, name = (path or "").strip().strip("/").rpartition("/")
    folder = copilot_vault.resolve_folder(project, folder_path) if folder_path else None
    if isinstance(folder, str):
        return None
    file = (
        ProjectVaultFile.objects.filter(project=project, folder=folder, name=name, deleted_at__isnull=True)
        .only("id")
        .first()
    )
    return str(file.id) if file is not None else None

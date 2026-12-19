/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { VaultService } from "@plane/services";
import type { TVaultFile } from "@plane/types";
// components
import { classifyFileKind } from "@/components/vault/file-classify";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// utils
import { documentOutline, firstPageOf, type TDocumentOutlineEntry } from "@/utils/copilot-document-outline";

const vaultService = new VaultService();

/** Text-like kinds the content endpoint serves; for others the model pages server-side. */
const TEXT_KINDS = new Set(["html", "markdown", "code", "csv", "text"]);

/** How much of the document's text the context layer carries as its "first page". */
const VAULT_FILE_PAGE_CHARS = 4000;

/** Cap the outline so a document with hundreds of headings never floods the budget. */
const MAX_OUTLINE_ENTRIES = 60;

type TDocumentSummary = {
  outline: TDocumentOutlineEntry[];
  text: string;
  totalChars: number;
  truncated: boolean;
};

const emptyDocument = (): TDocumentSummary => ({ outline: [], text: "", totalChars: 0, truncated: false });

const vaultPath = (parentPath: string, name: string): string => `${parentPath.replace(/\/+$/, "")}/${name}`;

/**
 * The Copilot context item for an open vault file, as deep as the document
 * itself: its vault ``path`` and ``project_id`` (so the model can page it with
 * ``vault_read_file``), plus the outline of its headings and a first page of
 * text. The frontend mirrors the backend outline so a ``section`` id lines up
 * with what ``vault_read_file`` returns.
 *
 * Only text-like files are read client-side (Markdown, HTML, JSON, CSV, code,
 * plain text); for PDFs, images and other kinds the outline is empty but the
 * path and project id still travel, so the model can page the file server-side.
 */
export const useVaultFileScreenContext = (
  file: TVaultFile | null | undefined,
  workspaceSlug: string,
  projectId: string,
  parentPath: string
): TCopilotContextInput | null => {
  const [doc, setDoc] = useState<TDocumentSummary>(emptyDocument());

  const fileId = file?.id ?? null;
  const fileName = file?.name ?? "";
  const fileType = file?.file_type ?? null;

  useEffect(() => {
    let cancelled = false;
    if (fileId === null) {
      setDoc(emptyDocument());
      return () => {
        cancelled = true;
      };
    }

    setDoc(emptyDocument());
    if (!TEXT_KINDS.has(classifyFileKind(fileName, fileType))) {
      return () => {
        cancelled = true;
      };
    }

    vaultService
      .fetchContent(workspaceSlug, projectId, fileId)
      .then((result) => {
        if (cancelled) return;
        const text = result.content;
        setDoc({
          outline: documentOutline(text).slice(0, MAX_OUTLINE_ENTRIES),
          text: firstPageOf(text, VAULT_FILE_PAGE_CHARS),
          totalChars: text.length,
          truncated: text.length > VAULT_FILE_PAGE_CHARS || result.truncated,
        });
        return undefined;
      })
      .catch(() => {
        if (!cancelled) setDoc(emptyDocument());
      });
    return () => {
      cancelled = true;
    };
  }, [fileId, fileName, fileType, projectId, workspaceSlug]);

  if (!file) return null;

  return {
    type: "vault_file",
    id: file.id,
    title: file.name,
    name: file.name,
    project_id: projectId,
    path: vaultPath(parentPath, file.name),
    size: file.size,
    file_type: file.file_type,
    outline: doc.outline,
    text: doc.text,
    total_chars: doc.totalChars,
    truncated: doc.truncated,
  };
};

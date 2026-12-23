/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo } from "react";
// plane imports
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import { useTranslation } from "@plane/i18n";
import { AiStar1Outline } from "@makeplane/propel/icons";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import type { TInlineEditDialogProps } from "@/hooks/use-inline-edit";
import { useInlineEdit } from "@/hooks/use-inline-edit";

/**
 * The inline AI edits for one writing surface: the same review dialog the work
 * item's description and a page body use (`InlineEditDialog`), wired to the
 * editor the host renders, so every place a person writes offers the same
 * Improve / Shorten / Fix / Translate / Ask AI flow, from the selection bar and
 * from the right-click menu, with "Run in background" handing long asks to the
 * Copilot panel.
 *
 * The host owns the editor's ref (it inserts the accepted HTML itself), so it
 * passes a reader for the document text. `targetLabel` names where a draft goes
 * ("a comment"), which is what the dialog says and what a background request
 * records as its destination.
 *
 * Spread `aiHandler` into the editor and the result *after* it into
 * `selectionActions`, and render the dialog once beside the editor:
 *
 * ```tsx
 * const inline = useSurfaceInlineEdit({ workspaceSlug, targetLabel: "a comment",
 *   getDocument: () => editorRef.current?.getDocumentText() ?? "" });
 * <LiteTextEditor aiHandler={inline.aiHandler} selectionActions={{ ...selectionActions, ...inline.selectionActions }} … />
 * <InlineEditDialog {...inline.dialogProps} />
 * ```
 */
export function useSurfaceInlineEdit(params: {
  workspaceSlug: string;
  /** Where a draft goes, e.g. "a comment" or "a work item description". */
  targetLabel: string;
  /** The surface's text, read at request time (null while the editor is not ready). */
  getDocument: () => string | null;
}) {
  const { workspaceSlug, targetLabel, getDocument } = params;
  const { t } = useTranslation();
  const { onInlineEdit, dialogProps } = useInlineEdit(workspaceSlug);
  const { surfaces } = useCopilot();

  const inlineEdit = useCallback(
    async ({ task, prompt, selection, document, tone, language }: Parameters<typeof onInlineEdit>[0]) => {
      // The editor sends the document it already has; reading it again here keeps
      // a host that renders several editors from sending the wrong one.
      const text = getDocument();
      return await onInlineEdit({
        task,
        prompt,
        selection,
        document: text ?? document,
        tone,
        language,
        // The review dialog can hand the request to the Copilot; nothing else can.
        allowBackground: true,
        targetLabel,
        // ``continue`` appends, so there is nothing to replace or diff.
        original: task === "continue" ? undefined : (selection ?? undefined),
      });
    },
    [onInlineEdit, getDocument, targetLabel]
  );

  const aiHandler = useMemo(() => ({ onInlineEdit: inlineEdit }), [inlineEdit]);

  /**
   * Both entry points, built here so neither is wired without the other: the
   * selection bar's AI actions and the right-click menu's "AI edit" row open the
   * *same* review dialog — the row simply starts the free-form ask, so a person
   * can describe the edit the fixed buttons do not cover.
   */
  const selectionActions = useMemo(
    () =>
      surfaces.inlineEntries
        ? {
            aiEditMenuItem: (): TContextMenuItem => ({
              key: "ai-edit",
              title: t("copilot.inline_dialog.menu_item"),
              icon: AiStar1Outline,
              action: () => void inlineEdit({ task: "custom", document: getDocument() ?? undefined }),
            }),
          }
        : {},
    [surfaces.inlineEntries, inlineEdit, getDocument, t]
  );

  return { aiHandler, selectionActions, dialogProps: dialogProps satisfies TInlineEditDialogProps };
}

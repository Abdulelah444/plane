/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo, useState } from "react";
// plane imports
import type { TEditorSelectionActions, TSelectionAI, TSelectionSuggestionHandlers } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
// local imports
import { checkPrompt, proposePrompt } from "@/components/copilot/selection-prompts";
import { selectionSuggestionsPort } from "@/components/copilot/selection-suggestions-port";

/** What the AI dropdown is told about the document the selection sits in. */
export type TSelectionDocument = {
  type: string;
  title: string;
  state?: string;
  surface?: string;
};

/**
 * The editor's AI selection dropdown, wired to the app.
 *
 * One hook, one object, handed to a writing surface's editor as
 * `aiHandler.selectionAI`. It answers the editor's three questions:
 *
 * 1. *What is this document?* — the work item, page or comment the selection is
 *    in, its title, and (for a work item) its state.
 * 2. *Where does a suggestion come from?* — the workspace's own endpoint, with
 *    the app's Copilot panel behind each kind: `edit` streams the review draft,
 *    `answer` opens the Copilot with the question asked, `check` asks it to
 *    compare and report, and `do` asks it to propose a change on an approval
 *    card.
 * 3. *Is it on?* — the person's "AI suggestions on selected text" setting. Off
 *    leaves the text box and "More", and nothing is sent to a model.
 *
 * The handlers are kept in a ref so the object the editor holds never changes
 * identity while the surface re-renders.
 */
export function useSelectionAI(params: {
  workspaceSlug: string;
  document: TSelectionDocument;
  /** The streaming review dialog, as `useSurfaceInlineEdit` builds it. */
  onInlineEdit?: (
    args: Parameters<NonNullable<TSelectionSuggestionHandlers["onInlineEdit"]>>[0]
  ) => Promise<string | null>;
  /**
   * How a "Do" suggestion is carried out on a surface that can anchor a comment to
   * the selection: the returned prompt asks the Copilot for the comment's text, and
   * an approved draft becomes an anchored comment on the quoted selection. A surface
   * without it has "Do" propose the change on an approval card instead.
   */
  writeCommentPrompt?: (instruction: string) => string;
}): TSelectionAI {
  const { workspaceSlug, document, onInlineEdit, writeCommentPrompt } = params;
  const { t } = useTranslation();
  const { focus, selectionSuggestionsEnabled } = useCopilot();
  const copilotContextStore = useCopilotContextStore();

  const documentInfo = useMemo(
    () => ({
      type: document.type,
      title: document.title.trim(),
      state: document.state,
      surface: document.surface,
    }),
    [document.type, document.title, document.state, document.surface]
  );

  const port = useMemo(() => selectionSuggestionsPort(workspaceSlug), [workspaceSlug]);

  /**
   * Ask the Copilot a question about the selection: the text becomes its text
   * context and the question is already written into the input.
   */
  const askCopilot = useCallback(
    (text: string, question: string) => {
      copilotContextStore.setTextSelection(text);
      focus(question);
    },
    [copilotContextStore, focus]
  );

  const handlers: TSelectionSuggestionHandlers = useMemo(
    () => ({
      onInlineEdit: async (args) => (onInlineEdit ? await onInlineEdit(args) : null),
      onAskCopilot: ({ text, question }) => askCopilot(text, question),
      onCheck: ({ text, question }) => askCopilot(text, checkPrompt(question)),
      onPropose: ({ text, instruction }) =>
        askCopilot(text, writeCommentPrompt ? writeCommentPrompt(instruction) : proposePrompt(instruction)),
    }),
    [askCopilot, onInlineEdit, writeCommentPrompt]
  );

  const shortcutLabel = t("copilot.selection.shortcut", { shortcut: "⌘J" });

  return useMemo<TSelectionAI>(
    () => ({
      documentInfo,
      port,
      handlers,
      suggestionsEnabled: selectionSuggestionsEnabled,
      shortcutLabel,
    }),
    [documentInfo, handlers, port, selectionSuggestionsEnabled, shortcutLabel]
  );
}

/**
 * The right-click menu's one AI row, and the counter that opens the dropdown.
 *
 * The row and the selection bar's AI button open the same dropdown — the text box,
 * the inferred actions and "More". The row reports the click to the editor through
 * `onAiSelect`/`aiSelectRequests`, and the editor opens its own dropdown on whatever
 * is selected, so neither entry point can be wired without the other.
 *
 * With the dropdown switched off for this person, the surface offers no AI entry
 * point at all: no row, no button.
 */
export function useSelectionAIMenuItem(selectionAI: TSelectionAI): { selectionActions: TEditorSelectionActions } {
  const [requests, setRequests] = useState(0);
  const enabled = selectionAI.suggestionsEnabled !== false && Boolean(selectionAI.port);
  const selectionActions = useMemo<TEditorSelectionActions>(
    () => (enabled ? { onAiSelect: () => setRequests((count) => count + 1), aiSelectRequests: requests } : {}),
    [enabled, requests]
  );
  return { selectionActions };
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo } from "react";
// plane imports
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import type { TEditorSelectionActions } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
// local imports
import { useAskCopilotMenuItem } from "./ask-copilot-menu-item";

/**
 * The "Ask copilot" row of a writing surface's right-click menu.
 *
 * The row itself is the one every other row menu gets from `useAskCopilotMenuItem` — same icon, same
 * label naming the entity on screen ("Ask copilot about OWNIT-12"), and the same switch that hides it
 * when the copilot's inline entries are off. Writing surfaces select text rather than show a row, so
 * the prompt asks about that text, and the text is captured as the copilot's text-selection context
 * before the panel opens: the ask is already about what the user right-clicked.
 *
 * Spread the result into a surface's `selectionActions`.
 */
export function useWritingSelectionActions(): Pick<TEditorSelectionActions, "askCopilotMenuItem"> {
  const { t } = useTranslation();
  const { focus } = useCopilot();
  const copilotContextStore = useCopilotContextStore();
  const selectionPrompt = useCallback(() => t("copilot.ask.about_selection"), [t]);
  const baseItem = useAskCopilotMenuItem(selectionPrompt);

  const askCopilotMenuItem = useCallback((): TContextMenuItem | null => {
    if (!baseItem) return null;
    return {
      ...baseItem,
      action: () => {
        const text = copilotContextStore.textSelection?.trim();
        if (text) copilotContextStore.setTextSelection(text);
        focus();
      },
    };
  }, [baseItem, copilotContextStore, focus]);

  return useMemo(() => ({ askCopilotMenuItem }), [askCopilotMenuItem]);
}

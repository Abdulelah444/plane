/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo } from "react";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";

/**
 * The one gesture behind every "Ask copilot" entry point on a writing surface: hold the selected
 * text as the copilot's text-selection context, then open the panel, whose prompt asks about it.
 *
 * Lives apart from `useWritingSelectionActions` so a surface that also carries comment-thread actions
 * (a work item's description, a page body) can offer the same bubble-menu button without spreading
 * the right-click row in twice.
 */
export function useAskCopilotOnSelection(): (selection: { text: string }) => void {
  const { focus } = useCopilot();
  const copilotContextStore = useCopilotContextStore();

  return useCallback(
    ({ text }: { text: string }) => {
      copilotContextStore.setTextSelection(text);
      focus();
    },
    [copilotContextStore, focus]
  );
}

/**
 * The selection bar's "Ask copilot" button for a surface that already carries the right-click row:
 * nothing when the copilot's inline entry points are switched off, so the button disappears with the
 * row.
 */
export function useAskCopilotSelectionAction(): { onAskCopilot?: (selection: { text: string }) => void } {
  const { surfaces } = useCopilot();
  const askCopilot = useAskCopilotOnSelection();
  return useMemo(() => (surfaces.inlineEntries ? { onAskCopilot: askCopilot } : {}), [surfaces, askCopilot]);
}

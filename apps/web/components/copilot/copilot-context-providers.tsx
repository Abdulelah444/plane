/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { observer } from "mobx-react";
// hooks
import { useCopilotContext, useCopilotContextStore } from "@/hooks/store/use-copilot-context";
import { useCopilotSelectionStore } from "@/hooks/store/use-copilot-selection";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";

/**
 * Global cross-cutting context the Copilot needs that is not tied to one
 * screen's lifecycle: the rows selected across any list or board, and the text
 * the user currently has selected on the page. Mounted once beside the panel.
 */
export const CopilotContextProviders = observer(function CopilotContextProviders() {
  const selection = useCopilotSelectionStore();
  const contextStore = useCopilotContextStore();
  const {
    issue: { getIssueById },
  } = useIssueDetail();
  const { getProjectIdentifierById } = useProject();

  // Selected rows: the lightweight copilot selection (checkbox on hover, shift-
  // click range, long-press), independent of the bulk-select machinery. Summary
  // carries the identifiers the model can act on directly ("set these to high
  // priority" → one card with these items).
  const selectedRows = selection.isSelectionActive
    ? (() => {
        const entries = selection.selectedIds
          .map((issueId) => {
            const issue = getIssueById(issueId);
            if (!issue) return null;
            const projectIdentifier = getProjectIdentifierById(issue.project_id);
            const identifier =
              projectIdentifier && issue.sequence_id != null ? `${projectIdentifier}-${issue.sequence_id}` : issue.id;
            return { id: issue.id, name: issue.name, identifier };
          })
          .filter((entry): entry is NonNullable<typeof entry> => entry !== null);
        return {
          type: "selected_rows" as const,
          id: "rows",
          title: `${entries.length} selected`,
          identifiers: entries.map((entry) => entry.identifier),
          names: entries.map((entry) => entry.name),
          ids: entries.map((entry) => entry.id),
        };
      })()
    : null;
  useCopilotContext(selectedRows);

  // Selected text: mirror the live DOM selection (non-empty only, so a click
  // that collapses the selection does not drop the text the user just asked
  // about). Cleared after it has been used for a message.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const captureSelection = () => {
      // The plain ``window.getSelection()`` path misses text selected inside a
      // form control (textarea/input) — those selections fire ``select``, not
      // ``document`` ``selectionchange``. Reading both ensures a selection made
      // inside the copilot panel (e.g. quoting a previous answer the user typed
      // into the input) is still captured as context.
      const active = document.activeElement;
      const activeValue =
        active instanceof HTMLTextAreaElement || active instanceof HTMLInputElement
          ? active.value.slice(active.selectionStart ?? 0, active.selectionEnd ?? 0)
          : "";
      const domText = window.getSelection()?.toString() ?? "";
      const text = (activeValue || domText).trim();
      if (text) contextStore.setTextSelection(text);
    };
    document.addEventListener("selectionchange", captureSelection);
    document.addEventListener("select", captureSelection, true);
    return () => {
      document.removeEventListener("selectionchange", captureSelection);
      document.removeEventListener("select", captureSelection, true);
    };
  }, [contextStore]);

  return null;
});

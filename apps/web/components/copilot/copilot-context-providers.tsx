/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { observer } from "mobx-react";
// hooks
import { useCopilotContext, useCopilotContextStore } from "@/hooks/store/use-copilot-context";
import { useMultipleSelectStore } from "@/hooks/store/use-multiple-select-store";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";

/**
 * Global cross-cutting context the Copilot needs that is not tied to one
 * screen's lifecycle: the rows selected across any list or board, and the text
 * the user currently has selected on the page. Mounted once beside the panel.
 */
export const CopilotContextProviders = observer(function CopilotContextProviders() {
  const { selectedEntityIds, isSelectionActive } = useMultipleSelectStore();
  const contextStore = useCopilotContextStore();
  const {
    issue: { getIssueById },
  } = useIssueDetail();
  const { getProjectIdentifierById } = useProject();

  // Selected rows: any list/board feeds the shared MultipleSelectStore, so one
  // registration covers them all. Summary carries the identifiers the model can
  // act on directly ("set these to high priority" → one card with these items).
  const selectedRows = isSelectionActive
    ? (() => {
        const entries = selectedEntityIds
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
          title: `${entries.length} selected work item${entries.length === 1 ? "" : "s"}`,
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
    const onChange = () => {
      const text = window.getSelection()?.toString() ?? "";
      if (text.trim()) contextStore.setTextSelection(text);
    };
    document.addEventListener("selectionchange", onChange);
    return () => document.removeEventListener("selectionchange", onChange);
  }, [contextStore]);

  return null;
});

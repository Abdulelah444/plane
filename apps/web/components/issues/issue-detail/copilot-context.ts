/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCommentThreadSummary } from "@/components/issues/issue-detail/comment-threads/provider";
import type { TCopilotContextChip } from "@/store/copilot.store";

/** The work item the copilot is asked about, trimmed to what it needs. */
export type TCopilotWorkItemContext = {
  id: string;
  identifier: string;
  name: string;
};

const CHIP_LABEL_MAX = 64;

function truncate(text: string): string {
  const singleLine = text.replace(/\s+/g, " ").trim();
  if (singleLine.length <= CHIP_LABEL_MAX) return singleLine;
  return `${singleLine.slice(0, CHIP_LABEL_MAX - 1)}…`;
}

/**
 * Build the context chips for "Ask Copilot" on a work-item selection.
 *
 * The selected text and the work item are separate chips; the item's threads
 * are included under their own `threads` key inside the item chip, so the
 * copilot receives them as separate context — never mixed into the document
 * text (which the copilot reads on demand via `read_work_item`).
 */
export function buildAskCopilotChips(args: {
  selectedText: string;
  workItem: TCopilotWorkItemContext;
  threads: TCommentThreadSummary[];
}): TCopilotContextChip[] {
  const textChip: TCopilotContextChip = {
    id: "selection",
    kind: "text",
    label: `“${truncate(args.selectedText)}”`,
    payload: { selected_text: args.selectedText },
  };

  const itemChip: TCopilotContextChip = {
    id: `work-item:${args.workItem.id}`,
    kind: "work_item",
    label: `${args.workItem.identifier} ${args.workItem.name}`,
    payload: {
      work_item: {
        id: args.workItem.id,
        identifier: args.workItem.identifier,
        name: args.workItem.name,
      },
      threads: args.threads.map((thread) => ({
        thread_id: thread.threadId,
        quoted_text: thread.quotedText,
        target: thread.target,
        resolved: thread.resolved,
        comment_count: thread.commentCount,
      })),
    },
  };

  return [textChip, itemChip];
}

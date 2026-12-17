/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { buildAskCopilotChips } from "../copilot-context";
import type { TCommentThreadSummary } from "@/components/issues/issue-detail/comment-threads/provider";

function thread(overrides: Partial<TCommentThreadSummary> = {}): TCommentThreadSummary {
  return {
    threadId: "11111111-1111-4111-8111-111111111111",
    quotedText: "world",
    authorId: "user-1",
    commentCount: 1,
    resolved: false,
    orphaned: false,
    ...overrides,
  };
}

describe("buildAskCopilotChips", () => {
  const workItem = { id: "issue-1", identifier: "THR-1", name: "Threaded plan" };

  it("adds a chip for the selected text", () => {
    const chips = buildAskCopilotChips({ selectedText: "Hello world", workItem, threads: [] });
    const textChip = chips.find((chip) => chip.kind === "text");
    expect(textChip).toBeDefined();
    expect(textChip?.payload).toEqual({ selected_text: "Hello world" });
  });

  it("keeps the item's threads as a field separate from the work item and any document text", () => {
    const chips = buildAskCopilotChips({
      selectedText: "world",
      workItem,
      threads: [thread({ quotedText: "world", resolved: true, commentCount: 2 })],
    });
    const itemChip = chips.find((chip) => chip.kind === "work_item");
    expect(itemChip?.payload).toEqual({
      work_item: { id: "issue-1", identifier: "THR-1", name: "Threaded plan" },
      threads: [
        {
          thread_id: "11111111-1111-4111-8111-111111111111",
          quoted_text: "world",
          target: undefined,
          resolved: true,
          comment_count: 2,
        },
      ],
    });
    // Never mixed into the document: no description field carries thread data.
    expect(itemChip?.payload).not.toHaveProperty("description_html");
    expect(itemChip?.payload).not.toHaveProperty("description_text");
  });

  it("carries the structural target through unchanged", () => {
    const chips = buildAskCopilotChips({
      selectedText: "Refused when",
      workItem,
      threads: [thread({ target: { kind: "field", id: "R3", fieldKey: "refused_when" } })],
    });
    const itemChip = chips.find((chip) => chip.kind === "work_item");
    if (!itemChip) throw new Error("work_item chip missing");
    const payload = itemChip.payload as { threads: { target: unknown }[] };
    expect(payload.threads[0].target).toEqual({ kind: "field", id: "R3", fieldKey: "refused_when" });
  });
});

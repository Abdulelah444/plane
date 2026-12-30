/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment } from "@plane/types";
import type { TPageThreadSummary } from "../../../../pages/editor/comment-threads/provider";

const entry = vi.hoisted(() => ({
  comments: {} as Record<string, TPageComment[]>,
  threads: [] as TPageThreadSummary[],
  revealThread: vi.fn(),
}));

vi.mock("../../../../pages/editor/comment-threads/provider", () => ({
  useOptionalPageCommentThreads: () => ({
    getCommentsForThread: (threadId: string) => entry.comments[threadId] ?? [],
    getThreads: () => entry.threads,
    revealThread: entry.revealThread,
  }),
}));

vi.mock("@/hooks/store/use-workspace", () => ({
  useWorkspace: () => ({ getWorkspaceBySlug: () => ({ id: "ws-1" }) }),
}));

vi.mock("@/components/editor/lite-text", () => ({
  LiteTextEditor: ({ initialValue }: { initialValue: string }) => (
    <div data-testid="lite-editor" dangerouslySetInnerHTML={{ __html: initialValue }} />
  ),
}));

vi.mock("@plane/blocks/activity", () => ({
  ActivityCommentCard: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="activity-card">{children}</div>
  ),
  ActivityCommentHeader: () => <div data-testid="activity-header" />,
  ActivityTimelineTimestamp: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
}));

import { DescriptionThreadEntry } from "../description-thread-entry";

const comment = (id: string, html: string, createdAt: string): TPageComment =>
  ({
    id,
    comment_html: html,
    created_at: createdAt,
    actor_detail: { display_name: "Ada", avatar_url: "" },
    anchors: [{ thread_id: "t-1", quoted_text: "the quoted line", start_offset: 0, end_offset: 15 }],
  }) as unknown as TPageComment;

const renderEntry = () =>
  render(<DescriptionThreadEntry threadId="t-1" workspaceSlug="ws" projectId="p-1" ends="top" />);

beforeEach(() => {
  entry.revealThread.mockClear();
  entry.comments = {
    "t-1": [
      comment("c-1", "<p>Root question</p>", "2026-12-30T10:00:00Z"),
      comment("c-2", "<p>First reply</p>", "2026-12-30T10:05:00Z"),
      comment("c-3", "<p>Second reply</p>", "2026-12-30T10:10:00Z"),
    ],
  };
  entry.threads = [
    {
      threadId: "t-1",
      kind: "range",
      quotedText: "the quoted line",
      authorId: "u-1",
      commentCount: 3,
      resolved: false,
      orphaned: false,
    } as TPageThreadSummary,
  ];
});

describe("DescriptionThreadEntry", () => {
  it("renders one feed entry with the root comment and a reply count, not the replies", () => {
    renderEntry();
    const root = screen.getByTestId("description-thread-activity");
    expect(root.textContent).toContain("Root question");
    expect(root.textContent).not.toContain("First reply");
    expect(root.textContent).not.toContain("Second reply");
    expect(screen.getByTestId("description-thread-reply-count")).toBeTruthy();
  });

  it("shows the quote and reveals the anchored thread when the quote is clicked", async () => {
    renderEntry();
    const quote = screen.getByText("the quoted line");
    await userEvent.setup().click(quote);
    expect(entry.revealThread).toHaveBeenCalledWith("t-1");
  });

  it("renders nothing without a root comment", () => {
    entry.comments = {};
    renderEntry();
    expect(screen.queryByTestId("description-thread-activity")).toBeNull();
  });
});

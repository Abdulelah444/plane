/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment } from "@plane/types";

vi.mock("@plane/i18n", async () => {
  const page = await import("../../../../../../../packages/i18n/src/locales/en/page.json");
  const common = await import("../../../../../../../packages/i18n/src/locales/en/common.json");
  const workItem = await import("../../../../../../../packages/i18n/src/locales/en/work-item.json");
  const bundles = [page.default, common.default, workItem.default];
  const lookup = (key: string): string => {
    for (const bundle of bundles) {
      let node: unknown = bundle;
      for (const part of key.split(".")) {
        node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
      }
      if (typeof node === "string") return node;
    }
    return key;
  };
  return { useTranslation: () => ({ t: (key: string) => lookup(key) }) };
});

const panel = vi.hoisted(() => ({
  activeThreadId: null as string | null,
  isPanelOpen: true,
  pendingQuotes: [] as Array<{ threadId: string; text: string; prefix: string; suffix: string }>,
  threads: [] as Array<{
    threadId: string;
    quotedText: string;
    authorId: string;
    commentCount: number;
    resolved: boolean;
    orphaned: boolean;
  }>,
  comments: {} as Record<string, TPageComment[]>,
  resolved: {} as Record<string, boolean>,
  openCount: 0,
  openThread: vi.fn(),
  openThreads: vi.fn(),
  closeThread: vi.fn(),
  revealThread: vi.fn(),
  removePendingQuote: vi.fn(),
  resolveThread: vi.fn(),
  reopenThread: vi.fn(),
  submitAnchoredComment: vi.fn(),
  submitDiscussionComment: vi.fn(),
  replyToDiscussionThread: vi.fn(),
  destroyComment: vi.fn(),
  copyThreadLink: vi.fn(),
  setEditorRef: vi.fn(),
}));

vi.mock("../provider", () => {
  const context = () => ({
    ...panel,
    selectionActions: {},
    getCommentsForThread: (threadId: string) => panel.comments[threadId] ?? [],
    getThreads: () => panel.threads,
    getOpenThreadCount: () => panel.openCount,
    isThreadResolved: (threadId: string) => Boolean(panel.resolved[threadId]),
    isThreadOrphaned: () => false,
  });
  return { usePageCommentThreads: context, useOptionalPageCommentThreads: context };
});

vi.mock("@/components/comments/comment-create", () => ({
  CommentCreate: () => <div data-testid="comment-create" />,
}));
vi.mock("@/components/comments/quote-chip", () => ({
  QuoteChip: () => <div data-testid="quote-chip" />,
}));
vi.mock("@/components/editor/lite-text", () => ({
  LiteTextEditor: () => <div data-testid="lite-text-editor" />,
}));
vi.mock("@/components/copilot/ask-copilot-selection", () => ({
  useAskCopilotSelectionAction: () => ({}),
}));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({ getUserDetails: () => ({ display_name: "Ada", avatar_url: "" }) }),
}));
vi.mock("@/hooks/store/user", () => ({
  useUser: () => ({ data: { id: "u1" } }),
}));
vi.mock("@/hooks/store/use-workspace", () => ({
  useWorkspace: () => ({ getWorkspaceBySlug: () => ({ id: "w1" }) }),
}));
vi.mock("@/hooks/use-window-size", () => ({
  default: () => [1440, 900],
}));

import { PageCommentPanel } from "../panel";
import { PageCommentsToggle } from "../toggle";

const makeComment = (id: string, threadId: string, body: string): TPageComment => ({
  id,
  page: "page-1",
  actor: "u1",
  comment_html: `<p>${body}</p>`,
  comment_stripped: body,
  anchors: [],
  thread_id: threadId,
  resolved_at: null,
  resolved_by: null,
  created_at: "2026-12-29T00:00:00Z",
  updated_at: "2026-12-29T00:00:00Z",
});

const renderPanel = () => render(<PageCommentPanel workspaceSlug="acme" projectId="p1" pageId="page-1" />);

describe("PageCommentPanel", () => {
  beforeEach(() => {
    panel.activeThreadId = null;
    panel.isPanelOpen = true;
    panel.pendingQuotes = [];
    panel.threads = [];
    panel.comments = {};
    panel.resolved = {};
    panel.openCount = 0;
    panel.openThread.mockReset();
    panel.openThreads.mockReset();
    panel.revealThread.mockReset();
  });

  it("shows the Discussion composer with no selection", () => {
    renderPanel();

    expect(screen.getByTestId("page-discussion-section")).toBeTruthy();
    expect(screen.getByText("Discussion")).toBeTruthy();
    expect(within(screen.getByTestId("page-discussion-composer")).getByTestId("comment-create")).toBeTruthy();
    // No pending quote: the anchored composer stays hidden.
    expect(screen.queryByTestId("page-thread-panel-composer")).toBeNull();
  });

  it("calls reveal when a thread is clicked in the list", async () => {
    panel.threads = [
      {
        threadId: "t1",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    const user = userEvent.setup();
    renderPanel();

    await user.click(screen.getByTestId("page-thread-list-item"));

    expect(panel.revealThread).toHaveBeenCalledWith("t1");
    expect(panel.openThread).toHaveBeenCalledWith("t1");
  });

  it("lists general discussion threads with their replies", async () => {
    panel.threads = [
      {
        threadId: "g1",
        quotedText: "",
        authorId: "u1",
        commentCount: 2,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = {
      g1: [makeComment("c1", "g1", "First topic"), makeComment("c2", "g1", "A reply")],
    };
    const user = userEvent.setup();
    renderPanel();

    const thread = screen.getByTestId("page-discussion-thread");
    expect(within(thread).getAllByTestId("lite-text-editor")).toHaveLength(2);

    await user.click(screen.getByTestId("page-discussion-thread-open"));

    expect(panel.revealThread).toHaveBeenCalledWith("g1");
    expect(panel.openThread).toHaveBeenCalledWith("g1");
  });

  it("resolves and reopens a general thread from the thread detail", () => {
    panel.activeThreadId = "g1";
    panel.threads = [
      { threadId: "g1", quotedText: "", authorId: "u1", commentCount: 1, resolved: true, orphaned: false },
    ];
    panel.comments = { g1: [makeComment("c1", "g1", "First topic")] };
    panel.resolved = { g1: true };
    renderPanel();

    expect(screen.getByTestId("page-thread-reopen")).toBeTruthy();
    expect(screen.getByTestId("page-thread-panel-composer")).toBeTruthy();
    // A general thread has no quote chip to reveal.
    expect(screen.queryByTestId("page-thread-panel-quote")).toBeNull();
  });
});

describe("PageCommentsToggle", () => {
  beforeEach(() => {
    panel.isPanelOpen = false;
    panel.openCount = 0;
    panel.openThreads.mockReset();
    panel.closeThread.mockReset();
  });

  it("shows the open-thread count and opens the thread list", async () => {
    panel.openCount = 2;
    const user = userEvent.setup();
    render(<PageCommentsToggle />);

    expect(screen.getByTestId("page-comments-toggle-count").textContent).toBe("(2)");

    await user.click(screen.getByTestId("page-comments-toggle"));

    expect(panel.openThreads).toHaveBeenCalledTimes(1);
  });

  it("hides the count when no thread is open", () => {
    render(<PageCommentsToggle />);

    expect(screen.queryByTestId("page-comments-toggle-count")).toBeNull();
  });
});

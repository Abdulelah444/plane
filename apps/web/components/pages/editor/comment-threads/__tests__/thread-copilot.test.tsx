/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The Copilot inside a comment thread: a bot reply with no body yet is the
 * thinking state, and the change the reply proposes is an approval card
 * rendered inside the thread, decided through the thread context.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment, TThreadCopilotRun } from "@plane/types";

vi.mock("@plane/i18n", async () => {
  const page = await import("../../../../../../../packages/i18n/src/locales/en/page.json");
  const common = await import("../../../../../../../packages/i18n/src/locales/en/common.json");
  const copilot = await import("../../../../../../../packages/i18n/src/locales/en/copilot.json");
  const bundles = [page.default, common.default, copilot.default];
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
  const t = (key: string, params?: Record<string, unknown>) => {
    const value = lookup(key);
    if (!params) return value;
    return Object.entries(params).reduce((text, [name, param]) => text.replaceAll(`{${name}}`, String(param)), value);
  };
  return { useTranslation: () => ({ t }) };
});

const panel = vi.hoisted(() => ({
  comments: {} as Record<string, TPageComment[]>,
  runs: [] as TThreadCopilotRun[],
  decideThreadCard: vi.fn(async () => true),
  // Stable across renders: the panel's anchor effect sets state from it.
  anchorPositions: {} as Record<string, number>,
  threads: [
    {
      threadId: "t1",
      kind: "range",
      quotedText: "Please @copilot check this",
      authorId: "u1",
      commentCount: 2,
      resolved: false,
      orphaned: false,
      participantIds: ["u1", "bot-1"],
    },
  ] as Array<{
    threadId: string;
    kind: "range" | "spot";
    quotedText: string;
    authorId: string;
    commentCount: number;
    resolved: boolean;
    orphaned: boolean;
    participantIds?: string[];
  }>,
}));

vi.mock("../provider", () => {
  const context = () => ({
    workspaceSlug: "acme",
    projectId: "p1",
    pageId: "page-1",
    activeThreadId: "t1",
    isPanelOpen: true,
    pendingQuotes: [],
    pendingSpot: null,
    openThreads: vi.fn(),
    hoverThread: vi.fn(),
    closeThread: vi.fn(),
    openThread: vi.fn(),
    revealThread: vi.fn(),
    removePendingQuote: vi.fn(),
    clearPendingQuotes: vi.fn(),
    isDraftThread: () => false,
    cancelDraft: vi.fn(),
    unreadThreadIds: [] as string[],
    isThreadUnread: () => false,
    markThreadUnread: vi.fn(),
    deleteThread: vi.fn(),
    expandedThreadId: "t1",
    focusReplyThreadId: null,
    isReplyFocusPending: () => false,
    collapseThreadCard: vi.fn(),
    isGutterVisible: true,
    setGutterVisible: vi.fn(),
    toggleGutter: vi.fn(),
    hoveredThreadId: null,
    getAnchorPositions: () => panel.anchorPositions,
    getCommentsForThread: (threadId: string) => panel.comments[threadId] ?? [],
    getThreads: () => panel.threads,
    getOpenThreadCount: () => 1,
    isThreadResolved: () => false,
    isThreadOrphaned: () => false,
    resolveThread: vi.fn(async () => {}),
    reopenThread: vi.fn(async () => {}),
    submitComment: vi.fn(async () => undefined),
    startCommentAtCaret: vi.fn(),
    newCommentAtCaret: vi.fn(),
    updateComment: vi.fn(async () => {}),
    destroyComment: vi.fn(),
    selectionActions: {},
    setEditorRef: vi.fn(),
    renderCommentCard: () => null,
    isSheet: false,
    getCopilotRunsForThread: (threadId: string) => panel.runs.filter((run) => run.thread_id === threadId),
    decideThreadCard: panel.decideThreadCard,
    refreshCopilotRuns: vi.fn(async () => {}),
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
  LiteTextEditor: (props: { initialValue: string }) => (
    <div data-testid="lite-text-editor" data-html={props.initialValue} />
  ),
}));
vi.mock("@/components/copilot/ask-copilot-selection", () => ({
  useAskCopilotSelectionAction: () => ({}),
}));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({
    getUserDetails: (id: string) => (id === "bot-1" ? undefined : { display_name: "Ada", avatar_url: "" }),
  }),
}));
vi.mock("@/hooks/store/user", () => ({
  useUser: () => ({ data: { id: "u1", display_name: "Ada" } }),
  useUserPermissions: () => ({ allowPermissions: () => false }),
}));
vi.mock("@/hooks/store/use-workspace", () => ({
  useWorkspace: () => ({ getWorkspaceBySlug: () => ({ id: "w1" }) }),
}));
vi.mock("@/hooks/use-window-size", () => ({
  default: () => [1440, 900],
}));
vi.mock("@/hooks/use-local-storage", () => ({
  default: () => ({ storedValue: 380, setValue: vi.fn() }),
}));

import { PageCommentPanel } from "../panel";

const makeComment = (id: string, body: string, overrides: Partial<TPageComment> = {}): TPageComment => ({
  id,
  page: "page-1",
  actor: "u1",
  comment_html: `<p>${body}</p>`,
  comment_stripped: body,
  anchors: [],
  thread_id: "t1",
  resolved_at: null,
  resolved_by: null,
  created_at: "2026-12-29T00:00:00Z",
  updated_at: "2026-12-29T00:00:00Z",
  ...overrides,
});

const botComment = (id: string, body: string): TPageComment =>
  makeComment(id, body, {
    actor: "bot-1",
    actor_detail: {
      id: "bot-1",
      first_name: "Copilot",
      last_name: "",
      avatar_url: "",
      is_bot: true,
      display_name: "Copilot",
    },
  });

const renderPanel = () => render(<PageCommentPanel workspaceSlug="acme" projectId="p1" pageId="page-1" />);

describe("Copilot in a comment thread", () => {
  beforeEach(() => {
    panel.comments = {};
    panel.runs = [];
    panel.decideThreadCard.mockClear();
  });

  it("shows the bot's empty reply row as the thinking state", () => {
    panel.comments = {
      t1: [makeComment("c1", "Please @copilot check this"), botComment("c2", "")],
    };
    renderPanel();
    const thinking = screen.getByTestId("page-thread-copilot-thinking");
    expect(thinking.textContent).toContain("Thinking…");
    expect(thinking.closest('[data-testid="page-thread-comment"]')?.getAttribute("data-thinking")).toBe("true");
  });

  it("shows the reply body once it has an answer, with no thinking state", () => {
    panel.comments = {
      t1: [makeComment("c1", "Please @copilot check this"), botComment("c2", "The answer.")],
    };
    renderPanel();

    expect(screen.queryByTestId("page-thread-copilot-thinking")).toBeNull();
    const rows = screen.getAllByTestId("page-thread-comment");
    expect(rows.some((row) => row.textContent?.includes("Copilot"))).toBe(true);
  });

  it("renders the proposed change as an approval card inside the thread and approves it", async () => {
    const user = userEvent.setup();
    panel.comments = {
      t1: [makeComment("c1", "Please @copilot rename the page"), botComment("c2", "I suggest renaming it.")],
    };
    panel.runs = [
      {
        id: "run-1",
        thread_id: "t1",
        trigger_comment_id: "c1",
        reply_comment_id: "c2",
        status: "done",
        error: "",
        created_at: "2026-12-29T00:00:00Z",
        cards: [
          {
            id: "prop-1",
            tool: "update_page",
            arguments: { page_id: "page-1", name: "New name" },
            description: "Update page page-1",
            status: "waiting",
            proposed_at: "2026-12-29T00:00:00Z",
            expires_at: "2026-12-29T01:00:00Z",
          },
        ],
      },
    ];
    renderPanel();

    const card = screen.getByTestId("thread-copilot-card");
    expect(within(card).getByText("Update page page-1")).toBeTruthy();
    expect(within(card).getByTestId("thread-copilot-card-status").textContent).toBe("Waiting");

    await user.click(within(card).getByTestId("thread-copilot-approve"));
    expect(panel.decideThreadCard).toHaveBeenCalledWith("prop-1", "approved");
  });

  it("rejecting the card sends the rejected ruling", async () => {
    const user = userEvent.setup();
    panel.comments = { t1: [botComment("c2", "I suggest renaming it.")] };
    panel.runs = [
      {
        id: "run-1",
        thread_id: "t1",
        trigger_comment_id: "c1",
        reply_comment_id: "c2",
        status: "done",
        error: "",
        created_at: "2026-12-29T00:00:00Z",
        cards: [
          {
            id: "prop-2",
            tool: "update_page",
            arguments: {},
            description: "Update page page-1",
            status: "waiting",
            proposed_at: "2026-12-29T00:00:00Z",
            expires_at: "2026-12-29T01:00:00Z",
          },
        ],
      },
    ];
    renderPanel();

    await user.click(screen.getByTestId("thread-copilot-reject"));
    expect(panel.decideThreadCard).toHaveBeenCalledWith("prop-2", "rejected");
  });
});

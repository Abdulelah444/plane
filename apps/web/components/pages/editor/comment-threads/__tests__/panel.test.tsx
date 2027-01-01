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
    // `common.<key>` is a top-level key in common.json; try the bare key there too.
    let node: unknown = common.default;
    for (const part of key.replace(/^common\./, "").split(".")) {
      node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
    }
    return typeof node === "string" ? node : key;
  };
  const t = (key: string, params?: Record<string, unknown>) => {
    const value = lookup(key);
    if (!params) return value;
    return Object.entries(params).reduce((text, [name, param]) => text.replaceAll(`{${name}}`, String(param)), value);
  };
  return { useTranslation: () => ({ t }) };
});

const panel = vi.hoisted(() => ({
  activeThreadId: null as string | null,
  isPanelOpen: true,
  pendingQuotes: [] as Array<{ threadId: string; text: string; prefix: string; suffix: string }>,
  pendingSpot: null as { kind: "spot"; threadId: string; prefix: string; suffix: string } | null,
  threads: [] as Array<{
    threadId: string;
    kind: "range" | "spot";
    quotedText: string;
    authorId: string;
    commentCount: number;
    resolved: boolean;
    orphaned: boolean;
    lastActivityAt?: string;
    participantIds?: string[];
  }>,
  comments: {} as Record<string, TPageComment[]>,
  resolved: {} as Record<string, boolean>,
  openCount: 0,
  openThread: vi.fn(),
  openThreads: vi.fn(),
  hoverThread: vi.fn(),
  closeThread: vi.fn(),
  revealThread: vi.fn(),
  removePendingQuote: vi.fn(),
  resolveThread: vi.fn(),
  reopenThread: vi.fn(),
  submitComment: vi.fn(),
  startCommentAtCaret: vi.fn(),
  newCommentAtCaret: vi.fn(),
  destroyComment: vi.fn(),
  updateComment: vi.fn(),
  supportsCommentReactions: true,
  reactToComment: vi.fn(),
  copyThreadLink: vi.fn(),
  markThreadUnread: vi.fn(),
  deleteThread: vi.fn(),
  isThreadUnread: (_threadId: string): boolean => false,
  unreadThreadIds: [] as string[],
  setEditorRef: vi.fn(),
  anchorPositions: {} as Record<string, number>,
  getCopilotRunsForThread: () => [] as Array<{ status: string }>,
  focusReplyThreadId: null as string | null,
  isReplyFocusPending: () => false,
}));

vi.mock("../provider", () => {
  const context = () => ({
    ...panel,
    selectionActions: {},
    getCommentsForThread: (threadId: string) => panel.comments[threadId] ?? [],
    getAnchorPositions: () => panel.anchorPositions,
    getThreads: () => panel.threads,
    getOpenThreadCount: () => panel.openCount,
    isThreadResolved: (threadId: string) => Boolean(panel.resolved[threadId]),
    isThreadOrphaned: () => false,
  });
  return { usePageCommentThreads: context, useOptionalPageCommentThreads: context };
});

vi.mock("@/components/comments/comment-create", () => ({
  CommentCreate: (props: { onSubmit?: (data: { comment_html: string }) => Promise<string | undefined> }) => (
    <div data-testid="comment-create">
      <button
        type="button"
        data-testid="comment-create-submit"
        onClick={() => void props.onSubmit?.({ comment_html: "<p>edited</p>" })}
      />
    </div>
  ),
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
const userState = vi.hoisted(() => ({ isAdmin: false }));
vi.mock("@/hooks/store/user", () => ({
  useUser: () => ({ data: { id: "u1", display_name: "Ada" } }),
  useUserPermissions: () => ({ allowPermissions: () => userState.isAdmin }),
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

import { PageNewCommentButton } from "../new-comment";
import { PageCommentPanel } from "../panel";
import { PageCommentsToggle } from "../toggle";

const makeComment = (
  id: string,
  threadId: string,
  body: string,
  overrides: Partial<TPageComment> = {}
): TPageComment => ({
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
  ...overrides,
});

const makeRangeAnchor = (threadId: string, quotedText: string): TPageComment["anchors"][number] => ({
  thread_id: threadId,
  kind: "range",
  quoted_text: quotedText,
  prefix: "",
  suffix: "",
  resolved_at: null,
  resolved_by: null,
});

const makeSpotAnchor = (threadId: string, prefix: string, suffix: string): TPageComment["anchors"][number] => ({
  thread_id: threadId,
  kind: "spot",
  quoted_text: "",
  prefix,
  suffix,
  resolved_at: null,
  resolved_by: null,
});

const renderPanel = (pageOwnerId?: string) =>
  render(<PageCommentPanel workspaceSlug="acme" projectId="p1" pageId="page-1" pageOwnerId={pageOwnerId} />);

describe("PageCommentPanel", () => {
  beforeEach(() => {
    panel.activeThreadId = null;
    panel.isPanelOpen = true;
    panel.pendingQuotes = [];
    panel.pendingSpot = null;
    panel.threads = [];
    panel.comments = {};
    panel.resolved = {};
    panel.openCount = 0;
    panel.openThread.mockReset();
    panel.openThreads.mockReset();
    panel.hoverThread.mockReset();
    panel.revealThread.mockReset();
    panel.closeThread.mockReset();
    panel.anchorPositions = {};
    panel.isThreadUnread = () => false;
    panel.focusReplyThreadId = null;
  });

  it("renders as a docked pane with no backdrop and no aria-modal", () => {
    renderPanel();

    const pane = screen.getByTestId("page-thread-panel");
    expect(pane.getAttribute("aria-modal")).toBeNull();
    expect(pane.getAttribute("role")).toBe("complementary");
    expect(pane.getAttribute("aria-label")).toBeTruthy();
    expect(screen.queryByTestId("page-thread-panel-backdrop")).toBeNull();
    expect(pane.className).not.toContain("inset-0");
    expect(pane.className).not.toContain("absolute");
    expect(screen.getByTestId("page-thread-panel-close")).toBeTruthy();
    // No back arrow: the list is the only screen, with a resize handle.
    expect(screen.queryByTestId("page-thread-panel-back")).toBeNull();
    expect(screen.getByTestId("page-thread-panel-resize")).toBeTruthy();
  });

  it("has no separate Discussion section or composer", () => {
    renderPanel();

    expect(screen.queryByTestId("page-discussion-section")).toBeNull();
    expect(screen.queryByTestId("page-discussion-composer")).toBeNull();
    expect(screen.queryByText("Discussion")).toBeNull();
  });

  it("lists one card per open thread with quote, author, opening line, reply count and last-from", () => {
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 2,
        resolved: false,
        orphaned: false,
        participantIds: ["u1", "u2"],
        lastActivityAt: "2026-12-29T01:00:00Z",
      },
      {
        threadId: "s1",
        kind: "spot",
        quotedText: "",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        participantIds: ["u1"],
        lastActivityAt: "2026-12-29T00:00:00Z",
      },
      {
        threadId: "x1",
        kind: "range",
        quotedText: "",
        authorId: "u1",
        commentCount: 1,
        resolved: true,
        orphaned: false,
        participantIds: ["u1"],
        lastActivityAt: "2026-12-29T00:00:00Z",
      },
    ];
    panel.comments = {
      r1: [
        makeComment("c1", "r1", "Move it to the afternoon", { anchors: [makeRangeAnchor("r1", "Friday at noon")] }),
        makeComment("c2", "r1", "Sure", { actor: "u2", created_at: "2026-12-29T01:00:00Z" }),
      ],
      s1: [makeComment("c3", "s1", "Typo here", { anchors: [makeSpotAnchor("s1", "open the", "fore the review")] })],
      x1: [makeComment("c4", "x1", "Done")],
    };
    renderPanel();

    const list = screen.getByTestId("page-thread-list");
    const items = within(list).getAllByTestId("page-thread-list-item");
    // Default filter is Open: the resolved thread is hidden.
    expect(items).toHaveLength(2);
    // The range thread shows its quote and its reply count with the last reply author.
    expect(items[0].textContent).toContain("Friday at noon");
    expect(items[0].textContent).toContain("Ada");
    expect(items[0].textContent).toContain("Move it to the afternoon");
    expect(within(items[0]).getByTestId("page-thread-list-item-count").textContent).toContain("1 reply");
    expect(within(items[0]).getByTestId("page-thread-list-item-last-from").textContent).toContain("last from Ada");
    // The spot thread shows its context and first comment, but no reply count.
    expect(items[1].textContent).toContain("Typo here");
    expect(within(items[1]).queryByTestId("page-thread-list-item-count")).toBeNull();
  });

  it("sorts by document position by default and by newest activity on demand", async () => {
    panel.anchorPositions = { late: 80, early: 10 };
    panel.threads = [
      {
        threadId: "early",
        kind: "range",
        quotedText: "First in doc",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        lastActivityAt: "2026-12-29T00:00:00Z",
      },
      {
        threadId: "late",
        kind: "range",
        quotedText: "Later in doc",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        lastActivityAt: "2026-12-29T05:00:00Z",
      },
    ];
    const user = userEvent.setup();
    renderPanel();

    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "early",
      "late",
    ]);

    await user.click(screen.getByTestId("page-thread-sort"));
    await user.click(screen.getByText("Newest activity"));
    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "late",
      "early",
    ]);
  });

  it("filters to Resolved, Mine and Mentions me with counts on the tabs", async () => {
    panel.threads = [
      {
        threadId: "mine",
        kind: "range",
        quotedText: "Mine",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        participantIds: ["u1"],
      },
      {
        threadId: "theirs",
        kind: "range",
        quotedText: "Theirs",
        authorId: "u2",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        participantIds: ["u2"],
      },
      {
        threadId: "done",
        kind: "range",
        quotedText: "Done",
        authorId: "u2",
        commentCount: 1,
        resolved: true,
        orphaned: false,
        participantIds: ["u2"],
      },
    ];
    panel.comments = {
      theirs: [makeComment("c1", "theirs", "Hey @Ada, can you look?", { actor: "u2" })],
      mine: [makeComment("c2", "mine", "My thread")],
      done: [makeComment("c3", "done", "Resolved thing")],
    };
    const user = userEvent.setup();
    renderPanel();

    // Open is the default, and its tab carries the count of open threads.
    expect(screen.getByTestId("page-thread-filter-open").getAttribute("aria-selected")).toBe("true");
    expect(screen.getByTestId("page-thread-filter-open-count").textContent).toBe("2");
    expect(screen.getAllByTestId("page-thread-list-item")).toHaveLength(2);

    await user.click(screen.getByTestId("page-thread-filter-resolved"));
    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "done",
    ]);

    await user.click(screen.getByTestId("page-thread-filter-mine"));
    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "mine",
    ]);

    await user.click(screen.getByTestId("page-thread-filter-mentions"));
    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "theirs",
    ]);
  });

  it("searches over comment text and quotes", async () => {
    panel.threads = [
      {
        threadId: "q",
        kind: "range",
        quotedText: "Monday deadline",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
      {
        threadId: "b",
        kind: "range",
        quotedText: "Other",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = {
      q: [makeComment("c1", "q", "Agreed")],
      b: [makeComment("c2", "b", "Let us ship the draft")],
    };
    const user = userEvent.setup();
    renderPanel();

    const search = screen.getByTestId("page-thread-search");
    await user.type(search, "deadline");
    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "q",
    ]);

    await user.clear(search);
    await user.type(search, "ship the draft");
    expect(screen.getAllByTestId("page-thread-list-item").map((el) => el.getAttribute("data-thread-id"))).toEqual([
      "b",
    ]);
  });

  it("shows an unread dot on a thread marked unread", () => {
    panel.threads = [
      {
        threadId: "u",
        kind: "spot",
        quotedText: "",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = { u: [makeComment("c1", "u", "Ping", { anchors: [makeSpotAnchor("u", "before", "after")] })] };
    panel.isThreadUnread = (threadId: string) => threadId === "u";
    renderPanel();
    expect(screen.getByTestId("page-thread-unread-dot")).toBeTruthy();
    panel.isThreadUnread = () => false;
  });

  it("shows the unread dot on a margin card header, collapsed and expanded", () => {
    panel.comments = { u: [makeComment("c1", "u", "Ping", { anchors: [makeRangeAnchor("u", "Quoted range")] })] };
    panel.isThreadUnread = (threadId: string) => threadId === "u";
    const renderCard = (expanded: boolean) =>
      render(
        <PageCommentPanel
          workspaceSlug="acme"
          projectId="p1"
          pageId="page-1"
          card={{ threadId: "u", expanded, active: false, resolved: false }}
        />
      );

    const { unmount } = renderCard(false);
    expect(screen.getByTestId("comment-gutter-card-collapsed")).toBeTruthy();
    expect(within(screen.getByTestId("comment-card-header")).getByTestId("page-thread-unread-dot")).toBeTruthy();
    unmount();

    renderCard(true);
    expect(screen.getByTestId("comment-gutter-card-expanded")).toBeTruthy();
    expect(within(screen.getByTestId("comment-card-header")).getByTestId("page-thread-unread-dot")).toBeTruthy();
    panel.isThreadUnread = () => false;
  });

  it("opens and reveals a thread, expanding it in place, when clicked", async () => {
    panel.threads = [
      {
        threadId: "t1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = { t1: [makeComment("c1", "t1", "First", { anchors: [makeRangeAnchor("t1", "Friday at noon")] })] };
    const user = userEvent.setup();
    renderPanel();

    await user.click(screen.getByTestId("page-thread-list-item"));

    expect(panel.openThread).toHaveBeenCalledWith("t1");
    expect(panel.revealThread).toHaveBeenCalledWith("t1");
  });

  it("shows the pending spot composer after the caret New comment action", () => {
    panel.pendingSpot = { kind: "spot", threadId: "s1", prefix: "before", suffix: "after" };
    renderPanel();

    expect(within(screen.getByTestId("page-spot-composer")).getByTestId("comment-create")).toBeTruthy();
  });

  it("expands a thread in place: full comments and a reply composer inside the card", () => {
    panel.activeThreadId = "r1";
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = {
      r1: [makeComment("c1", "r1", "First", { anchors: [makeRangeAnchor("r1", "Friday at noon")] })],
    };
    renderPanel();

    const item = screen.getByTestId("page-thread-list-item");
    expect(item.getAttribute("data-expanded")).toBe("true");
    expect(within(item).getByTestId("page-thread-list-item-expanded")).toBeTruthy();
    expect(within(item).getByTestId("page-thread-panel-composer")).toBeTruthy();
    // The list stays around the expanded card: the item is still in the list.
    expect(within(screen.getByTestId("page-thread-list")).getAllByTestId("page-thread-list-item")).toHaveLength(1);
    // No separate Thread screen, no back arrow.
    expect(screen.queryByTestId("page-thread-panel-back")).toBeNull();
    // The reply composer does not repeat the quote.
    expect(within(item).queryByTestId("comment-quote-chip-container")).toBeNull();
  });

  it("lets the author edit their own comment from the comment menu and shows the edited marker", async () => {
    panel.activeThreadId = "s1";
    panel.comments = {
      s1: [makeComment("c1", "s1", "First topic", { anchors: [makeSpotAnchor("s1", "before", "after")] })],
    };
    panel.threads = [
      {
        threadId: "s1",
        kind: "spot",
        quotedText: "",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    const user = userEvent.setup();
    panel.updateComment.mockReset();
    renderPanel();

    await user.click(within(screen.getByTestId("page-thread-list-item")).getByTestId("page-thread-comment-menu"));
    await user.click(screen.getByText("Edit"));
    const edit = screen.getByTestId("page-thread-comment-edit");
    expect(edit).toBeTruthy();
    await user.click(within(edit).getByTestId("comment-create-submit"));

    expect(panel.updateComment).toHaveBeenCalledWith("c1", "<p>edited</p>");
    expect(screen.queryByTestId("page-thread-comment-edit")).toBeNull();
  });

  it("shows no comment menu on another person's comment", () => {
    panel.activeThreadId = "g1";
    panel.threads = [
      {
        threadId: "g1",
        kind: "range",
        quotedText: "Hello",
        authorId: "someone-else",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = { g1: [{ ...makeComment("c1", "g1", "Their topic"), actor: "someone-else" }] };
    renderPanel();

    expect(screen.queryByTestId("page-thread-comment-menu")).toBeNull();
  });

  it("is a complementary landmark and lets Escape close it without touching the selection", async () => {
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    const bubble = document.createElement("button");
    bubble.setAttribute("data-testid", "comment-gutter-bubble");
    bubble.setAttribute("data-thread-id", "r1");
    document.body.appendChild(bubble);
    const user = userEvent.setup();
    renderPanel();

    expect(screen.getByRole("complementary")).toBeTruthy();
    await user.keyboard("{Escape}");

    expect(panel.closeThread).toHaveBeenCalled();
    expect(bubble).toBeTruthy();
    bubble.remove();
  });

  it("hovering a thread card mirrors the hover to the body and margin", async () => {
    panel.threads = [
      {
        threadId: "s1",
        kind: "spot",
        quotedText: "",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    const user = userEvent.setup();
    renderPanel();

    await user.hover(screen.getByTestId("page-thread-list-item"));
    expect(panel.hoverThread).toHaveBeenCalledWith("s1");
    await user.unhover(screen.getByTestId("page-thread-list-item"));
    expect(panel.hoverThread).toHaveBeenCalledWith(null);
  });

  it("shows the exact date and time on hover over a comment's relative time, and 'edited' when changed", () => {
    panel.activeThreadId = "r1";
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = {
      r1: [
        {
          ...makeComment("c1", "r1", "First"),
          edited_at: "2026-12-29T01:00:00Z",
          anchors: [
            {
              thread_id: "r1",
              kind: "range",
              quoted_text: "Friday at noon",
              prefix: "",
              suffix: "",
              resolved_at: null,
              resolved_by: null,
            },
          ],
        },
      ],
    };
    renderPanel();

    const time = screen.getByTestId("page-thread-comment-time");
    expect(time.getAttribute("title")).toMatch(/Dec 29, 2026/);
    expect(time.getAttribute("title")).toMatch(/ at /);
    expect(screen.getByTestId("page-thread-comment-edited").textContent).toBe("edited");
  });

  it("does not mark an unchanged comment as edited", () => {
    panel.activeThreadId = "r1";
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = { r1: [makeComment("c1", "r1", "First")] };
    renderPanel();

    expect(screen.queryByTestId("page-thread-comment-edited")).toBeNull();
  });

  it("shows 'comment deleted' in place of a tombstoned first comment and offers no actions", () => {
    panel.activeThreadId = "r1";
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = {
      r1: [
        { ...makeComment("c1", "r1", ""), comment_html: "", comment_stripped: "", is_deleted: true },
        makeComment("c2", "r1", "Still here"),
      ],
    };
    renderPanel();

    expect(screen.getByTestId("page-thread-comment-deleted").textContent).toBe("Comment deleted");
    // Only the remaining reply offers the comment menu.
    expect(screen.getAllByTestId("page-thread-comment-menu")).toHaveLength(1);
  });

  it("collapses a long thread to the first comment and the last two, with 'show 4 more'", async () => {
    panel.activeThreadId = "r1";
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 7,
        resolved: false,
        orphaned: false,
      },
    ];
    const comments = Array.from({ length: 7 }, (_, index) => makeComment(`c${index + 1}`, "r1", `Body ${index + 1}`));
    panel.comments = { r1: comments };
    const user = userEvent.setup();
    renderPanel();

    expect(screen.getAllByTestId("page-thread-comment")).toHaveLength(3);
    const showMore = screen.getByTestId("page-thread-show-more");
    expect(showMore.textContent).toBe("Show 4 more");

    await user.click(showMore);
    expect(screen.getAllByTestId("page-thread-comment")).toHaveLength(7);
    expect(screen.queryByTestId("page-thread-show-more")).toBeNull();

    await user.click(screen.getByTestId("page-thread-show-less"));
    expect(screen.getAllByTestId("page-thread-comment")).toHaveLength(3);
  });

  it("records who and when resolved a thread, greyed with a Reopen", async () => {
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: true,
        orphaned: false,
      },
    ];
    panel.comments = {
      r1: [
        {
          ...makeComment("c1", "r1", "First"),
          resolved_at: "2026-12-29T02:00:00Z",
          resolved_by: "u1",
          anchors: [
            {
              thread_id: "r1",
              kind: "range",
              quoted_text: "Friday at noon",
              prefix: "",
              suffix: "",
              resolved_at: "2026-12-29T02:00:00Z",
              resolved_by: "u1",
            },
          ],
        },
      ],
    };
    const user = userEvent.setup();
    renderPanel();

    // Resolved threads only show under the Resolved tab.
    await user.click(screen.getByTestId("page-thread-filter-resolved"));

    const item = screen.getByTestId("page-thread-list-item");
    expect(item.getAttribute("data-resolved")).toBe("true");
    expect(within(item).getByTestId("page-thread-resolved-info").textContent).toMatch(/Resolved by Ada/);
    // Reopen is offered on a resolved thread.
    expect(within(item).getByTestId("page-thread-list-item-resolve").textContent).toContain("Reopen");
  });

  it("offers copy link, mark unread and delete thread in the thread's '...' menu", async () => {
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = { r1: [makeComment("c1", "r1", "First", { anchors: [makeRangeAnchor("r1", "Friday at noon")] })] };
    panel.copyThreadLink.mockReset();
    panel.markThreadUnread.mockReset();
    const user = userEvent.setup();
    const { unmount } = renderPanel();

    await user.click(screen.getByTestId("page-thread-menu"));
    expect(screen.getByText("Copy link")).toBeTruthy();
    expect(screen.getByText("Mark unread")).toBeTruthy();
    // The starter (u1, the current user) sees delete thread.
    expect(screen.getByText("Delete thread")).toBeTruthy();
    await user.click(screen.getByText("Copy link"));
    expect(panel.copyThreadLink).toHaveBeenCalledWith("r1");
    unmount();

    renderPanel();
    await user.click(screen.getByTestId("page-thread-menu"));
    await user.click(screen.getByText("Mark unread"));
    expect(panel.markThreadUnread).toHaveBeenCalledWith("r1");
  });

  it("renders emoji reactions on a comment in the pane and toggles one on click", async () => {
    panel.activeThreadId = "r1";
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "Friday at noon",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
      },
    ];
    panel.comments = {
      r1: [
        makeComment("c1", "r1", "Move it", {
          reactions: [{ id: "x1", actor: "u1", reaction: "128077", display_name: "Ada" }],
        }),
      ],
    };
    panel.reactToComment.mockReset();
    const user = userEvent.setup();
    renderPanel();

    const reactions = screen.getByTestId("page-comment-reactions");
    expect(reactions.getAttribute("data-comment-id")).toBe("c1");
    const thumbsUp = within(reactions).getByRole("button", { name: /128077|👍/ });
    expect(thumbsUp.getAttribute("aria-pressed")).toBe("true");
    expect(thumbsUp.textContent).toContain("👍");
    expect(within(reactions).getByRole("button", { name: "Add reaction" })).toBeTruthy();

    await user.click(thumbsUp);
    expect(panel.reactToComment).toHaveBeenCalledWith("c1", "128077", "u1");
  });

  it("renders emoji reactions on a comment in the margin card variant", () => {
    panel.comments = {
      r1: [
        makeComment("c1", "r1", "Move it", {
          reactions: [
            { id: "x1", actor: "u1", reaction: "128077", display_name: "Ada" },
            { id: "x2", actor: "u2", reaction: "128077", display_name: "Grace" },
          ],
        }),
      ],
    };
    render(
      <PageCommentPanel workspaceSlug="acme" projectId="p1" pageId="page-1" card={{ threadId: "r1", expanded: true }} />
    );

    const reactions = screen.getByTestId("page-comment-reactions");
    const thumbsUp = within(reactions).getByRole("button", { name: /128077|👍/ });
    expect(thumbsUp.textContent).toContain("👍");
    expect(thumbsUp.textContent).toContain("2");
  });

  it("hides emoji reactions when the provider does not support them", () => {
    panel.activeThreadId = "r1";
    panel.comments = {
      r1: [
        makeComment("c1", "r1", "Move it", {
          reactions: [{ id: "x1", actor: "u1", reaction: "128077", display_name: "Ada" }],
        }),
      ],
    };
    panel.supportsCommentReactions = false;
    renderPanel();
    expect(screen.queryByTestId("page-comment-reactions")).toBeNull();
    panel.supportsCommentReactions = true;
  });

  it("shows the kind-specific empty state with instructions", () => {
    renderPanel();
    expect(screen.getByTestId("page-thread-list-empty").textContent).toBe(
      "No comments yet. Select text and press Comment."
    );
  });

  it("shows the 'Remove all resolved comments' menu to the page owner", async () => {
    userState.isAdmin = false;
    renderPanel("u1"); // u1 is the current user and the page owner
    expect(screen.getByTestId("page-thread-panel-more")).toBeTruthy();
  });

  it("shows the 'Remove all resolved comments' menu to a project admin even when not the owner", async () => {
    userState.isAdmin = true;
    renderPanel("someone-else");
    expect(screen.getByTestId("page-thread-panel-more")).toBeTruthy();
  });

  it("hides the 'Remove all resolved comments' menu from a non-owner, non-admin viewer", async () => {
    userState.isAdmin = false;
    renderPanel("someone-else");
    expect(screen.queryByTestId("page-thread-panel-more")).toBeNull();
  });

  it("removes every resolved thread after confirmation, leaving the open ones", async () => {
    userState.isAdmin = false;
    panel.threads = [
      {
        threadId: "r1",
        kind: "range",
        quotedText: "kept",
        authorId: "u1",
        commentCount: 1,
        resolved: true,
        orphaned: false,
        lastActivityAt: "2026-12-29T00:00:00Z",
      },
      {
        threadId: "r2",
        kind: "range",
        quotedText: "open",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        lastActivityAt: "2026-12-29T00:00:00Z",
      },
    ];
    renderPanel("u1");

    await userEvent.click(screen.getByTestId("page-thread-panel-more"));
    await userEvent.click(await screen.findByText("Remove all resolved comments"));
    // Confirm dialog appears; accept it.
    await userEvent.click(await screen.findByRole("button", { name: "Remove" }));

    expect(panel.deleteThread).toHaveBeenCalledTimes(1);
    expect(panel.deleteThread).toHaveBeenCalledWith("r1");
  });

  it("disables 'Remove all resolved comments' when no thread is resolved", async () => {
    userState.isAdmin = false;
    panel.threads = [
      {
        threadId: "r-open",
        kind: "range",
        quotedText: "open",
        authorId: "u1",
        commentCount: 1,
        resolved: false,
        orphaned: false,
        lastActivityAt: "2026-12-29T00:00:00Z",
      },
    ];
    renderPanel("u1");

    await userEvent.click(screen.getByTestId("page-thread-panel-more"));
    const item = await screen.findByText("Remove all resolved comments");
    expect(
      item.closest("button")?.hasAttribute("aria-disabled") ||
        item.closest("[role='menuitem']")?.getAttribute("aria-disabled")
    ).toBeTruthy();
  });
});

describe("PageNewCommentButton", () => {
  beforeEach(() => {
    panel.startCommentAtCaret.mockReset();
  });

  it("starts a spot comment at the caret", async () => {
    const user = userEvent.setup();
    render(<PageNewCommentButton />);

    await user.click(screen.getByTestId("page-new-comment"));

    expect(panel.startCommentAtCaret).toHaveBeenCalledTimes(1);
  });
});

describe("PageCommentsToggle", () => {
  beforeEach(() => {
    panel.isPanelOpen = false;
    panel.openCount = 0;
    panel.unreadThreadIds = [];
    panel.openThreads.mockReset();
    panel.closeThread.mockReset();
  });

  it("shows the Comments label, the open-thread count, and opens the thread list", async () => {
    panel.openCount = 2;
    const user = userEvent.setup();
    render(<PageCommentsToggle />);

    expect(screen.getByTestId("page-comments-toggle").textContent).toContain("Comments");
    expect(screen.getByTestId("page-comments-toggle-count").textContent).toBe("(2)");

    await user.click(screen.getByTestId("page-comments-toggle"));

    expect(panel.openThreads).toHaveBeenCalledTimes(1);
  });

  it("hides the count when no thread is open", () => {
    render(<PageCommentsToggle />);

    expect(screen.queryByTestId("page-comments-toggle-count")).toBeNull();
  });

  it("shows an unread badge with the unread thread count", () => {
    panel.unreadThreadIds = ["t1", "t2"];
    render(<PageCommentsToggle />);

    expect(screen.getByTestId("page-comments-unread-badge").textContent).toBe("2");
  });

  it("shows pressed while the panel is open", () => {
    panel.isPanelOpen = true;
    render(<PageCommentsToggle />);

    expect(screen.getByTestId("page-comments-toggle").getAttribute("aria-pressed")).toBe("true");
  });
});

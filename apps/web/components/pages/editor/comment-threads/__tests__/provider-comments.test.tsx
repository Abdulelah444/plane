/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { act, render, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment } from "@plane/types";

const { serviceState } = vi.hoisted(() => ({
  serviceState: {
    fetchThreadCopilotRuns: vi.fn(async () => [] as unknown[]),
    fetchUnreadThreads: vi.fn(async () => ({ thread_ids: [] as string[] })),
    markThreadsRead: vi.fn(async () => undefined),
  },
}));

vi.mock("@/services/page", () => ({
  PageCommentService: class {
    fetchThreadCopilotRuns = serviceState.fetchThreadCopilotRuns;
    fetchUnreadThreads = serviceState.fetchUnreadThreads;
    markThreadsRead = serviceState.markThreadsRead;
  },
}));

const { storeState, editorState } = vi.hoisted(() => {
  const state = {
    comments: [] as TPageComment[],
    fetchComments: vi.fn(async () => state.comments),
    clear: vi.fn(),
    getComments: () => state.comments,
    setThreadResolved: vi.fn(async () => []),
    createComment: vi.fn(async (..._args: unknown[]) => ({ id: "new", anchors: [] })),
    removeComment: vi.fn(async () => undefined),
    deleteThread: vi.fn(async () => undefined),
  };
  const editor = {
    insertSpotResult: { threadId: "spot-1", prefix: "before", suffix: "after" } as {
      threadId: string;
      prefix: string;
      suffix: string;
    } | null,
    setDraftSpotAtCaret: vi.fn((..._args: unknown[]) => editor.insertSpotResult),
    revealCommentThread: vi.fn(() => true),
    setResolvedCommentThreads: vi.fn(),
    setCommentThreadAriaLabels: vi.fn(),
    setActiveCommentThread: vi.fn(),
    setCommentThreadOnSelection: vi.fn(() => true),
    setDraftCommentOnSelection: vi.fn(() => true),
    removeDraftComment: vi.fn(),
    // The draft's mapped range at post time (null unless a test sets one).
    draftAnchor: null as {
      threadId: string;
      kind: "range" | "spot";
      from: number;
      to: number;
      quotedText: string;
      prefix: string;
      suffix: string;
    } | null,
    getDraftCommentAnchor: vi.fn(() => editor.draftAnchor),
    getDraftCommentThreads: vi.fn(() => [] as unknown[]),
    setCommentMarkOnRange: vi.fn(() => true),
    insertCommentSpotAtPosition: vi.fn(() => true),
    emitRealTimeUpdate: vi.fn(),
    hasCommentThread: vi.fn(() => true),
    removeCommentThread: vi.fn(),
    getSelectionContext: vi.fn(() => ({ prefix: "before", suffix: "after" })),
    getCommentThreadPositions: vi.fn((): Record<string, number> => ({}) as Record<string, number>),
    // The thread at the current selection, if any (null = no overlap).
    threadAtSelection: null as string | null,
    getCommentThreadAtSelection: vi.fn(() => editor.threadAtSelection),
  };
  return { storeState: state, editorState: editor };
});

vi.mock("@/store/page-comments", () => ({
  usePageCommentStore: () => storeState,
}));
vi.mock("@plane/i18n", () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      key === "page_comments.aria.comment_by" ? `Comment by ${String(params?.name ?? "")}` : key,
  }),
}));
vi.mock("@plane/blocks/toast", () => ({ setToast: vi.fn() }));
vi.mock("@plane/editor", () => ({
  requestPageCommentMark: vi.fn(() => true),
  waitForPageCommentMark: vi.fn(async () => true),
}));
vi.mock("@/components/issues/issue-detail/comment-threads/provider", () => ({}));
vi.mock("../open-thread-count", () => ({ pageOpenThreadCountKey: () => "key" }));
vi.mock("../gutter-card", () => ({ PageCommentGutterCard: () => null }));
vi.mock("swr", () => ({ mutate: vi.fn() }));

import { requestPageCommentMark } from "@plane/editor";
import { setToast } from "@plane/blocks/toast";
import { PageCommentThreadsProvider, usePageCommentThreads } from "../provider";
import type { TPageCommentThreadsContext } from "../provider";

let ctx: TPageCommentThreadsContext;
function Probe() {
  const value = usePageCommentThreads();
  ctx = value;
  useEffect(() => {
    value.setEditorRef({ current: editorState as never });
  }, [value]);
  return null;
}

const renderProvider = () =>
  render(
    <MemoryRouter initialEntries={["/acme/projects/p1/pages/page-1"]}>
      <PageCommentThreadsProvider workspaceSlug="acme" projectId="p1" pageId="page-1">
        <Probe />
      </PageCommentThreadsProvider>
    </MemoryRouter>
  );

const comment = (overrides: Partial<TPageComment>): TPageComment => ({
  id: "c1",
  page: "page-1",
  actor: "u1",
  comment_html: "<p>hi</p>",
  comment_stripped: "hi",
  anchors: [],
  thread_id: null,
  resolved_at: null,
  resolved_by: null,
  created_at: "2026-12-29T00:00:00Z",
  updated_at: "2026-12-29T00:00:00Z",
  ...overrides,
});

describe("PageCommentThreadsProvider.submitComment", () => {
  beforeEach(() => {
    storeState.comments = [];
    storeState.createComment.mockReset();
    storeState.createComment.mockResolvedValue({ id: "new", anchors: [] });
    editorState.insertSpotResult = { threadId: "spot-1", prefix: "before", suffix: "after" };
    editorState.threadAtSelection = null;
    editorState.draftAnchor = null;
    editorState.setDraftSpotAtCaret.mockClear();
    editorState.setDraftCommentOnSelection.mockClear();
    editorState.removeDraftComment.mockClear();
    editorState.setCommentMarkOnRange.mockClear();
    editorState.insertCommentSpotAtPosition.mockClear();
    editorState.revealCommentThread.mockClear();
    (requestPageCommentMark as unknown as ReturnType<typeof vi.fn>).mockClear();
  });

  it("sends a range anchor with quoted_text, prefix and suffix and asks the server when no draft range is left", async () => {
    editorState.emitRealTimeUpdate.mockClear();
    renderProvider();
    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "range", threadId: "r1", quotedText: "Friday", prefix: "a", suffix: "b" } }
      );
    });

    expect(storeState.createComment).toHaveBeenCalledWith("acme", "p1", "page-1", {
      comment_html: "<p>hi</p>",
      anchors: [{ thread_id: "r1", kind: "range", quoted_text: "Friday", prefix: "a", suffix: "b" }],
    });
    // No editor draft to anchor against: the server places the mark by the text.
    expect(requestPageCommentMark).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ thread_id: "r1", quoted_text: "Friday", prefix: "a", suffix: "b" })
    );
  });

  it("sends a spot anchor with kind spot and prefix/suffix and asks the server when no draft position is left", async () => {
    editorState.emitRealTimeUpdate.mockClear();
    renderProvider();
    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "spot", threadId: "s1", prefix: "before", suffix: "after" } }
      );
    });

    expect(storeState.createComment).toHaveBeenCalledWith("acme", "p1", "page-1", {
      comment_html: "<p>hi</p>",
      anchors: [{ thread_id: "s1", kind: "spot", quoted_text: "", prefix: "before", suffix: "after" }],
    });
    expect(requestPageCommentMark).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ thread_id: "s1", kind: "spot", prefix: "before", suffix: "after" })
    );
  });

  it("reuses thread_id for a reply to an existing thread without a new anchor", async () => {
    renderProvider();
    await act(async () => {
      await ctx.submitComment({ comment_html: "<p>reply</p>" }, { threadId: "r1" });
    });

    expect(storeState.createComment).toHaveBeenCalledWith("acme", "p1", "page-1", {
      comment_html: "<p>reply</p>",
      thread_id: "r1",
    });
    expect(requestPageCommentMark).not.toHaveBeenCalled();
  });

  it("posts a range comment by placing the mark at the draft's mapped range, not by re-finding text", async () => {
    editorState.draftAnchor = {
      threadId: "r1",
      kind: "range",
      from: 8,
      to: 14,
      quotedText: "Friday",
      prefix: "x",
      suffix: "y",
    };
    renderProvider();
    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "range", threadId: "r1", quotedText: "stale", prefix: "old", suffix: "old" } }
      );
    });

    // The anchor is rebuilt from the draft's current range, never the captured text.
    expect(storeState.createComment).toHaveBeenCalledWith("acme", "p1", "page-1", {
      comment_html: "<p>hi</p>",
      anchors: [{ thread_id: "r1", kind: "range", quoted_text: "Friday", prefix: "x", suffix: "y" }],
    });
    // The mark lands on the exact mapped range, so the text path is never asked.
    expect(editorState.setCommentMarkOnRange).toHaveBeenCalledWith("r1", 8, 14);
    expect(requestPageCommentMark).not.toHaveBeenCalled();
    expect(editorState.removeDraftComment).toHaveBeenCalledWith("r1");
  });

  it("posts a spot comment by inserting the node at the draft's mapped position", async () => {
    editorState.draftAnchor = {
      threadId: "s1",
      kind: "spot",
      from: 9,
      to: 9,
      quotedText: "",
      prefix: "before",
      suffix: "after",
    };
    renderProvider();
    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "spot", threadId: "s1", prefix: "old", suffix: "old" } }
      );
    });

    expect(editorState.insertCommentSpotAtPosition).toHaveBeenCalledWith("s1", 9);
    expect(requestPageCommentMark).not.toHaveBeenCalled();
    expect(storeState.createComment).toHaveBeenCalledWith("acme", "p1", "page-1", {
      comment_html: "<p>hi</p>",
      anchors: [{ thread_id: "s1", kind: "spot", quoted_text: "", prefix: "before", suffix: "after" }],
    });
  });

  it("re-reads the draft's range after the create request: an edit during the request does not misplace the mark", async () => {
    // Before the request the draft sits on 8..14. During the await an edit shifts it
    // to 11..17 (the anchor is re-read when the response lands).
    editorState.draftAnchor = {
      threadId: "r1",
      kind: "range",
      from: 8,
      to: 14,
      quotedText: "Friday",
      prefix: "x",
      suffix: "y",
    };
    renderProvider();
    storeState.createComment.mockImplementation(async () => {
      editorState.draftAnchor = {
        threadId: "r1",
        kind: "range",
        from: 11,
        to: 17,
        quotedText: "Friday",
        prefix: "ins ",
        suffix: "y",
      };
      return { id: "new", anchors: [] };
    });
    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "range", threadId: "r1", quotedText: "Friday", prefix: "x", suffix: "y" } }
      );
    });

    // The mark is written at the range read AFTER the await, not the stale one.
    expect(editorState.setCommentMarkOnRange).toHaveBeenCalledWith("r1", 11, 17);
    expect(requestPageCommentMark).not.toHaveBeenCalled();
  });

  it("when the draft's words are gone at post time, the comment is kept and no mark is guessed", async () => {
    editorState.draftAnchor = {
      threadId: "r1",
      kind: "range",
      from: 8,
      to: 14,
      quotedText: "Friday",
      prefix: "x",
      suffix: "y",
    };
    (setToast as unknown as ReturnType<typeof vi.fn>).mockClear();
    renderProvider();
    storeState.createComment.mockImplementation(async () => {
      // The words were deleted while the request was in flight (resolves to -1/-1).
      editorState.draftAnchor = {
        threadId: "r1",
        kind: "range",
        from: -1,
        to: -1,
        quotedText: "",
        prefix: "",
        suffix: "",
      };
      return { id: "new", anchors: [] };
    });
    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "range", threadId: "r1", quotedText: "Friday", prefix: "x", suffix: "y" } }
      );
    });

    // No mark placed at a guessed position, and no server text search either.
    expect(editorState.setCommentMarkOnRange).not.toHaveBeenCalled();
    expect(requestPageCommentMark).not.toHaveBeenCalled();
    // The comment still went through, and the user is told the anchor is gone.
    expect(storeState.createComment).toHaveBeenCalled();
    expect(setToast).toHaveBeenCalledWith(expect.objectContaining({ type: "warning" }));
  });

  it("inserts a spot at the caret and opens a draft card in the margin", async () => {
    renderProvider();
    act(() => ctx.startCommentAtCaret());

    expect(editorState.setDraftSpotAtCaret).toHaveBeenCalled();
    // The spot glyph is a local decoration, so the gutter shows a draft card at
    // that line with the composer focused; the panel stays closed.
    expect(ctx.isPanelOpen).toBe(false);
    expect(ctx.activeThreadId).toBeNull();
    expect(ctx.expandedThreadId).toBe("spot-1");
    expect(ctx.isDraftThread("spot-1")).toBe(true);
    expect(ctx.pendingSpot).toEqual({ kind: "spot", threadId: "spot-1", prefix: "before", suffix: "after" });
  });

  it("marks a selected quote as a local range draft in the margin and cancels its decoration", async () => {
    renderProvider();
    act(() => {
      ctx.selectionActions.onCommentSelection?.({ text: "Friday", prefix: "a", suffix: "b" });
    });

    expect(editorState.setDraftCommentOnSelection).toHaveBeenCalledTimes(1);
    const draftId = ctx.pendingQuotes[0]?.threadId;
    expect(draftId).toBeTruthy();
    expect(ctx.isDraftThread(draftId)).toBe(true);
    expect(ctx.expandedThreadId).toBe(draftId);
    expect(ctx.isPanelOpen).toBe(false);

    act(() => ctx.cancelDraft(draftId));
    expect(editorState.removeDraftComment).toHaveBeenCalledWith(draftId);
    expect(ctx.pendingQuotes).toHaveLength(0);
    expect(ctx.isDraftThread(draftId)).toBe(false);
  });

  it("keeps the panel open when a quote is selected while it is already open", async () => {
    renderProvider();
    act(() => ctx.openThreads());
    expect(ctx.isPanelOpen).toBe(true);

    act(() => {
      ctx.selectionActions.onCommentSelection?.({ text: "Friday", prefix: "a", suffix: "b" });
    });

    // The panel must stay open and hold the new draft in its pending composer.
    expect(ctx.isPanelOpen).toBe(true);
    expect(ctx.pendingQuotes).toHaveLength(1);
    expect(ctx.isDraftThread(ctx.pendingQuotes[0]?.threadId)).toBe(true);
  });

  it("opens the existing thread when the selection overlaps its range, and focuses its reply", async () => {
    // The editor reports the selection is already inside thread r1's mark: same
    // words elsewhere still start a draft, but this exact range reuses r1.
    editorState.threadAtSelection = "r1";
    storeState.comments = [
      comment({
        id: "c1",
        thread_id: "r1",
        anchors: [
          {
            thread_id: "r1",
            kind: "range",
            quoted_text: "The document names no tests",
            prefix: "",
            suffix: "",
            resolved_at: null,
            resolved_by: null,
          },
        ],
      }),
    ];
    renderProvider();
    editorState.setCommentThreadOnSelection.mockClear();

    act(() => {
      ctx.selectionActions.onCommentSelection?.({
        text: "The document names no tests",
        prefix: "a",
        suffix: "b",
      });
    });

    // No draft was created; the existing thread is opened instead, with its reply requested.
    expect(ctx.pendingQuotes).toHaveLength(0);
    expect(ctx.activeThreadId).toBe("r1");
    expect(ctx.isPanelOpen).toBe(true);
    expect(ctx.focusReplyThreadId).toBe("r1");
    expect(editorState.setCommentThreadOnSelection).not.toHaveBeenCalled();
  });

  it("starts a draft when the selection does not overlap an existing thread (repeated text)", async () => {
    // Same words, but the editor reports no thread at the selection: a fresh draft.
    editorState.threadAtSelection = null;
    renderProvider();

    act(() => {
      ctx.selectionActions.onCommentSelection?.({
        text: "The document names no tests",
        prefix: "x",
        suffix: "y",
      });
    });

    expect(ctx.pendingQuotes).toHaveLength(1);
    expect(ctx.activeThreadId).toBeNull();
  });

  it("Start a new thread here always creates a draft even when the selection overlaps a thread", async () => {
    editorState.threadAtSelection = "r1";
    renderProvider();

    act(() => {
      ctx.selectionActions.onStartNewThreadSelection?.({
        text: "The document names no tests",
        prefix: "a",
        suffix: "b",
      });
    });

    expect(ctx.pendingQuotes).toHaveLength(1);
    expect(ctx.activeThreadId).toBeNull();
  });

  it("starts a draft when the mark at the selection belongs to a fully-deleted thread", async () => {
    // A stale mark left in the live doc by a since-deleted thread must not block
    // a new draft on that range.
    editorState.threadAtSelection = "gone";
    storeState.comments = [comment({ id: "c1", thread_id: "gone", is_deleted: true })];
    renderProvider();

    act(() => {
      ctx.selectionActions.onCommentSelection?.({
        text: "The document names no tests",
        prefix: "a",
        suffix: "b",
      });
    });

    expect(ctx.pendingQuotes).toHaveLength(1);
    expect(ctx.activeThreadId).toBeNull();
  });

  it("closing the panel drops an unposted draft and its decoration", async () => {
    renderProvider();
    act(() => {
      ctx.selectionActions.onCommentSelection?.({ text: "Unposted", prefix: "a", suffix: "b" });
    });
    const draftId = ctx.pendingQuotes[0]?.threadId;
    expect(draftId).toBeTruthy();
    expect(ctx.isDraftThread(draftId)).toBe(true);
    editorState.removeDraftComment.mockClear();

    act(() => ctx.closeThread());

    expect(ctx.pendingQuotes).toHaveLength(0);
    expect(ctx.isDraftThread(draftId)).toBe(false);
    expect(editorState.removeDraftComment).toHaveBeenCalledWith(draftId);
  });

  it("groups range and spot threads into one list with their kind", async () => {
    storeState.comments = [
      comment({
        id: "c1",
        thread_id: "r1",
        anchors: [
          {
            thread_id: "r1",
            kind: "range",
            quoted_text: "Friday",
            prefix: "",
            suffix: "",
            resolved_at: null,
            resolved_by: null,
          },
        ],
      }),
      comment({
        id: "c2",
        thread_id: "s1",
        anchors: [
          {
            thread_id: "s1",
            kind: "spot",
            quoted_text: "",
            prefix: "a",
            suffix: "b",
            resolved_at: null,
            resolved_by: null,
          },
        ],
      }),
      comment({ id: "c3", thread_id: "s2", anchors: [] }),
    ];
    renderProvider();
    await waitFor(() => expect(ctx).toBeTruthy());

    const threads = ctx.getThreads();
    expect(threads.map((thread) => [thread.threadId, thread.kind])).toEqual([
      ["r1", "range"],
      ["s1", "spot"],
      ["s2", "spot"],
    ]);
    expect(ctx.getOpenThreadCount()).toBe(3);
  });

  it("hides the margin gutter while the docked pane is open and restores it on close", () => {
    renderProvider();
    expect(ctx.selectionActions.isCommentGutterVisible).toBe(true);

    act(() => ctx.openThreads());
    expect(ctx.isPanelOpen).toBe(true);
    expect(ctx.selectionActions.isCommentGutterVisible).toBe(false);

    act(() => ctx.closeThread());
    expect(ctx.isPanelOpen).toBe(false);
    expect(ctx.selectionActions.isCommentGutterVisible).toBe(true);
  });

  it("exposes the threads' anchor positions from the editor", () => {
    editorState.getCommentThreadPositions = vi.fn(() => ({ r1: 5, s1: 20 }));
    renderProvider();
    expect(ctx.getAnchorPositions()).toEqual({ r1: 5, s1: 20 });
  });

  it("opens and reveals a thread on a highlight/gutter click", async () => {
    renderProvider();
    act(() => ctx.selectionActions.onCommentThreadClick?.("r1"));

    expect(ctx.activeThreadId).toBe("r1");
    expect(ctx.isPanelOpen).toBe(true);
    expect(editorState.revealCommentThread).toHaveBeenCalledWith("r1");
  });

  it("labels the threaded anchors with the author name and tracks the active thread", async () => {
    storeState.comments = [
      comment({
        id: "c1",
        actor_detail: {
          id: "u1",
          first_name: "Ada",
          last_name: "Lovelace",
          display_name: "Ada Lovelace",
          email: "ada@example.com",
          avatar_url: "",
          is_bot: false,
        },
        thread_id: "s1",
        anchors: [
          {
            thread_id: "s1",
            kind: "spot",
            quoted_text: "",
            prefix: "a",
            suffix: "b",
            resolved_at: null,
            resolved_by: null,
          },
        ],
      }),
    ];
    renderProvider();
    await waitFor(() =>
      expect(editorState.setCommentThreadAriaLabels).toHaveBeenCalledWith({ s1: "Comment by Ada Lovelace" })
    );
    expect(ctx.getOpenThreadCount()).toBe(1);

    act(() => ctx.hoverThread("s1"));
    expect(ctx.hoveredThreadId).toBe("s1");
    expect(editorState.setActiveCommentThread).toHaveBeenLastCalledWith("s1");
    act(() => ctx.hoverThread(null));
    expect(editorState.setActiveCommentThread).toHaveBeenLastCalledWith(null);
  });

  it("copies the existing ?thread=<id> link for a thread", () => {
    const writeText = vi.fn(async (_text: string) => undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    renderProvider();

    act(() => ctx.copyThreadLink("thread-9"));

    expect(writeText).toHaveBeenCalledTimes(1);
    const copied = new URL(writeText.mock.calls[0][0] as string);
    expect(copied.searchParams.get("thread")).toBe("thread-9");
  });

  it("marks a thread unread and clears the unread dot once it is opened", () => {
    renderProvider();
    act(() => ctx.markThreadUnread("r1"));
    expect(ctx.unreadThreadIds).toContain("r1");
    expect(ctx.isThreadUnread("r1")).toBe(true);
    expect(ctx.isPanelOpen).toBe(false);

    act(() => ctx.openThread("r1"));
    expect(ctx.isThreadUnread("r1")).toBe(false);
    expect(ctx.activeThreadId).toBe("r1");
  });

  it("deletes a thread through the store and drops its highlight", async () => {
    storeState.deleteThread.mockReset();
    storeState.deleteThread.mockResolvedValue(undefined);
    renderProvider();
    act(() => ctx.openThread("r1"));

    await act(async () => {
      await ctx.deleteThread("r1");
    });

    expect(storeState.deleteThread).toHaveBeenCalledWith("acme", "p1", "page-1", "r1");
    expect(editorState.removeCommentThread).toHaveBeenCalledWith("r1");
    expect(ctx.activeThreadId).toBeNull();
  });
});

const providerTree = () => (
  <MemoryRouter initialEntries={["/acme/projects/p1/pages/page-1"]}>
    <PageCommentThreadsProvider workspaceSlug="acme" projectId="p1" pageId="page-1">
      <Probe />
    </PageCommentThreadsProvider>
  </MemoryRouter>
);

describe("PageCommentThreadsProvider Copilot mention polling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    storeState.comments = [];
    storeState.fetchComments.mockReset();
    storeState.fetchComments.mockResolvedValue([]);
    serviceState.fetchThreadCopilotRuns.mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("polls the runs and comments after a comment is posted until the bot reply lands", async () => {
    const view = render(providerTree());
    // A mention comment was just posted, then the background task posted the
    // bot's reply row — both appear as comments without a manual refresh.
    storeState.comments = [comment({ id: "c1", comment_html: "<p>@copilot check this</p>" })];
    view.rerender(providerTree());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(serviceState.fetchThreadCopilotRuns).toHaveBeenCalled();
    expect(storeState.fetchComments).toHaveBeenCalledWith("acme", "p1", "page-1");

    const callsAfterReply = storeState.fetchComments.mock.calls.length;
    storeState.comments = [
      comment({ id: "c1", comment_html: "<p>@copilot check this</p>" }),
      comment({ id: "c2", actor: "bot-1", comment_html: "", actor_detail: { is_bot: true } as never }),
    ];
    view.rerender(providerTree());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    // The bot's reply is there: the mention watch stops polling.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(storeState.fetchComments.mock.calls.length).toBe(callsAfterReply + 1);
  });
});

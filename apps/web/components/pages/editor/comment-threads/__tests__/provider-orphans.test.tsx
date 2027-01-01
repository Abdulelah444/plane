/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/** Orphans on a page: a thread whose mark is gone is re-placed from its quote or
 * spot context, and when that fails it stays in the pane only, marked orphaned. */

import { useEffect } from "react";
import { act, render, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment } from "@plane/types";

const { storeState, editorState } = vi.hoisted(() => {
  const state = {
    comments: [] as TPageComment[],
    loader: undefined as "fetch" | "create" | "mutate" | undefined,
    fetchComments: vi.fn(async () => state.comments),
    clear: vi.fn(),
    getComments: () => state.comments,
    setThreadResolved: vi.fn(async () => []),
    createComment: vi.fn(async () => ({ id: "new", anchors: [] })),
    removeComment: vi.fn(async () => undefined),
    deleteThread: vi.fn(async () => undefined),
  };
  const editor = {
    present: new Set<string>(),
    hasCommentThread: vi.fn((threadId: string) => editor.present.has(threadId)),
    getCommentThreadPositions: vi.fn(() =>
      Object.fromEntries(Array.from(editor.present).map((id, index) => [id, index]))
    ),
    removeCommentThread: vi.fn((threadId: string) => editor.present.delete(threadId)),
    setResolvedCommentThreads: vi.fn(),
    setCommentThreadAriaLabels: vi.fn(),
    setActiveCommentThread: vi.fn(),
    emitRealTimeUpdate: vi.fn(),
    revealCommentThread: vi.fn(() => true),
  };
  return { storeState: state, editorState: editor };
});

vi.mock("@/store/page-comments", () => ({ usePageCommentStore: () => storeState }));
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

const rangeThread = (threadId: string, quoted: string): TPageComment =>
  ({
    id: `c-${threadId}`,
    page: "page-1",
    actor: "u1",
    comment_html: "<p>hi</p>",
    comment_stripped: "hi",
    thread_id: threadId,
    resolved_at: null,
    resolved_by: null,
    created_at: "2026-12-29T00:00:00Z",
    updated_at: "2026-12-29T00:00:00Z",
    anchors: [
      {
        id: `a-${threadId}`,
        kind: "range",
        thread_id: threadId,
        quoted_text: quoted,
        prefix: "before ",
        suffix: " after",
        target: null,
        resolved_at: null,
        resolved_by: null,
      },
    ],
  }) as unknown as TPageComment;

const spotThread = (threadId: string): TPageComment =>
  ({
    ...rangeThread(threadId, ""),
    anchors: [
      {
        id: `a-${threadId}`,
        kind: "spot",
        thread_id: threadId,
        quoted_text: "",
        prefix: "before ",
        suffix: " after",
        target: null,
        resolved_at: null,
        resolved_by: null,
      },
    ],
  }) as unknown as TPageComment;

describe("PageCommentThreadsProvider orphans", () => {
  beforeEach(() => {
    storeState.comments = [];
    storeState.loader = undefined;
    editorState.present = new Set<string>();
    editorState.hasCommentThread.mockClear();
    editorState.getCommentThreadPositions.mockClear();
    editorState.removeCommentThread.mockClear();
    editorState.emitRealTimeUpdate.mockClear();
    (requestPageCommentMark as unknown as ReturnType<typeof vi.fn>).mockClear();
  });

  it("re-places a lost range anchor from its quote and keeps it anchored when it lands", async () => {
    storeState.comments = [rangeThread("r1", "Friday at noon")];
    renderProvider();

    await waitFor(() => {
      expect(requestPageCommentMark).toHaveBeenCalledWith(
        editorState.emitRealTimeUpdate,
        expect.objectContaining({ thread_id: "r1", quoted_text: "Friday at noon", prefix: "before ", suffix: " after" })
      );
    });
    // The live server placed it: the thread is anchored again.
    editorState.present.add("r1");
    await act(async () => {
      ctx.getThreads();
    });
    expect(ctx.isThreadOrphaned("r1")).toBe(false);
    expect(ctx.getThreads().find((thread) => thread.threadId === "r1")?.orphaned).toBe(false);
  });

  it("re-places a lost spot from its prefix/suffix context, never from an empty quote", async () => {
    storeState.comments = [spotThread("s1")];
    renderProvider();

    await waitFor(() => {
      expect(requestPageCommentMark).toHaveBeenCalledWith(
        editorState.emitRealTimeUpdate,
        expect.objectContaining({ thread_id: "s1", kind: "spot", quoted_text: "", prefix: "before ", suffix: " after" })
      );
    });
  });

  it("marks a thread orphaned when its anchor cannot be re-placed", async () => {
    storeState.comments = [rangeThread("r-gone", "text that was deleted")];
    renderProvider();

    await waitFor(() => expect(requestPageCommentMark).toHaveBeenCalled());
    await waitFor(() => {
      expect(ctx.isThreadOrphaned("r-gone")).toBe(true);
      expect(ctx.getThreads().find((thread) => thread.threadId === "r-gone")?.orphaned).toBe(true);
    });
  });

  it("leaves an anchored thread alone and does not re-place it", async () => {
    storeState.comments = [rangeThread("r-ok", "still here")];
    editorState.present = new Set(["r-ok"]);
    renderProvider();

    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(requestPageCommentMark).not.toHaveBeenCalled();
    expect(ctx.isThreadOrphaned("r-ok")).toBe(false);
    expect(ctx.getThreads().find((thread) => thread.threadId === "r-ok")?.orphaned).toBe(false);
  });

  it("self-heals: strips a mark whose thread has no live comment, once", async () => {
    // An orphan mark left behind by a deleted thread — no comment anywhere.
    storeState.comments = [rangeThread("r-live", "kept")];
    editorState.present = new Set(["r-live", "r-deleted"]);
    renderProvider();

    await waitFor(() => {
      expect(editorState.removeCommentThread).toHaveBeenCalledTimes(1);
    });
    expect(editorState.removeCommentThread).toHaveBeenCalledWith("r-deleted");
    expect(editorState.present.has("r-live")).toBe(true);
  });

  it("self-heals: does not strip a mark for a live thread, even without its anchor", async () => {
    // The thread has a comment (thread_id known) but no anchor — still live.
    storeState.comments = [
      {
        id: "c-live",
        page: "page-1",
        actor: "u1",
        comment_html: "<p>hi</p>",
        comment_stripped: "hi",
        thread_id: "r-known",
        resolved_at: null,
        resolved_by: null,
        created_at: "2026-12-29T00:00:00Z",
        updated_at: "2026-12-29T00:00:00Z",
        anchors: [],
      },
    ] as unknown as TPageComment[];
    editorState.present = new Set(["r-known"]);
    renderProvider();

    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(editorState.removeCommentThread).not.toHaveBeenCalled();
    expect(editorState.present.has("r-known")).toBe(true);
  });

  it("self-heals: skips stripping while comments are still loading", async () => {
    storeState.loader = "fetch";
    editorState.present = new Set(["r-deleted"]);
    renderProvider();

    // Comments are still in flight: every mark looks orphaned, so do nothing
    // until the fetch lands (a fresh comment would be stripped by mistake).
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(editorState.removeCommentThread).not.toHaveBeenCalled();
    expect(editorState.present.has("r-deleted")).toBe(true);
  });
});

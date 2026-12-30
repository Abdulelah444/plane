/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { act, render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment } from "@plane/types";

const { storeState, editorState, issueService, toasts } = vi.hoisted(() => {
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
    newCommentAtCaret: vi.fn(() => ({ threadId: "spot-1", prefix: "before", suffix: "after" })),
    revealCommentThread: vi.fn(() => true),
    setResolvedCommentThreads: vi.fn(),
    setCommentThreadAriaLabels: vi.fn(),
    setActiveCommentThread: vi.fn(),
    setCommentThreadOnSelection: vi.fn(() => true),
    emitRealTimeUpdate: vi.fn(),
    hasCommentThread: vi.fn(() => true),
    removeCommentThread: vi.fn(),
    getSelectionContext: vi.fn(() => ({ prefix: "before", suffix: "after" })),
    getCommentThreadPositions: vi.fn(() => ({})),
  };
  const service = {
    placeDescriptionCommentMarks: vi.fn(async () => ({
      id: "i1",
      description_html: "",
      placed: ["s1"] as string[],
      unplaced: [] as string[],
    })),
  };
  return { storeState: state, editorState: editor, issueService: service, toasts: vi.fn() };
});

vi.mock("@/store/page-comments", () => ({ usePageCommentStore: () => storeState }));
vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@plane/blocks/toast", () => ({ setToast: toasts }));
vi.mock("@plane/editor", () => ({
  requestPageCommentMark: vi.fn(() => true),
  waitForPageCommentMark: vi.fn(async () => true),
}));
vi.mock("@/services/issue", () => ({
  IssueCommentService: class {
    placeDescriptionCommentMarks = issueService.placeDescriptionCommentMarks;
  },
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

const renderProvider = (compact: boolean) =>
  render(
    <MemoryRouter initialEntries={["/acme/browse/QA-2"]}>
      <PageCommentThreadsProvider workspaceSlug="acme" projectId="p1" pageId="i1" kind="issue" compact={compact}>
        <Probe />
      </PageCommentThreadsProvider>
    </MemoryRouter>
  );

beforeEach(() => {
  storeState.comments = [];
  storeState.createComment.mockReset();
  storeState.createComment.mockResolvedValue({ id: "new", anchors: [] });
  issueService.placeDescriptionCommentMarks.mockClear();
  (requestPageCommentMark as unknown as ReturnType<typeof vi.fn>).mockClear();
  toasts.mockClear();
});

describe("PageCommentThreadsProvider (issue description)", () => {
  it("places the anchor through the issue description mark endpoint, not the live page mark request", async () => {
    renderProvider(false);

    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>Which noon?</p>" },
        { target: { kind: "range", threadId: "r1", quotedText: "Friday", prefix: "a", suffix: "b" } }
      );
    });

    expect(storeState.createComment).toHaveBeenCalledWith("acme", "p1", "i1", {
      comment_html: "<p>Which noon?</p>",
      anchors: [{ thread_id: "r1", kind: "range", quoted_text: "Friday", prefix: "a", suffix: "b" }],
    });
    expect(issueService.placeDescriptionCommentMarks).toHaveBeenCalledWith("acme", "p1", "i1", [
      { thread_id: "r1", quoted_text: "Friday", prefix: "a", suffix: "b" },
    ]);
    expect(requestPageCommentMark).not.toHaveBeenCalled();
  });

  it("warns when the server reports the quote was not found in the stored description", async () => {
    issueService.placeDescriptionCommentMarks.mockResolvedValueOnce({
      id: "i1",
      description_html: "",
      placed: [],
      unplaced: ["r1"],
    });
    renderProvider(false);

    await act(async () => {
      await ctx.submitComment(
        { comment_html: "<p>hi</p>" },
        { target: { kind: "range", threadId: "r1", quotedText: "Missing", prefix: "", suffix: "" } }
      );
    });

    expect(toasts).toHaveBeenCalledWith(expect.objectContaining({ type: "warning" }));
  });

  it("compact mode asks the gutter for markers only and the panel for the sheet", () => {
    renderProvider(true);
    expect(ctx.selectionActions.markerOnlyGutter).toBe(true);
    expect(ctx.isSheet).toBe(true);

    renderProvider(false);
    expect(ctx.selectionActions.markerOnlyGutter).toBe(false);
    expect(ctx.isSheet).toBe(false);
  });
});

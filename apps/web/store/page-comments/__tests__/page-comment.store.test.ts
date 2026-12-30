/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TPageComment, TPageCommentReaction } from "@plane/types";

const mocks = vi.hoisted(() => ({
  createCommentReaction: vi.fn(),
  deleteCommentReaction: vi.fn(),
  fetchCommentReactions: vi.fn(),
}));

vi.mock("@/services/page", () => ({
  PageCommentService: class {
    fetchCommentReactions = mocks.fetchCommentReactions;
    createCommentReaction = mocks.createCommentReaction;
    deleteCommentReaction = mocks.deleteCommentReaction;
  },
}));

import { PageCommentStore } from "../page-comment.store";

const makeComment = (overrides: Partial<TPageComment> = {}): TPageComment => ({
  id: "c1",
  page: "page-1",
  actor: "u1",
  comment_html: "<p>hi</p>",
  comment_stripped: "hi",
  anchors: [],
  reactions: [],
  thread_id: "t1",
  resolved_at: null,
  resolved_by: null,
  created_at: "2026-12-29T00:00:00Z",
  updated_at: "2026-12-29T00:00:00Z",
  ...overrides,
});

const reaction = (overrides: Partial<TPageCommentReaction> = {}): TPageCommentReaction => ({
  id: "r1",
  actor: "u1",
  display_name: "Ada",
  reaction: "128077",
  ...overrides,
});

describe("PageCommentStore.reactToComment", () => {
  let store: PageCommentStore;

  beforeEach(() => {
    mocks.createCommentReaction.mockReset();
    mocks.deleteCommentReaction.mockReset();
    store = new PageCommentStore();
    store.comments = { c1: makeComment() };
    store.commentIds = ["c1"];
  });

  it("adds the reaction when the user has not reacted with it", async () => {
    mocks.createCommentReaction.mockResolvedValue(reaction());
    await store.reactToComment("ws", "p1", "page-1", "c1", "128077", "u1");
    expect(mocks.createCommentReaction).toHaveBeenCalledWith("ws", "p1", "page-1", "c1", "128077");
    expect(mocks.deleteCommentReaction).not.toHaveBeenCalled();
    expect(store.comments.c1.reactions?.map((entry) => entry.reaction)).toEqual(["128077"]);
  });

  it("removes the user's own reaction when clicking it again", async () => {
    // Someone else's reaction alone must not be removed by the current user.
    store.comments.c1 = makeComment({ reactions: [reaction({ id: "r0", actor: "u2" })] });
    mocks.createCommentReaction.mockResolvedValue(reaction());
    await store.reactToComment("ws", "p1", "page-1", "c1", "128077", "u1");
    expect(store.comments.c1.reactions?.map((entry) => entry.id)).toEqual(["r0", "r1"]);

    mocks.deleteCommentReaction.mockResolvedValue(undefined);
    await store.reactToComment("ws", "p1", "page-1", "c1", "128077", "u1");
    expect(mocks.deleteCommentReaction).toHaveBeenCalledWith("ws", "p1", "page-1", "c1", "128077");
    expect(store.comments.c1.reactions?.map((entry) => entry.id)).toEqual(["r0"]);
  });
});

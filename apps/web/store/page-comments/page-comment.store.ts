/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, makeObservable, observable, runInAction } from "mobx";
// plane imports
import type { TCommentTargetKind, TPageComment, TPageCommentMark, TPageCommentReaction } from "@plane/types";
// services
import { PageCommentService } from "@/services/page";

/**
 * The comments on one page, kept in a small store rather than the page store so
 * the page's own instance data stays about the document.
 *
 * A page body is collaborative: comments arrive through this service only, and
 * the highlight they reference lives inside the Yjs document (the server writes
 * it, then the live server converges it to everyone). Nothing here edits the
 * body.
 */
export class PageCommentStore {
  // observables
  comments: Record<string, TPageComment> = {};
  commentIds: string[] = [];
  loader: "fetch" | "create" | "mutate" | undefined;
  // services
  private service = new PageCommentService();
  /** What the store's comments belong to: a page body or a work item description. */
  private kind: TCommentTargetKind;

  constructor(kind: TCommentTargetKind = "page") {
    this.kind = kind;
    makeObservable(this, {
      comments: observable,
      commentIds: observable.ref,
      loader: observable.ref,
      fetchComments: action,
      createComment: action,
      setThreadResolved: action,
      updateComment: action,
      removeComment: action,
      deleteThread: action,
      reactToComment: action,
      clear: action,
    });
  }

  fetchComments = async (workspaceSlug: string, projectId: string, pageId: string): Promise<TPageComment[]> => {
    runInAction(() => {
      this.loader = "fetch";
    });
    try {
      const comments = await this.service.fetchComments(workspaceSlug, projectId, pageId, this.kind);
      runInAction(() => {
        this.comments = Object.fromEntries(comments.map((comment) => [comment.id, comment]));
        this.commentIds = comments.map((comment) => comment.id);
      });
      return comments;
    } finally {
      runInAction(() => {
        this.loader = undefined;
      });
    }
  };

  createComment = async (
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    data: { comment_html: string; anchors?: TPageCommentMark[]; thread_id?: string }
  ): Promise<TPageComment> => {
    const comment = await this.service.createComment(workspaceSlug, projectId, pageId, data, this.kind);
    runInAction(() => {
      this.comments[comment.id] = comment;
      this.commentIds = [...this.commentIds, comment.id];
    });
    return comment;
  };

  setThreadResolved = async (
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    threadId: string,
    resolved: boolean
  ): Promise<void> => {
    const updated = await this.service.setThreadResolved(
      workspaceSlug,
      projectId,
      pageId,
      threadId,
      resolved,
      this.kind
    );
    runInAction(() => {
      updated.forEach((comment) => {
        this.comments[comment.id] = comment;
      });
    });
  };

  updateComment = async (
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string,
    data: { comment_html: string }
  ): Promise<TPageComment> => {
    const updated = await this.service.updateComment(workspaceSlug, projectId, pageId, commentId, data, this.kind);
    runInAction(() => {
      this.comments[commentId] = updated;
    });
    return updated;
  };

  removeComment = async (
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string
  ): Promise<void> => {
    const tombstone = await this.service.deleteComment(workspaceSlug, projectId, pageId, commentId, this.kind);
    runInAction(() => {
      if (tombstone) {
        // The first comment of a thread with replies stays as "comment deleted".
        this.comments[commentId] = tombstone;
        return;
      }
      delete this.comments[commentId];
      this.commentIds = this.commentIds.filter((id) => id !== commentId);
    });
  };

  deleteThread = async (workspaceSlug: string, projectId: string, pageId: string, threadId: string): Promise<void> => {
    await this.service.deleteThread(workspaceSlug, projectId, pageId, threadId, this.kind);
    // A thread can be an extra anchor on a comment that stays in another
    // thread, so read back what the server kept.
    await this.fetchComments(workspaceSlug, projectId, pageId);
  };

  /**
   * Toggle the current user's reaction on a comment: add it when absent, remove
   * it when present. Reactions live on the comment row, so only that comment is
   * replaced once the server confirms.
   */
  reactToComment = async (
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string,
    reaction: string,
    currentUserId: string
  ): Promise<void> => {
    const comment = this.comments[commentId];
    if (!comment) return;
    const existing = comment.reactions ?? [];
    const mine = existing.find((entry) => entry.actor === currentUserId && entry.reaction === reaction);
    let next: TPageCommentReaction[];
    if (mine) {
      await this.service.deleteCommentReaction(workspaceSlug, projectId, pageId, commentId, reaction);
      next = existing.filter((entry) => entry.id !== mine.id);
    } else {
      const created = await this.service.createCommentReaction(workspaceSlug, projectId, pageId, commentId, reaction);
      next = [...existing, created];
    }
    runInAction(() => {
      const latest = this.comments[commentId];
      if (latest) this.comments[commentId] = { ...latest, reactions: next };
    });
  };

  /** Throw the page's comments away (the page is gone or switched). */
  clear = (): void => {
    runInAction(() => {
      this.comments = {};
      this.commentIds = [];
    });
  };

  getComments = (): TPageComment[] => this.commentIds.map((id) => this.comments[id]).filter(Boolean);
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// types
import { API_BASE_URL } from "@plane/constants";
import type {
  TCommentTargetKind,
  TPageComment,
  TPageCommentMark,
  TPageCommentReaction,
  TThreadCopilotCard,
  TThreadCopilotDecision,
  TThreadCopilotRun,
} from "@plane/types";
// services
import { APIService } from "@/services/api.service";

/** A page comment as the create endpoint expects it. */
export type TPageCommentCreate = {
  comment_html: string;
  anchors?: TPageCommentMark[];
  /** Reply to an existing thread on the same document (anchored or spot). */
  thread_id?: string;
};

/**
 * Comments on a page, or on a work item description, and their thread state.
 *
 * Both surfaces share the same contract (one anchored comment model, thread
 * ids, resolve/reopen, tombstones); only the URL segment differs. A page body
 * is a Yjs document the live server owns, so nothing here writes the body for
 * a page; a work item description is plain HTML and its marks are placed by
 * the comment-marks endpoint.
 */
export class PageCommentService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  private baseUrl(workspaceSlug: string, projectId: string, targetId: string, kind: TCommentTargetKind): string {
    if (kind === "issue") {
      return `/api/workspaces/${workspaceSlug}/projects/${projectId}/issues/${targetId}`;
    }
    return `/api/workspaces/${workspaceSlug}/projects/${projectId}/pages/${targetId}`;
  }

  private commentsPath(kind: TCommentTargetKind): string {
    return kind === "issue" ? "description-comments" : "comments";
  }

  private threadsPath(kind: TCommentTargetKind): string {
    return kind === "issue" ? "description-comments/threads" : "comment-threads";
  }

  private copilotPath(kind: TCommentTargetKind): string {
    return kind === "issue" ? "description-comments/copilot" : "comment-copilot";
  }

  async fetchComments(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    kind: TCommentTargetKind = "page"
  ): Promise<TPageComment[]> {
    return this.get(`${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.commentsPath(kind)}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createComment(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    data: TPageCommentCreate,
    kind: TCommentTargetKind = "page"
  ): Promise<TPageComment> {
    return this.post(`${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.commentsPath(kind)}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateComment(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    commentId: string,
    data: { comment_html: string },
    kind: TCommentTargetKind = "page"
  ): Promise<TPageComment> {
    return this.patch(
      `${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.commentsPath(kind)}/${commentId}/`,
      data
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteComment(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    commentId: string,
    kind: TCommentTargetKind = "page"
  ): Promise<TPageComment | null> {
    // Deleting the first comment of a thread with replies leaves a tombstone
    // (comment deleted) and answers with it; anything else is removed (204).
    return this.delete(
      `${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.commentsPath(kind)}/${commentId}/`
    )
      .then((response) => (response?.data as TPageComment | undefined) ?? null)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteThread(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    threadId: string,
    kind: TCommentTargetKind = "page"
  ): Promise<void> {
    return this.delete(
      `${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.threadsPath(kind)}/${threadId}/`
    )
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async setThreadResolved(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    threadId: string,
    resolved: boolean,
    kind: TCommentTargetKind = "page"
  ): Promise<TPageComment[]> {
    const action = resolved ? "resolve" : "reopen";
    return this.post(
      `${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.threadsPath(kind)}/${threadId}/${action}/`
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Copilot replies (and their approval cards) in a page's or description's threads. */
  async fetchThreadCopilotRuns(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    kind: TCommentTargetKind = "page",
    threadId?: string
  ): Promise<TThreadCopilotRun[]> {
    const query = threadId ? `?thread_id=${encodeURIComponent(threadId)}` : "";
    return this.get(`${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.copilotPath(kind)}/${query}`)
      .then((response) => (response?.data?.runs ?? []) as TThreadCopilotRun[])
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Approve, reject or skip one in-thread Copilot approval card. */
  async decideThreadCopilotCard(
    workspaceSlug: string,
    projectId: string,
    targetId: string,
    kind: TCommentTargetKind,
    proposalId: string,
    outcome: Extract<TThreadCopilotCard["status"], "approved" | "rejected" | "skipped">,
    note?: string
  ): Promise<TThreadCopilotDecision> {
    return this.post(`${this.baseUrl(workspaceSlug, projectId, targetId, kind)}/${this.copilotPath(kind)}/`, {
      proposal_id: proposalId,
      outcome,
      ...(note ? { note } : {}),
    })
      .then((response) => response?.data as TThreadCopilotDecision)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** The reactions on one page comment. */
  async fetchCommentReactions(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string
  ): Promise<TPageCommentReaction[]> {
    return this.get(`${this.baseUrl(workspaceSlug, projectId, pageId, "page")}/comments/${commentId}/reactions/`)
      .then((response) => response?.data ?? [])
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Add the current user's reaction to a page comment (`reaction` is the emoji code string). */
  async createCommentReaction(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string,
    reaction: string
  ): Promise<TPageCommentReaction> {
    return this.post(`${this.baseUrl(workspaceSlug, projectId, pageId, "page")}/comments/${commentId}/reactions/`, {
      reaction,
    })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Remove the current user's reaction to a page comment. */
  async deleteCommentReaction(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string,
    reaction: string
  ): Promise<void> {
    return this.delete(
      `${this.baseUrl(workspaceSlug, projectId, pageId, "page")}/comments/${commentId}/reactions/${reaction}/`
    )
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** The current user's unread comment threads on a page, and their count. */
  async fetchUnreadThreads(
    workspaceSlug: string,
    projectId: string,
    pageId: string
  ): Promise<{ thread_ids: string[]; count: number }> {
    return this.get(`/api/workspaces/${workspaceSlug}/projects/${projectId}/pages/${pageId}/comments/unread/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Mark the current user's unread comment notifications for a page (or one thread) read. */
  async markThreadsRead(workspaceSlug: string, projectId: string, pageId: string, threadId?: string): Promise<void> {
    return this.post(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/pages/${pageId}/comments/unread/`,
      threadId ? { thread_id: threadId } : {}
    )
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}

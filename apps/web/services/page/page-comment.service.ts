/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// types
import { API_BASE_URL } from "@plane/constants";
import type { TPageComment, TPageCommentMark } from "@plane/types";
// services
import { APIService } from "@/services/api.service";

/** A page comment as the create endpoint expects it. */
export type TPageCommentCreate = {
  comment_html: string;
  anchors?: TPageCommentMark[];
  /** Reply to an existing thread on the same page (anchored, spot or legacy general). */
  thread_id?: string;
};

/**
 * Comments on a page, and their thread state.
 *
 * The page body is a Yjs document the live server owns; its highlight is put
 * there by the live server (see the `page_comment_mark` stateless message), so
 * nothing here writes the body. This service only stores the comments.
 */
export class PageCommentService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  private baseUrl(workspaceSlug: string, projectId: string, pageId: string): string {
    return `/api/workspaces/${workspaceSlug}/projects/${projectId}/pages/${pageId}`;
  }

  async fetchComments(workspaceSlug: string, projectId: string, pageId: string): Promise<TPageComment[]> {
    return this.get(`${this.baseUrl(workspaceSlug, projectId, pageId)}/comments/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createComment(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    data: TPageCommentCreate
  ): Promise<TPageComment> {
    return this.post(`${this.baseUrl(workspaceSlug, projectId, pageId)}/comments/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateComment(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string,
    data: { comment_html: string }
  ): Promise<TPageComment> {
    return this.patch(`${this.baseUrl(workspaceSlug, projectId, pageId)}/comments/${commentId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteComment(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    commentId: string
  ): Promise<TPageComment | null> {
    // Deleting the first comment of a thread with replies leaves a tombstone
    // (comment deleted) and answers with it; anything else is removed (204).
    return this.delete(`${this.baseUrl(workspaceSlug, projectId, pageId)}/comments/${commentId}/`)
      .then((response) => (response?.data as TPageComment | undefined) ?? null)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteThread(workspaceSlug: string, projectId: string, pageId: string, threadId: string): Promise<void> {
    return this.delete(`${this.baseUrl(workspaceSlug, projectId, pageId)}/comment-threads/${threadId}/`)
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async setThreadResolved(
    workspaceSlug: string,
    projectId: string,
    pageId: string,
    threadId: string,
    resolved: boolean
  ): Promise<TPageComment[]> {
    const action = resolved ? "resolve" : "reopen";
    return this.post(`${this.baseUrl(workspaceSlug, projectId, pageId)}/comment-threads/${threadId}/${action}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}

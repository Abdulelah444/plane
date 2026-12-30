/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// plane types
import { API_BASE_URL } from "@plane/constants";
import type { TCreateCommentData, TIssueComment, TIssueServiceType } from "@plane/types";
import { EIssueServiceType } from "@plane/types";
// services
import { APIService } from "@/services/api.service";
import { FileUploadService } from "@/services/file-upload.service";

export class IssueCommentService extends APIService {
  private fileUploadService: FileUploadService;
  private serviceType: TIssueServiceType;

  constructor(serviceType: TIssueServiceType = EIssueServiceType.ISSUES) {
    super(API_BASE_URL);
    // upload service
    this.fileUploadService = new FileUploadService();
    this.serviceType = serviceType;
  }

  async getIssueComments(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    params:
      | {
          created_at__gt: string;
        }
      | object = {}
  ): Promise<TIssueComment[]> {
    return this.get(`/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/history/`, {
      params: {
        activity_type: `${this.serviceType === EIssueServiceType.EPICS ? "epic-comment" : "issue-comment"}`,
        ...params,
      },
    })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createIssueComment(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    data: TCreateCommentData
  ): Promise<TIssueComment> {
    return this.post(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/comments/`,
      data
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async patchIssueComment(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    commentId: string,
    data: Partial<TIssueComment>
  ): Promise<TIssueComment> {
    return this.patch(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/comments/${commentId}/`,
      data
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteIssueComment(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    commentId: string
  ): Promise<void> {
    return this.delete(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/comments/${commentId}/`
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * Resolve (or reopen) a comment thread. The server writes the resolve state to
   * every anchor sharing `threadId`, so the response lists the updated anchors.
   */
  async setThreadResolved(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    threadId: string,
    resolved: boolean
  ): Promise<Array<{ thread_id: string; resolved_at: string | null }>> {
    const action = resolved ? "resolve" : "reopen";
    return this.post(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/comment-threads/${threadId}/${action}/`
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * Add or remove comment marks on the work item description. The server only
   * accepts a `description_html` whose content (minus marks) is unchanged, so it
   * can never edit the body — it just records which ranges carry a thread id.
   */
  async updateDescriptionCommentMarks(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    descriptionHtml: string
  ): Promise<{ id: string; description_html: string; description_stripped: string }> {
    return this.patch(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/comment-marks/`,
      { description_html: descriptionHtml }
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * Place the anchors named by `marks` (a range or a caret spot) into the stored
   * description. The server only writes the wrappers — the content is untouched —
   * and reports which anchors it found (`placed`) and which it could not
   * (`unplaced`).
   */
  async placeDescriptionCommentMarks(
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    marks: Array<{ thread_id: string; kind?: "range" | "spot"; quoted_text?: string; prefix?: string; suffix?: string }>
  ): Promise<{
    id: string;
    description_html: string;
    description_stripped?: string;
    placed: string[];
    unplaced: string[];
  }> {
    return this.patch(
      `/api/workspaces/${workspaceSlug}/projects/${projectId}/${this.serviceType}/${issueId}/comment-marks/`,
      { marks }
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}

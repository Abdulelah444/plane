/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo } from "react";
import { observer } from "mobx-react";
import { useParams } from "next/navigation";
// plane imports
import type { E_SORT_ORDER } from "@plane/constants";
import type { TCommentsOperations, TIssueComment } from "@plane/types";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
// local imports
import { CommentCard } from "./card/root";
import { CommentCreate } from "./comment-create";
import { CommentThreadCopilotActions } from "./copilot-thread-actions";

/** The plain-text body of a comment, without its markup, for the copilot prompt. */
export const commentThreadLine = (author: string | undefined, html: string | undefined): string =>
  `${author || "Someone"}: ${(html ?? "")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/\s+/g, " ")
    .trim()}`;

type TCommentsWrapper = {
  projectId?: string;
  entityId: string;
  isEditingAllowed?: boolean;
  activityOperations: TCommentsOperations;
  comments: TIssueComment[] | string[];
  sortOrder?: E_SORT_ORDER;
  getCommentById?: (activityId: string) => TIssueComment | undefined;
  showAccessSpecifier?: boolean;
  showCopyLinkOption?: boolean;
  enableReplies?: boolean;
  /** Whether the comment list is a conversation the copilot can summarise and reply to. */
  showCopilotThreadActions?: boolean;
};

export const CommentsWrapper = observer(function CommentsWrapper(props: TCommentsWrapper) {
  const {
    entityId,
    activityOperations,
    comments,
    getCommentById,
    isEditingAllowed = true,
    projectId,
    showAccessSpecifier = false,
    showCopyLinkOption = false,
    enableReplies = false,
    showCopilotThreadActions = false,
  } = props;
  // router
  const { workspaceSlug: routerWorkspaceSlug } = useParams();
  const workspaceSlug = routerWorkspaceSlug?.toString();
  // store hooks
  const {
    issue: { getIssueById },
  } = useIssueDetail();
  const { getProjectIdentifierById } = useProject();
  const renderCommentCreate = useMemo(
    () =>
      isEditingAllowed && (
        <CommentCreate
          workspaceSlug={workspaceSlug}
          entityId={entityId}
          activityOperations={activityOperations}
          projectId={projectId}
        />
      ),
    [isEditingAllowed, workspaceSlug, entityId, activityOperations, projectId]
  );

  // The resolved comments (ids expanded) and the thread the copilot actions read.
  const resolvedComments = useMemo(
    () =>
      (comments ?? [])
        .map((data) => (typeof data === "string" ? getCommentById?.(data) : data))
        .filter((comment): comment is TIssueComment => !!comment),
    [comments, getCommentById]
  );
  const issue = getIssueById(entityId);
  const projectIdentifier = issue ? getProjectIdentifierById(issue.project_id) : undefined;
  const subject =
    issue && projectIdentifier && issue.sequence_id != null
      ? `${projectIdentifier}-${issue.sequence_id}`
      : "this work item";
  const threadLines = useMemo(
    () =>
      resolvedComments.map((comment) =>
        commentThreadLine(comment.actor_detail?.display_name, comment.comment_html ?? comment.comment_stripped)
      ),
    [resolvedComments]
  );

  return (
    <div className="relative flex h-full flex-col gap-y-2 overflow-hidden">
      {renderCommentCreate}
      {showCopilotThreadActions && (
        <div className="px-1">
          <CommentThreadCopilotActions lines={threadLines} subject={subject} threadId={`${entityId}:comments`} />
        </div>
      )}
      <div className="flex-grow overflow-y-auto py-4">
        {resolvedComments.map((comment, index) => (
          <CommentCard
            key={comment.id}
            workspaceSlug={workspaceSlug}
            entityId={entityId}
            comment={comment}
            activityOperations={activityOperations}
            disabled={!isEditingAllowed}
            ends={index === resolvedComments.length - 1 ? "bottom" : index === 0 ? "top" : undefined}
            projectId={projectId}
            showAccessSpecifier={showAccessSpecifier}
            showCopyLinkOption={showCopyLinkOption}
            enableReplies={enableReplies}
          />
        ))}
      </div>
    </div>
  );
});

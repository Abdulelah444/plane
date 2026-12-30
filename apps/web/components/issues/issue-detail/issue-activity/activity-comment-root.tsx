/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { EmptyStateCompact } from "@plane/blocks/empty-state";
import type { TActivityFilters } from "@plane/constants";
import {
  BASE_ACTIVITY_FILTER_TYPES,
  EActivityFilterType,
  E_SORT_ORDER,
  filterActivityOnSelectedFilters,
} from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import type { TCommentsOperations, TIssueActivityComment } from "@plane/types";
// components
import { CommentCard } from "@/components/comments/card/root";
import { CommentThreadCopilotActions } from "@/components/comments/copilot-thread-actions";
import { commentThreadLine } from "@/components/comments/comments";
import { useOptionalPageCommentThreads } from "@/components/pages/editor/comment-threads/provider";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
// local imports
import { IssueActivityItem } from "./activity/activity-list";
import { DescriptionThreadEntry } from "./description-thread-entry";
import { IssueActivityLoader } from "./loader";

type TIssueActivityCommentRoot = {
  workspaceSlug: string;
  projectId: string;
  isIntakeIssue: boolean;
  issueId: string;
  selectedFilters: TActivityFilters[];
  activityOperations: TCommentsOperations;
  showAccessSpecifier?: boolean;
  disabled?: boolean;
  sortOrder: E_SORT_ORDER;
};

export const IssueActivityCommentRoot = observer(function IssueActivityCommentRoot(props: TIssueActivityCommentRoot) {
  const {
    workspaceSlug,
    isIntakeIssue,
    issueId,
    selectedFilters,
    activityOperations,
    showAccessSpecifier,
    projectId,
    disabled,
    sortOrder,
  } = props;
  // translation
  const { t } = useTranslation();
  // store hooks
  const {
    activity: { getActivityAndCommentsByIssueId },
    comment: { getCommentById },
  } = useIssueDetail();
  // derived values
  const activityAndComments = getActivityAndCommentsByIssueId(issueId, sortOrder);
  // Description comment threads feed the same timeline: one entry per thread,
  // its first comment and the quote it was opened on.
  const descriptionThreads = useOptionalPageCommentThreads();

  if (!activityAndComments) return <IssueActivityLoader />;

  const filteredActivityAndComments = filterActivityOnSelectedFilters(activityAndComments, selectedFilters);
  const showDescriptionThreads = selectedFilters.includes(EActivityFilterType.COMMENT);
  const threadEntries: TFeedEntry[] = showDescriptionThreads
    ? (descriptionThreads?.getThreads() ?? [])
        .map((thread) => ({
          threadId: thread.threadId,
          createdAt:
            descriptionThreads?.getCommentsForThread(thread.threadId)[0]?.created_at ?? thread.lastActivityAt ?? "",
        }))
        .filter((entry) => Boolean(entry.createdAt))
        .map(
          (entry): TFeedEntry => ({
            kind: "description-thread",
            threadId: entry.threadId,
            createdAt: entry.createdAt,
          })
        )
    : [];
  const feedEntries: TFeedEntry[] = [
    ...filteredActivityAndComments.map((entry): TFeedEntry => ({ kind: "activity", entry })),
    ...threadEntries,
  ];
  // oxlint-disable-next-line unicorn/no-array-sort -- sorts the freshly-built copy; toSorted needs es2023
  feedEntries.sort((a, b) => {
    const timeA = new Date(entryCreatedAt(a) ?? 0).getTime();
    const timeB = new Date(entryCreatedAt(b) ?? 0).getTime();
    return sortOrder === E_SORT_ORDER.DESC ? timeB - timeA : timeA - timeB;
  });

  // The whole comment feed, in order, for "Summarise thread" / "Draft reply".
  const commentLines = filteredActivityAndComments
    .filter((activityComment) => activityComment.activity_type === "COMMENT")
    .map((activityComment) => getCommentById(activityComment.id))
    .filter((comment) => !!comment)
    .map((comment) => commentThreadLine(comment.actor_detail?.display_name, comment.comment_html));

  if (feedEntries.length <= 0) {
    const isCommentsOnly = selectedFilters.every((filter) => filter === EActivityFilterType.COMMENT);
    return (
      <div className="py-6">
        <EmptyStateCompact
          assetKey={isCommentsOnly ? "comment" : "activity"}
          title={t(isCommentsOnly ? "activity_empty_state.no_comments" : "activity_empty_state.no_activity")}
        />
      </div>
    );
  }

  // the last entry ends the timeline rail
  const getEnds = (index: number) => (index === feedEntries.length - 1 ? "bottom" : index === 0 ? "top" : undefined);

  return (
    <div>
      {commentLines.length > 0 && (
        <div className="px-3 py-2">
          <CommentThreadCopilotActions
            lines={commentLines}
            subject={t("issue.comments.thread.panel.list_title")}
            threadId={`${issueId}:comments`}
          />
        </div>
      )}
      {feedEntries.map((feedEntry, index) => {
        if (feedEntry.kind === "description-thread") {
          return (
            <DescriptionThreadEntry
              key={`description-thread-${feedEntry.threadId}`}
              threadId={feedEntry.threadId}
              workspaceSlug={workspaceSlug}
              projectId={projectId}
              ends={getEnds(index)}
            />
          );
        }
        const activityComment = feedEntry.entry;
        const comment = getCommentById(activityComment.id);
        return activityComment.activity_type === "COMMENT" ? (
          <CommentCard
            key={activityComment.id}
            workspaceSlug={workspaceSlug}
            entityId={issueId}
            comment={comment}
            activityOperations={activityOperations}
            ends={getEnds(index)}
            showAccessSpecifier={!!showAccessSpecifier}
            showCopyLinkOption={!isIntakeIssue}
            disabled={disabled}
            projectId={projectId}
            enableReplies
          />
        ) : BASE_ACTIVITY_FILTER_TYPES.includes(activityComment.activity_type as EActivityFilterType) ? (
          <IssueActivityItem key={activityComment.id} activityId={activityComment.id} ends={getEnds(index)} />
        ) : null;
      })}
    </div>
  );
});

type TFeedEntry =
  | { kind: "activity"; entry: TIssueActivityComment }
  | { kind: "description-thread"; threadId: string; createdAt: string };

function entryCreatedAt(entry: TFeedEntry): string | undefined {
  return entry.kind === "activity" ? entry.entry.created_at : entry.createdAt;
}

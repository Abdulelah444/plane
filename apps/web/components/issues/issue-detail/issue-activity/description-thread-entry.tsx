/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { Avatar } from "@makeplane/propel/components/avatar";
import { ActivityCommentCard, ActivityCommentHeader, ActivityTimelineTimestamp } from "@plane/blocks/activity";
import { useTranslation } from "@plane/i18n";
import { calculateTimeAgo, getFileURL, renderFormattedDate, renderFormattedTime } from "@plane/utils";
// components
import { QuoteChip } from "@/components/comments/quote-chip";
import { LiteTextEditor } from "@/components/editor/lite-text";
import { useOptionalPageCommentThreads } from "@/components/pages/editor/comment-threads/provider";
// hooks
import { useWorkspace } from "@/hooks/store/use-workspace";

type Props = {
  threadId: string;
  workspaceSlug: string;
  projectId: string;
  ends: "top" | "bottom" | undefined;
};

/**
 * One description comment thread in the work item's activity feed.
 *
 * The feed lists a thread once — its first comment, with the quote it was
 * opened on — and the quote links back to the anchor (opens the thread and
 * scrolls to it). Replies live in the thread, never as separate feed entries;
 * ordinary work item comments keep their own cards.
 */
export const DescriptionThreadEntry = observer(function DescriptionThreadEntry(props: Props) {
  const { threadId, workspaceSlug, projectId, ends } = props;
  // hooks
  const { t } = useTranslation();
  const threads = useOptionalPageCommentThreads();
  const { getWorkspaceBySlug } = useWorkspace();
  const workspaceId = getWorkspaceBySlug(workspaceSlug)?.id ?? "";
  // derived values
  const comments = threads?.getCommentsForThread(threadId) ?? [];
  const root = comments[0];
  const summary = threads?.getThreads().find((thread) => thread.threadId === threadId);
  if (!root) return null;
  const displayName = root.actor_detail?.display_name ?? "";
  const replies = Math.max(0, comments.length - 1);
  const quotedText =
    summary?.quotedText || root.anchors?.find((anchor) => anchor.thread_id === threadId)?.quoted_text || "";

  return (
    <ActivityCommentCard
      id={`description-thread-${threadId}`}
      showConnector={ends !== "bottom"}
      avatar={
        <Avatar
          alt={displayName}
          fallback={displayName?.[0]?.toUpperCase()}
          size="2xs"
          src={getFileURL(root.actor_detail?.avatar_url ?? "")}
        />
      }
      header={
        <ActivityCommentHeader
          author={displayName}
          timestamp={
            <ActivityTimelineTimestamp
              tooltip={`${renderFormattedDate(root.created_at)} at ${renderFormattedTime(root.created_at)}`}
            >
              {calculateTimeAgo(root.created_at)}
              {root.edited_at && ` (${t("common.edited")})`}
            </ActivityTimelineTimestamp>
          }
        />
      }
    >
      <div className="flex flex-col gap-1" data-testid="description-thread-activity" data-thread-id={threadId}>
        {quotedText && (
          <QuoteChip
            text={quotedText}
            onClick={
              threads
                ? () => {
                    threads.revealThread(threadId);
                  }
                : undefined
            }
          />
        )}
        {root.is_deleted ? (
          <span className="text-body-xs-regular text-tertiary italic" data-testid="description-thread-deleted">
            {t("page_comments.labels.comment_deleted")}
          </span>
        ) : (
          <LiteTextEditor
            editable={false}
            id={`description-thread-${threadId}`}
            initialValue={root.comment_html ?? ""}
            workspaceId={workspaceId}
            workspaceSlug={workspaceSlug}
            projectId={projectId}
            containerClassName="p-0!"
            parentClassName="border-none"
            displayConfig={{ fontSize: "small-font" }}
          />
        )}
        {replies > 0 && (
          <span className="text-body-xs-regular text-tertiary" data-testid="description-thread-reply-count">
            {replies === 1
              ? t("page_comments.gutter.reply_one")
              : t("page_comments.gutter.reply_other", { count: replies })}
          </span>
        )}
      </div>
    </ActivityCommentCard>
  );
});

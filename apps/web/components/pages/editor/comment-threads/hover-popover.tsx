/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The hover popover for a comment-thread highlight: a small card anchored to
 * the highlighted text that shows the thread's author, time, first comment and
 * reply count, with Reply and Resolve. Reply turns it into a compact thread
 * with a reply box, so a reader can answer without leaving their place.
 */

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { observer } from "mobx-react";
// plane imports
import { CheckDoneOutline, CloseOutline } from "@makeplane/propel/icons";
import { Avatar } from "@makeplane/propel/components/avatar";
import { useTranslation } from "@plane/i18n";
import { calculateTimeAgo, getFileURL } from "@plane/utils";
// components
import { CommentCreate } from "@/components/comments/comment-create";
// hooks
import { useMember } from "@/hooks/store/use-member";
// local imports
import { usePageCommentThreads } from "./provider";

/** How long the pointer may leave the popover before it closes. */
const CLOSE_DELAY_MS = 200;

/** The first comment's body, stripped to plain text and clamped to two lines. */
function firstCommentText(html: string | undefined): string {
  if (!html) return "";
  const plain = html
    .replace(/<[^>]*>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return plain.length > 160 ? `${plain.slice(0, 160).trimEnd()}…` : plain;
}

/**
 * The hover popover. Rendered in a portal on the app's layer scale, positioned
 * from the anchor rect the editor reported, clamped to the viewport so it never
 * covers the highlighted line itself.
 */
export const PageCommentHoverPopover = observer(function PageCommentHoverPopover(props: {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
}) {
  const { workspaceSlug, projectId, pageId } = props;
  const { t } = useTranslation();
  const threads = usePageCommentThreads();
  const { getUserDetails } = useMember();
  const { hoverDetail, getCommentsForThread, resolveThread, submitComment, isThreadResolved, cancelHoverDetailClear } =
    threads;
  const [replying, setReplying] = useState(false);
  const [pickedThreadId, setPickedThreadId] = useState<string | null>(null);
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null);
  const closeTimerRef = useRef<number | null>(null);

  // Reset the compact-thread state whenever the hovered thread changes.
  useEffect(() => {
    setReplying(false);
    setPickedThreadId(null);
  }, [hoverDetail?.threadId]);

  // Position the popover from the anchor rect, clamped to the viewport. The
  // popover sits below the highlight; when there is no room below it flips above.
  useEffect(() => {
    if (!hoverDetail) {
      setPosition(null);
      return;
    }
    const rect = hoverDetail.rect;
    const width = 320;
    const height = 200;
    const margin = 8;
    let left = rect.left;
    let top = rect.bottom + margin;
    if (left + width > window.innerWidth - margin) left = window.innerWidth - width - margin;
    if (left < margin) left = margin;
    if (top + height > window.innerHeight - margin) top = rect.top - height - margin;
    if (top < margin) top = margin;
    setPosition({ top, left });
  }, [hoverDetail]);

  // Close after a short delay when the pointer leaves both the highlight and the
  // popover; moving into the popover cancels the close.
  const scheduleClose = () => {
    if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
    closeTimerRef.current = window.setTimeout(() => {
      threads.selectionActions.onCommentThreadHoverDetail?.(null);
    }, CLOSE_DELAY_MS);
  };
  const cancelClose = () => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    // Also cancel the provider's pending clear so reaching the popover from the
    // highlight keeps it open.
    cancelHoverDetailClear();
  };

  if (!hoverDetail || !position) return null;

  // Several threads overlap at the pointer: list them and let the reader pick.
  const overlapping = hoverDetail.threadIds.length > 1 ? hoverDetail.threadIds : null;
  const activeThreadId = pickedThreadId ?? hoverDetail.threadId;
  const comments = getCommentsForThread(activeThreadId);
  const root = comments[0];
  const member = root ? getUserDetails(root.actor) : undefined;
  const name = member?.display_name ?? root?.actor_detail?.display_name ?? "";
  const replyCount = Math.max(0, comments.length - 1);
  const resolved = isThreadResolved(activeThreadId);

  const popover = (
    <div
      className="shadow-lg fixed z-[60] w-[320px] rounded-md border border-strong bg-surface-1 p-3"
      style={{ top: position.top, left: position.left }}
      data-testid="comment-hover-popover"
      onMouseEnter={cancelClose}
      onMouseLeave={scheduleClose}
    >
      {overlapping && (
        <div className="mb-2 flex flex-col gap-1" data-testid="comment-hover-overlap-list">
          {overlapping.map((threadId) => {
            const threadComments = getCommentsForThread(threadId);
            const threadRoot = threadComments[0];
            const threadMember = threadRoot ? getUserDetails(threadRoot.actor) : undefined;
            const threadName = threadMember?.display_name ?? threadRoot?.actor_detail?.display_name ?? "";
            return (
              <button
                key={threadId}
                type="button"
                className="flex items-center gap-2 rounded-sm px-1 py-0.5 text-left text-body-xs-regular text-secondary hover:bg-surface-2 hover:text-primary"
                onClick={() => setPickedThreadId(threadId)}
                data-testid="comment-hover-overlap-item"
                data-thread-id={threadId}
              >
                <Avatar
                  alt={threadName}
                  fallback={threadName?.[0]?.toUpperCase()}
                  size="2xs"
                  src={threadMember?.avatar_url ? getFileURL(threadMember.avatar_url) : undefined}
                />
                <span className="min-w-0 flex-1 truncate">{threadName}</span>
              </button>
            );
          })}
        </div>
      )}
      <div className="flex items-center gap-2" data-testid="comment-hover-header">
        <Avatar
          alt={name}
          fallback={name?.[0]?.toUpperCase()}
          size="2xs"
          src={member?.avatar_url ? getFileURL(member.avatar_url) : undefined}
        />
        <span className="min-w-0 flex-1 truncate text-body-xs-medium text-primary">{name}</span>
        {root && (
          <span className="text-body-xs-regular text-tertiary" data-testid="comment-hover-time">
            {calculateTimeAgo(root.created_at)}
          </span>
        )}
      </div>
      <p className="mt-1 line-clamp-2 text-body-xs-regular text-secondary" data-testid="comment-hover-first-comment">
        {root?.is_deleted ? t("page_comments.labels.comment_deleted") : firstCommentText(root?.comment_html)}
      </p>
      {replyCount > 0 && (
        <span className="mt-1 block text-body-xs-regular text-tertiary" data-testid="comment-hover-reply-count">
          {replyCount === 1
            ? t("page_comments.gutter.reply_one")
            : t("page_comments.gutter.reply_other", { count: replyCount })}
        </span>
      )}
      {replying ? (
        <div className="mt-2 border-t border-subtle pt-2" data-testid="comment-hover-reply-box">
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={pageId}
            projectId={projectId}
            // oxlint-disable-next-line jsx-a11y/no-autofocus -- a reply opens focused in the popover
            autoFocus
            submitLabel={t("issue.comments.thread.actions.comment")}
            onSubmit={async (data) => {
              const comment = await submitComment(data, { threadId: activeThreadId });
              return comment?.id;
            }}
          />
        </div>
      ) : (
        <div className="mt-2 flex items-center gap-2" data-testid="comment-hover-actions">
          <button
            type="button"
            className="rounded-sm bg-accent-primary px-2 py-1 text-body-xs-medium text-white hover:opacity-90"
            onClick={() => setReplying(true)}
            data-testid="comment-hover-reply"
          >
            {t("common.actions.reply")}
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
            onClick={() => void resolveThread(activeThreadId)}
            data-testid="comment-hover-resolve"
          >
            <CheckDoneOutline className="size-3.5" />
            {t("issue.comments.thread.actions.resolve")}
          </button>
          <button
            type="button"
            className="ml-auto grid size-6 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
            aria-label={t("common.close")}
            onClick={() => threads.selectionActions.onCommentThreadHoverDetail?.(null)}
            data-testid="comment-hover-close"
          >
            <CloseOutline className="size-3.5" />
          </button>
        </div>
      )}
      {resolved && (
        <span className="mt-1 block text-body-xs-medium text-tertiary" data-testid="comment-hover-resolved">
          {t("issue.comments.thread.status.resolved")}
        </span>
      )}
    </div>
  );

  return createPortal(popover, document.body);
});

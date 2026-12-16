/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { CloseOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import type { TCommentsOperations } from "@plane/types";
import { CommentCard } from "@/components/comments/card/root";
import { CommentCreate } from "@/components/comments/comment-create";
import { QuoteChip } from "@/components/comments/quote-chip";
// hooks
import useSize from "@/hooks/use-window-size";
// local imports
import { useCommentThreads } from "./provider";

type Props = {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  activityOperations: TCommentsOperations;
  disabled?: boolean;
};

const MOBILE_BREAKPOINT = 768;

/**
 * The thread view opened from a comment highlight. Renders as a right-side panel
 * on desktop and a bottom sheet on a phone (< 768px). Lists the thread's comments
 * and lets the reader reply to the thread.
 */
export const CommentThreadPanel = observer(function CommentThreadPanel(props: Props) {
  const { workspaceSlug, projectId, issueId, activityOperations, disabled = false } = props;
  // hooks
  const { t } = useTranslation();
  const {
    activeThreadId,
    closeThread,
    getCommentsForThread,
    revealThread,
    submitAnchoredComment,
    getThreadQuotedText,
  } = useCommentThreadsPanel();
  const windowSize = useSize();
  const isMobile = windowSize[0] < MOBILE_BREAKPOINT;

  if (!activeThreadId) return null;

  const comments = getCommentsForThread(activeThreadId);
  const quotedText = getThreadQuotedText(activeThreadId);
  const anchor = comments[0]?.anchor;
  const quotedForComposer = anchor
    ? { text: anchor.quoted_text, prefix: anchor.prefix, suffix: anchor.suffix }
    : undefined;

  const title = (
    <div className="flex items-center justify-between gap-2 border-b border-subtle px-4 py-3">
      <div className="flex items-center gap-2 text-body-sm-medium text-primary">
        <span>{t("issue.comments.thread.panel.title")}</span>
        <span className="text-tertiary">({comments.length})</span>
      </div>
      <button
        type="button"
        aria-label={t("issue.comments.thread.panel.close")}
        className="grid size-7 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
        onClick={closeThread}
        data-testid="comment-thread-panel-close"
      >
        <CloseOutline className="size-4" />
      </button>
    </div>
  );

  const body = (
    <div className="flex min-h-0 flex-1 flex-col">
      {quotedText && (
        <div className="px-4 pt-3" data-testid="comment-thread-panel-quote">
          <QuoteChip text={quotedText} onClick={() => revealThread(activeThreadId)} />
        </div>
      )}
      <div className="flex-1 overflow-y-auto px-2 py-2">
        {comments.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary">{t("issue.comments.thread.panel.empty")}</p>
        ) : (
          comments.map((comment, index) => (
            <CommentCard
              key={comment.id}
              workspaceSlug={workspaceSlug}
              entityId={issueId}
              comment={comment}
              activityOperations={activityOperations}
              ends={index === comments.length - 1 ? "bottom" : index === 0 ? "top" : undefined}
              showAccessSpecifier={false}
              showCopyLinkOption={false}
              enableReplies={false}
              disabled={disabled}
              projectId={projectId}
            />
          ))
        )}
      </div>
      {!disabled && anchor && (
        <div className="border-t border-subtle px-2 py-2" data-testid="comment-thread-panel-composer">
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={issueId}
            activityOperations={activityOperations}
            projectId={projectId}
            quote={quotedForComposer ? { threadId: activeThreadId, text: quotedForComposer.text } : undefined}
            onSubmitQuote={async (data, quotePayload) =>
              (
                await submitAnchoredComment(data, {
                  thread_id: activeThreadId,
                  quoted_text: quotePayload.text,
                  prefix: quotedForComposer?.prefix ?? "",
                  suffix: quotedForComposer?.suffix ?? "",
                })
              )?.id as string | undefined
            }
          />
        </div>
      )}
    </div>
  );

  if (isMobile) {
    return (
      <div className="fixed inset-0 z-50 flex flex-col justify-end" role="dialog" aria-modal="true">
        <button
          type="button"
          aria-label={t("issue.comments.thread.panel.close")}
          className="absolute inset-0 bg-black/40"
          onClick={closeThread}
        />
        <div
          className="shadow-lg relative z-10 flex max-h-[80vh] flex-col rounded-t-xl border border-subtle bg-surface-1"
          data-testid="comment-thread-panel"
          data-variant="sheet"
        >
          <div className="bg-subtle mx-auto mt-2 h-1 w-10 rounded-full" aria-hidden />
          {title}
          {body}
        </div>
      </div>
    );
  }

  return (
    <>
      <button
        type="button"
        aria-label={t("issue.comments.thread.panel.close")}
        className="fixed inset-0 z-30 bg-black/20"
        onClick={closeThread}
        data-testid="comment-thread-panel-backdrop"
      />
      <aside
        className="shadow-lg fixed inset-y-0 right-0 z-40 flex w-[380px] max-w-full flex-col border-l border-subtle bg-surface-1"
        role="dialog"
        aria-modal="true"
        data-testid="comment-thread-panel"
        data-variant="side"
      >
        {title}
        {body}
      </aside>
    </>
  );
});

/** Small adapter so the panel reads the shared context and normalizes helpers. */
function useCommentThreadsPanel() {
  const context = useCommentThreads();
  // `getThreadQuotedText` falls back to the anchor of the first comment.
  const getThreadQuotedText = (threadId: string) => context.getCommentsForThread(threadId)[0]?.anchor?.quoted_text;
  return { ...context, getThreadQuotedText };
}

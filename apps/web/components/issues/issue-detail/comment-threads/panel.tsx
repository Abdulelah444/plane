/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { ArrowLeftOutline, CheckDoneOutline, CloseOutline, RefreshOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import type { TEditorSelectionActions } from "@plane/editor";
import type { TCommentsOperations, TIssueComment } from "@plane/types";
import { useAskCopilotSelectionAction } from "@/components/copilot/ask-copilot-selection";
import { CommentCard } from "@/components/comments/card/root";
import { CommentCreate } from "@/components/comments/comment-create";
import type { TCommentQuote } from "@/components/comments/comment-create";
import { CommentThreadCopilotActions } from "@/components/comments/copilot-thread-actions";
import { commentThreadLine } from "@/components/comments/comments";
import { QuoteChip } from "@/components/comments/quote-chip";
// hooks
import { useUser } from "@/hooks/store/user";
import useSize from "@/hooks/use-window-size";
// local imports
import { useCommentThreads } from "./provider";
import type { TCommentThreadFilter, TCommentThreadSummary } from "./provider";

type Props = {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  activityOperations: TCommentsOperations;
  disabled?: boolean;
};

const MOBILE_BREAKPOINT = 768;

const FILTERS: Array<{ key: TCommentThreadFilter }> = [
  { key: "all" },
  { key: "open" },
  { key: "mine" },
  { key: "resolved" },
];

/**
 * The thread view opened from a comment highlight. On desktop it renders as a
 * right-side panel, on a phone (<768px) as a bottom sheet. It shows either one
 * thread's detail (reply / resolve / reopen) or the list of all threads, with
 * filters all / open / mine / resolved.
 */
export const CommentThreadPanel = observer(function CommentThreadPanel(props: Props) {
  const { workspaceSlug, projectId, issueId, activityOperations, disabled = false } = props;
  // hooks
  const { t } = useTranslation();
  const { data: currentUser } = useUser();
  // A selection inside the reply composer carries the work item's own thread actions: Comment (quote
  // it onto the description) and "Ask copilot" from the selection bar.
  const askCopilotSelectionAction = useAskCopilotSelectionAction();
  const {
    activeThreadId,
    isPanelOpen,
    closeThread,
    openThread,
    openThreads,
    getCommentsForThread,
    getThreads,
    isThreadResolved,
    isThreadOrphaned,
    resolveThread,
    reopenThread,
    revealThread,
    submitAnchoredComment,
    getThreadAnchor,
    getThreadQuotedText,
    selectionActions,
  } = useCommentThreadsPanel();
  const windowSize = useSize();
  const isMobile = windowSize[0] < MOBILE_BREAKPOINT;
  const [filter, setFilter] = useState<TCommentThreadFilter>("all");

  if (!isPanelOpen) return null;

  const resolved = activeThreadId ? isThreadResolved(activeThreadId) : false;
  const orphaned = activeThreadId ? isThreadOrphaned(activeThreadId) : false;

  const title = (
    <div className="flex items-center justify-between gap-2 border-b border-subtle px-4 py-3">
      <div className="flex items-center gap-2 text-body-sm-medium text-primary">
        {activeThreadId && (
          <button
            type="button"
            aria-label={t("issue.comments.thread.panel.back")}
            className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
            onClick={() => openThreads()}
            data-testid="thread-panel-back"
          >
            <ArrowLeftOutline className="size-4" />
          </button>
        )}
        <span>
          {activeThreadId ? t("issue.comments.thread.panel.title") : t("issue.comments.thread.panel.list_title")}
        </span>
        {activeThreadId && <span className="text-tertiary">({getCommentsForThread(activeThreadId).length})</span>}
      </div>
      <button
        type="button"
        aria-label={t("issue.comments.thread.panel.close")}
        className="grid size-7 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
        onClick={closeThread}
        data-testid="thread-panel-close"
      >
        <CloseOutline className="size-4" />
      </button>
    </div>
  );

  const composerSelectionActions = useMemo(
    () => ({
      ...selectionActions,
      ...askCopilotSelectionAction,
    }),
    [selectionActions, askCopilotSelectionAction]
  );

  const body = activeThreadId ? (
    <ThreadDetail
      workspaceSlug={workspaceSlug}
      projectId={projectId}
      issueId={issueId}
      activityOperations={activityOperations}
      disabled={disabled}
      threadId={activeThreadId}
      comments={getCommentsForThread(activeThreadId)}
      quotedText={getThreadQuotedText(activeThreadId)}
      resolved={resolved}
      orphaned={orphaned}
      onResolve={() => resolveThread(activeThreadId)}
      onReopen={() => reopenThread(activeThreadId)}
      onReveal={() => revealThread(activeThreadId)}
      selectionActions={composerSelectionActions}
      onSubmitQuote={async (data, quotes) =>
        (
          await submitAnchoredComment(data, [
            {
              thread_id: activeThreadId,
              quoted_text: quotes[0]?.text ?? "",
              prefix: getThreadAnchor(activeThreadId)?.prefix ?? "",
              suffix: getThreadAnchor(activeThreadId)?.suffix ?? "",
              target: getThreadAnchor(activeThreadId)?.target ?? undefined,
            },
          ])
        )?.id as string | undefined
      }
    />
  ) : (
    <ThreadList
      threads={getThreads()}
      filter={filter}
      setFilter={setFilter}
      currentUserId={currentUser?.id}
      onOpen={openThread}
    />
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
          data-testid="thread-panel"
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
        data-testid="thread-panel-backdrop"
      />
      <aside
        className="shadow-lg fixed inset-y-0 right-0 z-40 flex w-[380px] max-w-full flex-col border-l border-subtle bg-surface-1"
        role="dialog"
        aria-modal="true"
        data-testid="thread-panel"
        data-variant="side"
      >
        {title}
        {body}
      </aside>
    </>
  );
});

function ThreadDetail(props: {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  activityOperations: TCommentsOperations;
  disabled: boolean;
  threadId: string;
  comments: TIssueComment[];
  quotedText: string | undefined;
  resolved: boolean;
  orphaned: boolean;
  onResolve: () => void;
  onReopen: () => void;
  onReveal: () => void;
  /** What the reply composer's selection bar offers besides "Ask copilot". */
  selectionActions?: TEditorSelectionActions;
  onSubmitQuote: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    quotes: TCommentQuote[]
  ) => Promise<string | undefined>;
}) {
  const { t } = useTranslation();
  const {
    workspaceSlug,
    projectId,
    issueId,
    activityOperations,
    disabled,
    threadId,
    comments,
    quotedText,
    resolved,
    orphaned,
    onResolve,
    onReopen,
    onReveal,
    onSubmitQuote,
    selectionActions,
  } = props;
  const anchor = comments[0]?.anchors?.find((entry) => entry.thread_id === threadId);
  const quotedForComposer = anchor
    ? { text: anchor.quoted_text, prefix: anchor.prefix, suffix: anchor.suffix }
    : undefined;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {quotedText && (
        <div className="px-4 pt-3" data-testid="thread-panel-quote">
          <QuoteChip text={quotedText} target={anchor?.target ?? undefined} onClick={onReveal} />
        </div>
      )}
      {orphaned && (
        <div
          className="mx-4 mt-3 rounded-sm border border-subtle bg-surface-2 px-3 py-2 text-body-xs-regular text-tertiary"
          data-testid="thread-orphaned"
        >
          {t("issue.comments.thread.panel.orphaned")}
        </div>
      )}
      {/* Summarise / draft a reply from the copilot, over this thread's comments. */}
      <div className="px-4 pt-3">
        <CommentThreadCopilotActions
          lines={comments.map((comment) => commentThreadLine(comment.actor_detail?.display_name, comment.comment_html))}
          subject={`${t("issue.comments.thread.panel.title")} (${comments.length})`}
          threadId={`${issueId}:thread:${threadId}`}
        />
      </div>
      {!disabled && anchor && (
        <div className="flex items-center gap-2 px-4 pt-3">
          {resolved ? (
            <button
              type="button"
              onClick={onReopen}
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
              data-testid="thread-reopen"
            >
              <RefreshOutline className="size-3.5" />
              {t("issue.comments.thread.actions.reopen")}
            </button>
          ) : (
            <button
              type="button"
              onClick={onResolve}
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
              data-testid="thread-resolve"
            >
              <CheckDoneOutline className="size-3.5" />
              {t("issue.comments.thread.actions.resolve")}
            </button>
          )}
        </div>
      )}
      <div className="flex-1 overflow-y-auto px-2 py-2">
        {comments.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary">{t("issue.comments.thread.panel.empty")}</p>
        ) : (
          comments.map((comment, index) => (
            <div key={comment.id} className={orphaned ? "opacity-60" : undefined} data-testid="thread-comment">
              <CommentCard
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
            </div>
          ))
        )}
      </div>
      {!disabled && anchor && (
        <div className="border-t border-subtle px-2 py-2" data-testid="thread-panel-composer">
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={issueId}
            activityOperations={activityOperations}
            projectId={projectId}
            quotes={quotedForComposer ? [{ threadId, text: quotedForComposer.text }] : []}
            selectionActions={selectionActions}
            onSubmitQuote={onSubmitQuote}
          />
        </div>
      )}
    </div>
  );
}

function ThreadList(props: {
  threads: TCommentThreadSummary[];
  filter: TCommentThreadFilter;
  setFilter: (filter: TCommentThreadFilter) => void;
  currentUserId: string | undefined;
  onOpen: (threadId: string) => void;
}) {
  const { t } = useTranslation();
  const { threads, filter, setFilter, currentUserId, onOpen } = props;

  const visible = threads.filter((thread) => {
    switch (filter) {
      case "open":
        return !thread.resolved;
      case "mine":
        return thread.authorId === currentUserId;
      case "resolved":
        return thread.resolved;
      default:
        return true;
    }
  });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex gap-1 overflow-x-auto border-b border-subtle px-3 py-2" role="tablist">
        {FILTERS.map(({ key }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={filter === key}
            className={`rounded-sm px-2.5 py-1 text-body-xs-medium whitespace-nowrap ${
              filter === key ? "bg-surface-2 text-primary" : "text-tertiary hover:text-primary"
            }`}
            onClick={() => setFilter(key)}
            data-testid={`thread-filter-${key}`}
          >
            {t(`issue.comments.thread.filters.${key}`)}
          </button>
        ))}
      </div>
      <div className="flex-1 overflow-y-auto px-2 py-2">
        {visible.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary" data-testid="thread-list-empty">
            {t("issue.comments.thread.panel.list_empty")}
          </p>
        ) : (
          visible.map((thread) => (
            <button
              key={thread.threadId}
              type="button"
              className={`w-full rounded-md border border-transparent p-2 text-left hover:bg-surface-2 ${
                thread.orphaned ? "opacity-60" : ""
              }`}
              onClick={() => onOpen(thread.threadId)}
              data-testid="thread-list-item"
              data-thread-id={thread.threadId}
              data-orphaned={thread.orphaned || undefined}
              data-resolved={thread.resolved || undefined}
            >
              {thread.orphaned ? (
                <span className="text-body-xs-regular text-tertiary" data-testid="thread-list-orphaned-note">
                  {t("issue.comments.thread.panel.orphaned")}
                </span>
              ) : (
                <span className="block truncate text-body-sm-regular text-secondary">{thread.quotedText}</span>
              )}
              <span className="mt-1 flex items-center gap-2 text-body-xs-regular text-tertiary">
                {thread.resolved && (
                  <span className="text-body-xs-medium text-tertiary" data-testid="thread-list-resolved">
                    {t("issue.comments.thread.status.resolved")}
                  </span>
                )}
                <span>
                  {thread.commentCount} {thread.commentCount === 1 ? t("common.comment") : t("common.comments")}
                </span>
              </span>
            </button>
          ))
        )}
      </div>
    </div>
  );
}

/** Small adapter so the panel reads the shared context and normalizes helpers. */
function useCommentThreadsPanel() {
  const context = useCommentThreads();
  // The anchor that names a thread, across whichever comment carries it.
  const getThreadAnchor = (threadId: string) =>
    context
      .getCommentsForThread(threadId)
      .flatMap((comment) => comment.anchors)
      .find((anchor) => anchor.thread_id === threadId);
  // `getThreadQuotedText` falls back to the anchor of the first comment.
  const getThreadQuotedText = (threadId: string) => getThreadAnchor(threadId)?.quoted_text;
  return { ...context, getThreadAnchor, getThreadQuotedText };
}

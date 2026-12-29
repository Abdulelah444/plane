/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { observer } from "mobx-react";
// plane imports
import { ArrowLeftOutline, CheckDoneOutline, CloseOutline, RefreshOutline } from "@makeplane/propel/icons";
import { Avatar } from "@makeplane/propel/components/avatar";
import { useTranslation } from "@plane/i18n";
import type { TEditorSelectionActions } from "@plane/editor";
import type { TIssueComment, TPageComment, TPageCommentAnchor } from "@plane/types";
import { calculateTimeAgo, getFileURL } from "@plane/utils";
// components
import { useAskCopilotSelectionAction } from "@/components/copilot/ask-copilot-selection";
import { CommentCreate } from "@/components/comments/comment-create";
import type { TCommentQuote } from "@/components/comments/comment-create";
import { QuoteChip } from "@/components/comments/quote-chip";
import { LiteTextEditor } from "@/components/editor/lite-text";
// hooks
import { useMember } from "@/hooks/store/use-member";
import { useUser } from "@/hooks/store/user";
import { useWorkspace } from "@/hooks/store/use-workspace";
import useSize from "@/hooks/use-window-size";
// local imports
import { usePageCommentThreads } from "./provider";
import type { TPageThreadSummary } from "./provider";

type Props = {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  disabled?: boolean;
  /** One comment of a thread rendered as a margin card (inline in the gutter). */
  card?: {
    threadId: string;
    expanded: boolean;
    active?: boolean;
    resolved?: boolean;
    onResolve?: () => void;
    resolveLabel?: string;
    onCollapse?: () => void;
  };
};

const MOBILE_BREAKPOINT = 768;

/**
 * Page comments: a docked, non-modal side pane (a bottom sheet on a phone)
 * that sits beside the scrolling document, so the page is always readable and
 * scrollable while a thread is open. One stream lists every thread — a quoted
 * range, a caret spot, or a legacy general thread — with its label and comment
 * count; opening one shows the same thread detail and reply composer.
 */
export const PageCommentPanel = observer(function PageCommentPanel(props: Props) {
  const { workspaceSlug, projectId, pageId, disabled = false, card } = props;
  // hooks
  const { t } = useTranslation();
  const {
    activeThreadId,
    isPanelOpen,
    hoverThread,
    closeThread,
    openThread,
    openThreads,
    pendingQuotes,
    pendingSpot,
    removePendingQuote,
    getCommentsForThread,
    getThreads,
    isThreadResolved,
    resolveThread,
    reopenThread,
    revealThread,
    submitComment,
    updateComment,
    destroyComment,
    selectionActions,
  } = usePageCommentThreads();
  // A selection inside these composers carries the page body's own actions: Comment (quote it into
  // the composer, anchored on the page) and "Ask copilot" from the selection bar.
  const askCopilotSelectionAction = useAskCopilotSelectionAction();
  const composerSelectionActions = useMemo(
    () => ({
      ...selectionActions,
      ...askCopilotSelectionAction,
    }),
    [selectionActions, askCopilotSelectionAction]
  );
  const { data: currentUser } = useUser();
  const { getWorkspaceBySlug } = useWorkspace();
  const workspaceId = getWorkspaceBySlug(workspaceSlug)?.id ?? "";
  // Follows live resizes, like the work item panel: full-height aside above
  // 768px, bottom sheet below.
  const windowSize = useSize();
  const isMobile = windowSize[0] < MOBILE_BREAKPOINT;
  const [filter, setFilter] = useState<"all" | "open" | "resolved">("all");
  const panelRef = useRef<HTMLElement | null>(null);

  // Focus the pane when it opens or the active thread changes, without
  // touching the document selection: Escape (below) closes the pane and
  // returns focus to the thread's gutter bubble or the document.
  useEffect(() => {
    if (!isPanelOpen || card) return;
    panelRef.current?.focus({ preventScroll: true });
  }, [isPanelOpen, activeThreadId, card]);

  useEffect(() => {
    if (!isPanelOpen || card) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if ((event.target as HTMLElement | null)?.closest("[data-comment-composer-input]")) return;
      event.preventDefault();
      const closingThread = activeThreadId;
      closeThread();
      if (closingThread) {
        window.requestAnimationFrame(() => {
          const bubble = document.querySelector<HTMLElement>(
            `[data-testid="comment-gutter-bubble"][data-thread-id="${closingThread.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"]`
          );
          bubble?.focus({ preventScroll: true });
        });
      } else {
        document.querySelector<HTMLElement>(".ProseMirror")?.focus({ preventScroll: true });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isPanelOpen, activeThreadId, closeThread, card]);

  if (card) {
    return (
      <PageCommentCard
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        pageId={pageId}
        disabled={disabled}
        threadId={card.threadId}
        expanded={card.expanded}
        active={card.active}
        resolved={card.resolved}
        comments={getCommentsForThread(card.threadId)}
        selectionActions={composerSelectionActions}
        currentUserId={currentUser?.id}
        workspaceId={workspaceId}
        onResolve={card.onResolve}
        resolveLabel={card.resolveLabel}
        onCollapse={card.onCollapse}
        onSubmitComment={async (data) => {
          const comment = await submitComment(data, { threadId: card.threadId });
          return comment?.id;
        }}
        onUpdate={async (commentId, commentHtml) => {
          if (updateComment) await updateComment(commentId, commentHtml);
        }}
        onRemove={(commentId) => {
          if (destroyComment) void destroyComment(commentId);
        }}
      />
    );
  }

  if (!isPanelOpen) return null;

  const threads = getThreads().filter((thread) =>
    filter === "open" ? !thread.resolved : filter === "resolved" ? thread.resolved : true
  );

  const openThreadAndReveal = (threadId: string) => {
    openThread(threadId);
    revealThread(threadId);
  };
  const onHoverThread = (threadId: string | null) => {
    hoverThread?.(threadId);
  };

  const title = (
    <div className="flex items-center justify-between gap-2 border-b border-subtle px-4 py-3">
      <div className="flex items-center gap-2 text-body-sm-medium text-primary">
        {activeThreadId && (
          <button
            type="button"
            aria-label={t("issue.comments.thread.panel.back")}
            className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
            onClick={() => openThreads()}
            data-testid="page-thread-panel-back"
          >
            <ArrowLeftOutline className="size-4" />
          </button>
        )}
        <span>
          {activeThreadId ? t("issue.comments.thread.panel.title") : t("issue.comments.thread.panel.list_title")}
        </span>
      </div>
      <button
        type="button"
        aria-label={t("issue.comments.thread.panel.close")}
        className="grid size-7 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
        onClick={closeThread}
        data-testid="page-thread-panel-close"
      >
        <CloseOutline className="size-4" />
      </button>
    </div>
  );

  const threadId = activeThreadId ?? "";
  const resolved = threadId ? isThreadResolved(threadId) : false;

  const body = threadId ? (
    <PageThreadDetail
      currentUserId={currentUser?.id}
      workspaceId={workspaceId}
      onRemove={(commentId) => {
        if (destroyComment) void destroyComment(commentId);
      }}
      onUpdate={async (commentId, commentHtml) => {
        if (updateComment) await updateComment(commentId, commentHtml);
      }}
      workspaceSlug={workspaceSlug}
      projectId={projectId}
      pageId={pageId}
      disabled={disabled}
      threadId={threadId}
      comments={getCommentsForThread(threadId)}
      resolved={resolved}
      onResolve={() => resolveThread(threadId)}
      onReopen={() => reopenThread(threadId)}
      onReveal={() => revealThread(threadId)}
      selectionActions={composerSelectionActions}
      onSubmitComment={async (data) => {
        // One reply path: the thread id is reused for every kind of thread
        // (range, spot or legacy general).
        const comment = await submitComment(data, { threadId });
        return comment?.id;
      }}
    />
  ) : (
    <div className="flex min-h-0 flex-1 flex-col">
      {!disabled && pendingQuotes.length > 0 && (
        <div className="border-b border-subtle px-2 py-2" data-testid="page-thread-panel-composer">
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={pageId}
            projectId={projectId}
            quotes={pendingQuotes.map((quote) => ({ threadId: quote.threadId, text: quote.text }))}
            selectionActions={composerSelectionActions}
            onClearQuote={(id) => removePendingQuote(id)}
            onSubmitQuote={async (data, quotes) => {
              // Each quote is its own anchored range thread; rebuild its
              // prefix/suffix from the pending quote the composer only hands back text.
              const comments = await Promise.all(
                quotes.map((quote) => {
                  const pending = pendingQuotes.find((item) => item.threadId === quote.threadId);
                  return submitComment(data, {
                    target: {
                      kind: "range",
                      threadId: quote.threadId,
                      quotedText: quote.text,
                      prefix: pending?.prefix ?? "",
                      suffix: pending?.suffix ?? "",
                    },
                  });
                })
              );
              return comments.find((comment) => comment?.id)?.id;
            }}
          />
        </div>
      )}
      {!disabled && pendingQuotes.length === 0 && pendingSpot && (
        <div className="border-b border-subtle px-2 py-2" data-testid="page-spot-composer">
          <div className="px-1 pb-1 text-body-xs-medium text-secondary">{t("page_comments.labels.comment")}</div>
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={pageId}
            projectId={projectId}
            selectionActions={composerSelectionActions}
            onSubmit={async (data) => {
              const comment = await submitComment(data, { target: pendingSpot });
              return comment?.id;
            }}
          />
        </div>
      )}
      <div className="flex gap-1 overflow-x-auto border-b border-subtle px-3 py-2" role="tablist">
        {(["all", "open", "resolved"] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={filter === key}
            className={`rounded-sm px-2.5 py-1 text-body-xs-medium whitespace-nowrap ${
              filter === key ? "bg-surface-2 text-primary" : "text-tertiary hover:text-primary"
            }`}
            onClick={() => setFilter(key)}
            data-testid={`page-thread-filter-${key}`}
          >
            {t(`issue.comments.thread.filters.${key}`)}
          </button>
        ))}
      </div>
      <div className="flex-1 overflow-y-auto px-2 py-2" data-testid="page-thread-list">
        {threads.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary" data-testid="page-thread-list-empty">
            {t("issue.comments.thread.panel.list_empty")}
          </p>
        ) : (
          threads.map((thread) => (
            <button
              key={thread.threadId}
              type="button"
              className={`w-full rounded-md border p-2 text-left hover:bg-surface-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 ${
                thread.threadId === activeThreadId ? "border-strong bg-surface-2" : "border-transparent"
              }`}
              aria-current={thread.threadId === activeThreadId ? "true" : undefined}
              onClick={() => openThreadAndReveal(thread.threadId)}
              onMouseEnter={() => onHoverThread?.(thread.threadId)}
              onMouseLeave={() => onHoverThread?.(null)}
              data-testid="page-thread-list-item"
              data-thread-id={thread.threadId}
              data-kind={thread.kind}
            >
              <span className="block truncate text-body-sm-regular text-secondary">{threadLabel(thread, t)}</span>
              <span className="mt-1 flex items-center gap-2 text-body-xs-regular text-tertiary">
                <span data-testid="page-thread-list-item-count">
                  {thread.commentCount} {thread.commentCount === 1 ? t("common.comment") : t("common.comments")}
                </span>
                {thread.resolved && <span>{t("issue.comments.thread.status.resolved")}</span>}
              </span>
            </button>
          ))
        )}
      </div>
    </div>
  );

  if (isMobile) {
    return createPortal(
      <div className="fixed inset-0 z-50 flex flex-col justify-end" role="dialog" aria-modal="true">
        <button
          type="button"
          aria-label={t("issue.comments.thread.panel.close")}
          className="absolute inset-0 bg-black/40"
          onClick={closeThread}
        />
        <div
          className="shadow-lg relative z-10 flex max-h-[80vh] flex-col rounded-t-xl border border-subtle bg-surface-1"
          data-testid="page-thread-panel"
          data-variant="sheet"
        >
          <div className="bg-subtle mx-auto mt-2 h-1 w-10 rounded-full" aria-hidden />
          {title}
          {body}
        </div>
      </div>,
      document.body
    );
  }

  // Docked beside the scrolling document: no backdrop, no aria-modal — the
  // page stays readable and scrollable while a thread is open.
  return (
    <aside
      ref={panelRef}
      role="complementary"
      tabIndex={-1}
      className="shadow-lg relative z-20 flex h-full w-[380px] shrink-0 flex-col border-l border-subtle bg-surface-1 outline-none"
      aria-label={t("issue.comments.thread.panel.list_title")}
      data-testid="page-thread-panel"
      data-variant="docked"
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        closeThread();
      }}
    >
      {title}
      {body}
    </aside>
  );
});

/**
 * A thread as a margin card: collapsed shows avatar, name, time, the first
 * line of the first comment and the reply count; expanded shows the whole
 * thread with edit, delete, resolve and the reply composer.
 */
function PageCommentCard(props: {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  disabled: boolean;
  threadId: string;
  expanded: boolean;
  active?: boolean;
  resolved?: boolean;
  comments: TPageComment[];
  selectionActions?: TEditorSelectionActions;
  currentUserId: string | undefined;
  workspaceId: string;
  onResolve?: () => void;
  resolveLabel?: string;
  onCollapse?: () => void;
  onSubmitComment: (data: Partial<Omit<TIssueComment, "anchors">>) => Promise<string | undefined>;
  onUpdate: (commentId: string, commentHtml: string) => Promise<void>;
  onRemove: (commentId: string) => void;
}) {
  const {
    workspaceSlug,
    projectId,
    pageId,
    disabled,
    threadId,
    expanded,
    active,
    resolved,
    comments,
    selectionActions,
    currentUserId,
    workspaceId,
    onResolve,
    resolveLabel,
    onCollapse,
    onSubmitComment,
    onUpdate,
    onRemove,
  } = props;
  const { t } = useTranslation();
  const { getUserDetails } = useMember();
  const [editingCommentId, setEditingCommentId] = useState<string | null>(null);
  const root = comments[0];
  const member = root ? getUserDetails(root.actor) : undefined;
  const name = member?.display_name ?? root?.actor_detail?.display_name ?? "";
  const firstLine = (root?.comment_stripped ?? root?.comment_html ?? "").replace(/<[^>]*>/g, " ").trim();
  const replyCount = Math.max(0, comments.length - 1);
  const isResolved =
    resolved ??
    comments.some((comment) =>
      Boolean(comment.resolved_at ?? comment.anchors?.find((a) => a.thread_id === threadId)?.resolved_at)
    );
  const anchor: TPageCommentAnchor | undefined = comments
    .flatMap((comment) => comment.anchors ?? [])
    .find((entry) => entry.thread_id === threadId);
  const quotes: TCommentQuote[] = anchor?.quoted_text ? [{ threadId, text: anchor.quoted_text }] : [];

  const header = (
    <span className="flex items-center gap-2" data-testid="comment-card-header">
      <Avatar
        alt={name}
        fallback={name?.[0]?.toUpperCase()}
        size="2xs"
        src={member?.avatar_url ? getFileURL(member.avatar_url) : undefined}
      />
      <span className="min-w-0 flex-1 truncate text-body-xs-medium text-primary">{name}</span>
      <span className="shrink-0 text-body-xs-regular text-tertiary" data-testid="comment-card-time">
        {calculateTimeAgo(root?.created_at ?? "")}
      </span>
    </span>
  );

  if (!expanded) {
    return (
      <span
        className="flex flex-col gap-1 p-2.5"
        data-testid="comment-gutter-card-collapsed"
        data-active={active ? "true" : undefined}
        data-resolved={isResolved ? "true" : undefined}
      >
        {header}
        <span className="line-clamp-1 text-body-xs-regular text-secondary" data-testid="comment-card-first-line">
          {firstLine}
        </span>
        {replyCount > 0 && (
          <span className="text-body-xs-regular text-tertiary" data-testid="comment-card-reply-count">
            {replyCount === 1
              ? t("page_comments.gutter.reply_one")
              : t("page_comments.gutter.reply_other", { count: replyCount })}
          </span>
        )}
      </span>
    );
  }

  return (
    <div
      className="flex flex-col gap-1 p-2.5"
      data-testid="comment-gutter-card-expanded"
      data-active={active ? "true" : undefined}
      data-resolved={isResolved ? "true" : undefined}
    >
      <div className="flex items-start justify-between gap-2">
        {header}
        {onCollapse && (
          <button
            type="button"
            className="inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0.5 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
            onClick={(event) => {
              event.stopPropagation();
              onCollapse();
            }}
            data-testid="comment-gutter-collapse"
            aria-label={t("issue.comments.thread.panel.close")}
          >
            <CloseOutline className="size-3.5" />
          </button>
        )}
        {onResolve && (
          <button
            type="button"
            className="inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0.5 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
            onClick={(event) => {
              event.stopPropagation();
              onResolve();
            }}
            data-testid="comment-gutter-resolve"
          >
            <CheckDoneOutline className="size-3.5" />
            {resolveLabel ?? t("issue.comments.thread.actions.resolve")}
          </button>
        )}
      </div>
      <div className="comment-gutter-card-thread flex flex-col gap-2" data-testid="comment-gutter-card-thread">
        {comments.map((comment) => {
          const commentAuthor = getUserDetails(comment.actor);
          const commentName = commentAuthor?.display_name ?? comment.actor_detail?.display_name ?? "";
          return (
            <div key={comment.id} className="flex gap-2" data-testid="page-thread-comment">
              <Avatar
                alt={commentName}
                fallback={commentName?.[0]?.toUpperCase()}
                size="2xs"
                src={commentAuthor?.avatar_url ? getFileURL(commentAuthor.avatar_url) : undefined}
              />
              <div className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  <span className="text-body-xs-medium text-primary">{commentName}</span>
                  <span className="text-body-xs-regular text-tertiary">
                    {calculateTimeAgo(comment.created_at ?? "")}
                  </span>
                </span>
                {editingCommentId === comment.id ? (
                  <div className="pt-1" data-testid="page-thread-comment-edit">
                    <CommentCreate
                      workspaceSlug={workspaceSlug}
                      entityId={pageId}
                      projectId={projectId}
                      initialHtml={comment.comment_html ?? ""}
                      submitLabel={t("save")}
                      onSubmit={async (data) => {
                        await onUpdate(comment.id, data.comment_html ?? "<p></p>");
                        setEditingCommentId(null);
                        return comment.id;
                      }}
                    />
                    <button
                      type="button"
                      className="mt-1 text-body-xs-regular text-tertiary hover:text-primary"
                      onClick={(event) => {
                        event.stopPropagation();
                        setEditingCommentId(null);
                      }}
                      data-testid="page-thread-comment-edit-cancel"
                    >
                      {t("cancel")}
                    </button>
                  </div>
                ) : (
                  <>
                    <LiteTextEditor
                      editable={false}
                      id={comment.id}
                      initialValue={comment.comment_html ?? ""}
                      workspaceId={workspaceId}
                      workspaceSlug={workspaceSlug}
                      projectId={projectId}
                      containerClassName="p-0!"
                      parentClassName="border-none"
                      displayConfig={{ fontSize: "small-font" }}
                    />
                    {comment.actor === currentUserId && !disabled && (
                      <span className="mt-1 flex items-center gap-2">
                        <button
                          type="button"
                          className="text-body-xs-regular text-tertiary hover:text-primary"
                          onClick={(event) => {
                            event.stopPropagation();
                            setEditingCommentId(comment.id);
                          }}
                          data-testid="page-thread-comment-edit-button"
                        >
                          {t("common.actions.edit")}
                        </button>
                        <button
                          type="button"
                          className="text-body-xs-regular text-tertiary hover:text-primary"
                          onClick={(event) => {
                            event.stopPropagation();
                            onRemove(comment.id);
                          }}
                          data-testid="page-thread-comment-remove"
                        >
                          {t("common.remove")}
                        </button>
                      </span>
                    )}
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {!disabled && (
        // The composer's own controls handle clicks; keeping them inside the
        // card's click target must not activate the card again.
        // oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- stopPropagation wrapper, not an interaction
        <div
          className="comment-gutter-card-composer flex flex-col gap-2 border-t border-subtle pt-2"
          data-testid="comment-gutter-card-composer"
          onClick={(event) => event.stopPropagation()}
          onKeyDown={(event) => event.stopPropagation()}
        >
          {/* oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- stopPropagation wrapper */}
          <div
            className="min-w-0 overflow-hidden"
            onKeyDown={(event) => event.stopPropagation()}
            onClick={(event) => event.stopPropagation()}
          >
            <CommentCreate
              workspaceSlug={workspaceSlug}
              entityId={pageId}
              projectId={projectId}
              quotes={quotes.length > 0 ? quotes : undefined}
              selectionActions={selectionActions}
              onSubmitQuote={quotes.length > 0 ? async (data) => onSubmitComment(data) : undefined}
              onSubmit={quotes.length > 0 ? undefined : onSubmitComment}
            />
          </div>
        </div>
      )}
    </div>
  );
}

/** The one list label: quoted text for a range, "Comment" for a spot, "On this page" for legacy general. */
function threadLabel(thread: TPageThreadSummary, t: (key: string) => string): string {
  if (thread.kind === "range") return thread.quotedText || t("page_comments.labels.comment");
  if (thread.kind === "spot") return t("page_comments.labels.comment");
  return t("page_comments.labels.general");
}

function PageThreadDetail(props: {
  currentUserId: string | undefined;
  workspaceId: string;
  onRemove: (commentId: string) => void;
  onUpdate: (commentId: string, commentHtml: string) => Promise<void>;
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  disabled: boolean;
  threadId: string;
  comments: TPageComment[];
  resolved: boolean;
  onResolve: () => void;
  onReopen: () => void;
  onReveal: () => void;
  /** The one reply path: the provider anchors it on this thread (range, spot or general). */
  onSubmitComment: (data: Partial<Omit<TIssueComment, "anchors">>) => Promise<string | undefined>;
  /** What the reply composer's selection bar offers besides "Ask copilot". */
  selectionActions?: TEditorSelectionActions;
}) {
  const {
    currentUserId,
    workspaceId,
    onRemove,
    onUpdate,
    workspaceSlug,
    projectId,
    disabled,
    threadId,
    comments,
    resolved,
    onResolve,
    onReopen,
    onReveal,
    onSubmitComment,
    selectionActions,
  } = props;
  const { t } = useTranslation();
  const { getUserDetails } = useMember();
  const anchor: TPageCommentAnchor | undefined = comments
    .flatMap((comment) => comment.anchors ?? [])
    .find((entry) => entry.thread_id === threadId);
  const anchorKind = anchor ? (anchor.kind === "spot" || !anchor.quoted_text ? "spot" : "range") : "general";
  const quotes: TCommentQuote[] = anchor?.quoted_text ? [{ threadId, text: anchor.quoted_text }] : [];
  const [editingCommentId, setEditingCommentId] = useState<string | null>(null);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {anchor?.quoted_text ? (
        <div className="px-4 pt-3" data-testid="page-thread-panel-quote">
          <QuoteChip text={anchor.quoted_text} onClick={onReveal} />
        </div>
      ) : (
        <div className="px-4 pt-3 text-body-xs-medium text-tertiary" data-testid="page-thread-panel-kind">
          {anchorKind === "spot" ? t("page_comments.labels.comment") : t("page_comments.labels.general")}
        </div>
      )}
      {!disabled && (
        <div className="flex items-center gap-2 px-4 pt-3">
          {resolved ? (
            <button
              type="button"
              onClick={onReopen}
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1"
              data-testid="page-thread-reopen"
            >
              <RefreshOutline className="size-3.5" />
              {t("issue.comments.thread.actions.reopen")}
            </button>
          ) : (
            <button
              type="button"
              onClick={onResolve}
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1"
              data-testid="page-thread-resolve"
            >
              <CheckDoneOutline className="size-3.5" />
              {t("issue.comments.thread.actions.resolve")}
            </button>
          )}
        </div>
      )}
      <div className="flex-1 overflow-y-auto px-3 py-2">
        {comments.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary">{t("issue.comments.thread.panel.empty")}</p>
        ) : null}
        {comments.map((comment) => {
          const member = getUserDetails(comment.actor);
          const name = member?.display_name ?? comment.actor_detail?.display_name ?? "";
          return (
            <div key={comment.id} className="flex gap-2 py-2" data-testid="page-thread-comment">
              <Avatar
                alt={name}
                fallback={name?.[0]?.toUpperCase()}
                size="2xs"
                src={member?.avatar_url ? getFileURL(member.avatar_url) : undefined}
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span className="text-body-xs-medium text-primary">{name}</span>
                  <span className="text-body-xs-regular text-tertiary">{calculateTimeAgo(comment.created_at)}</span>
                  {comment.edited_at && (
                    <span className="text-body-xs-regular text-tertiary" data-testid="page-thread-comment-edited">
                      {t("common.edited")}
                    </span>
                  )}
                </div>
                {editingCommentId === comment.id ? (
                  <div className="pt-1" data-testid="page-thread-comment-edit">
                    <CommentCreate
                      workspaceSlug={workspaceSlug}
                      entityId={props.pageId}
                      projectId={projectId}
                      initialHtml={comment.comment_html ?? ""}
                      submitLabel={t("save")}
                      onSubmit={async (data) => {
                        await onUpdate(comment.id, data.comment_html ?? "<p></p>");
                        setEditingCommentId(null);
                        return comment.id;
                      }}
                    />
                    <button
                      type="button"
                      className="mt-1 text-body-xs-regular text-tertiary hover:text-primary"
                      onClick={() => setEditingCommentId(null)}
                      data-testid="page-thread-comment-edit-cancel"
                    >
                      {t("cancel")}
                    </button>
                  </div>
                ) : (
                  <>
                    {/* The lite editor renders mention-component chips in a read-only body. */}
                    <LiteTextEditor
                      editable={false}
                      id={comment.id}
                      initialValue={comment.comment_html ?? ""}
                      workspaceId={workspaceId}
                      workspaceSlug={workspaceSlug}
                      projectId={projectId}
                      containerClassName="p-0!"
                      parentClassName="border-none"
                      displayConfig={{ fontSize: "small-font" }}
                    />
                    {comment.actor === currentUserId && !disabled && (
                      <div className="mt-1 flex items-center gap-2">
                        <button
                          type="button"
                          className="text-body-xs-regular text-tertiary hover:text-primary"
                          onClick={() => setEditingCommentId(comment.id)}
                          data-testid="page-thread-comment-edit-button"
                        >
                          {t("common.actions.edit")}
                        </button>
                        <button
                          type="button"
                          className="text-body-xs-regular text-tertiary hover:text-primary"
                          onClick={() => onRemove(comment.id)}
                          data-testid="page-thread-comment-remove"
                        >
                          {t("common.remove")}
                        </button>
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {!disabled && (
        <div className="border-t border-subtle px-2 py-2" data-testid="page-thread-panel-composer">
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={props.pageId}
            projectId={projectId}
            quotes={quotes.length > 0 ? quotes : undefined}
            selectionActions={selectionActions}
            onSubmitQuote={quotes.length > 0 ? async (data) => onSubmitComment(data) : undefined}
            onSubmit={quotes.length > 0 ? undefined : onSubmitComment}
          />
        </div>
      )}
    </div>
  );
}

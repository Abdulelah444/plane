/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { observer } from "mobx-react";
// plane imports
import {
  ArrowLeftOutline,
  CheckDoneOutline,
  CloseOutline,
  DeleteOutline,
  DotOutline,
  LinkOutline,
  MoreHorizontalOutline,
  RefreshOutline,
  SearchOutline,
  SortAscendingOutline,
  SortDescendingOutline,
} from "@makeplane/propel/icons";
import { Avatar } from "@makeplane/propel/components/avatar";
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import { EUserProjectRoles } from "@plane/types";
import { EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import type { TEditorSelectionActions } from "@plane/editor";
import type { TIssueComment, TPageComment, TPageCommentAnchor, TThreadCopilotCard } from "@plane/types";
import { calculateTimeAgo, getFileURL, renderFormattedDate, renderFormattedTime } from "@plane/utils";
// components
import { useAskCopilotSelectionAction } from "@/components/copilot/ask-copilot-selection";
import { CommentCreate } from "@/components/comments/comment-create";
import type { TCommentQuote } from "@/components/comments/comment-create";
import { QuoteChip } from "@/components/comments/quote-chip";
import { LiteTextEditor } from "@/components/editor/lite-text";
// hooks
import { useMember } from "@/hooks/store/use-member";
import { useUser } from "@/hooks/store/user";
import { useUserPermissions } from "@/hooks/store/user";
import { useWorkspace } from "@/hooks/store/use-workspace";
import useSize from "@/hooks/use-window-size";
// local imports
import { PageCommentReactions } from "./comment-reactions";
import { useOptionalPageCommentThreads, usePageCommentThreads } from "./provider";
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

/** Exact date and time of a server timestamp, shown on hover over the relative time. */
function CommentTime(props: { iso: string; edited?: boolean; testId?: string }) {
  const { t } = useTranslation();
  const { iso, edited = false, testId } = props;
  const exact = `${renderFormattedDate(iso)} at ${renderFormattedTime(iso)}`;
  return (
    <span className="inline-flex items-baseline gap-1">
      <span
        className="text-body-xs-regular text-tertiary"
        title={exact}
        data-testid={testId ?? "page-thread-comment-time"}
        data-exact-time={exact}
      >
        {calculateTimeAgo(iso)}
      </span>
      {edited && (
        <span className="text-body-xs-regular text-tertiary" data-testid="page-thread-comment-edited">
          {t("common.edited")}
        </span>
      )}
    </span>
  );
}

/** The "..." menu for one thread: copy link, mark unread, delete thread. */
function ThreadMenu(props: { threadId: string; canDelete: boolean }) {
  const { threadId, canDelete } = props;
  const { t } = useTranslation();
  const { copyThreadLink, markThreadUnread, deleteThread } = usePageCommentThreads();
  return (
    <Menu>
      <MenuTrigger
        render={
          <IconButton
            icon={<Icon icon={MoreHorizontalOutline} />}
            aria-label={t("common.options")}
            variant="ghost"
            size="xs"
            data-testid="page-thread-menu"
            // The margin card is a clickable button shell: keep the trigger from opening the thread.
            onClick={(event) => {
              event.preventDefault();
              event.stopPropagation();
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") event.stopPropagation();
            }}
          />
        }
      />
      {/* React events bubble through the portal to the card button, so the whole popup stops them. */}
      <MenuContent
        side="bottom"
        align="end"
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
        }}
      >
        <MenuItem
          label={t("issue.comments.thread.actions.copy_link")}
          icon={<Icon icon={LinkOutline} />}
          onClick={() => copyThreadLink(threadId)}
        />
        <MenuItem
          label={t("issue.comments.thread.actions.mark_unread")}
          icon={<Icon icon={DotOutline} />}
          onClick={() => markThreadUnread(threadId)}
        />
        {canDelete && (
          <MenuItem
            variant="danger"
            label={t("issue.comments.thread.actions.delete_thread")}
            icon={<Icon icon={DeleteOutline} />}
            onClick={() => void deleteThread(threadId)}
          />
        )}
      </MenuContent>
    </Menu>
  );
}

/** Whether the current user may delete a thread (its starter, or a project admin). */
function useCanDeleteThread(threadId: string, workspaceSlug: string, projectId: string): boolean {
  const { allowPermissions } = useUserPermissions();
  const { getCommentsForThread } = usePageCommentThreads();
  const { data: currentUser } = useUser();
  const starter = getCommentsForThread(threadId)[0];
  const isAdmin = allowPermissions([EUserProjectRoles.ADMIN], EUserPermissionsLevel.PROJECT, workspaceSlug, projectId);
  return isAdmin || (Boolean(starter) && starter.actor === currentUser?.id);
}

/** Long threads show the first comment, the last two, and "show N more". */
function visibleThreadComments<T>(comments: T[], showAll: boolean): { visible: T[]; hiddenCount: number } {
  const hiddenCount = Math.max(0, comments.length - 3);
  if (showAll || hiddenCount === 0) return { visible: comments, hiddenCount };
  return { visible: [comments[0], ...comments.slice(-2)], hiddenCount };
}

/**
 * Page comments: a docked, non-modal side pane (a bottom sheet on a phone)
 * that sits beside the scrolling document, so the page is always readable and
 * scrollable while a thread is open. One stream lists every thread — a quoted
 * range or a caret spot — with its label and comment count; opening one shows
 * the same thread detail and reply composer.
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
    getAnchorPositions,
    isThreadResolved,
    isThreadOrphaned,
    isThreadUnread,
    resolveThread,
    reopenThread,
    revealThread,
    submitComment,
    updateComment,
    destroyComment,
    selectionActions,
    isSheet,
    focusReplyThreadId,
    isReplyFocusPending,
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
  const { getUserDetails: getMemberDetails } = useMember();
  const { getWorkspaceBySlug } = useWorkspace();
  const workspaceId = getWorkspaceBySlug(workspaceSlug)?.id ?? "";
  // Follows live resizes, like the work item panel: full-height aside above
  // 768px, bottom sheet below.
  const windowSize = useSize();
  // The peek view asks for the sheet at any width (its description has no margin).
  const isMobile = isSheet || windowSize[0] < MOBILE_BREAKPOINT;
  const [filter, setFilter] = useState<ThreadFilter>("open");
  const [sort, setSort] = useState<ThreadSort>("position");
  const [query, setQuery] = useState("");
  // Columns by document position come from the live editor; refreshing when
  // the pane (re)opens picks up marks placed since.
  const [anchorPositions, setAnchorPositions] = useState<Record<string, number>>({});
  useEffect(() => {
    if (!isPanelOpen || card) return;
    setAnchorPositions(getAnchorPositions?.() ?? {});
    // Re-read when the document changes the list's threads can change with.
  }, [isPanelOpen, card, activeThreadId, getAnchorPositions]);
  const panelRef = useRef<HTMLElement | null>(null);

  // Focus the pane when it opens or the active thread changes, without
  // touching the document selection: Escape (below) closes the pane and
  // returns focus to the thread's gutter bubble or the document.
  useEffect(() => {
    if (!isPanelOpen || card) return;
    // A dedup "Comment" opens this thread with its reply composer focused; do
    // not steal focus back to the pane when that reply focus is pending (read a
    // ref, since this effect runs before the batched state update commits).
    if (isReplyFocusPending(activeThreadId)) return;
    panelRef.current?.focus({ preventScroll: true });
    // `isReplyFocusPending` reads a ref; it is not a dependency (a fresh identity
    // each render would re-run this effect and steal focus on every keystroke).
    // eslint-disable-next-line react-hooks/exhaustive-deps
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

  const threads = buildThreadRows({
    threads: getThreads(),
    filter,
    sort,
    query,
    anchorPositions,
    currentUserId: currentUser?.id,
    currentUserName: currentUser?.display_name ?? "",
    getComments: getCommentsForThread,
    getAuthorName: (actor) => getMemberDetails(actor)?.display_name ?? "",
    deletedLabel: t("page_comments.labels.comment_deleted"),
  });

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
  const orphaned = threadId ? (isThreadOrphaned?.(threadId) ?? false) : false;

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
      orphaned={orphaned}
      onResolve={() => resolveThread(threadId)}
      onReopen={() => reopenThread(threadId)}
      onReveal={() => revealThread(threadId)}
      selectionActions={composerSelectionActions}
      autoFocusReply={focusReplyThreadId === threadId}
      onSubmitComment={async (data) => {
        // One reply path: the thread id is reused for every kind of thread
        // (range or spot).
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
      <div className="flex flex-col gap-2 border-b border-subtle px-3 py-2">
        <div className="flex items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-1.5 rounded-sm border border-subtle px-2 py-1 focus-within:border-strong">
            <SearchOutline className="size-3.5 shrink-0 text-tertiary" aria-hidden />
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("page_comments.panel.search")}
              aria-label={t("page_comments.panel.search")}
              className="min-w-0 flex-1 bg-transparent text-body-xs-regular text-primary outline-none placeholder:text-tertiary"
              data-testid="page-thread-search"
            />
          </label>
          <button
            type="button"
            className="inline-flex shrink-0 items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
            onClick={() => setSort(sort === "position" ? "newest" : "position")}
            aria-pressed={sort === "newest"}
            title={t(`page_comments.sort.${sort}`)}
            data-testid="page-thread-sort"
            data-sort={sort}
          >
            {sort === "newest" ? (
              <SortDescendingOutline className="size-3.5" aria-hidden />
            ) : (
              <SortAscendingOutline className="size-3.5" aria-hidden />
            )}
            <span className="hidden sm:inline">{t(`page_comments.sort.${sort}`)}</span>
          </button>
        </div>
        <div className="flex gap-1 overflow-x-auto" role="tablist">
          {FILTERS.map((key) => (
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
              {key === "mentions" ? t("page_comments.filters.mentions") : t(`issue.comments.thread.filters.${key}`)}
            </button>
          ))}
        </div>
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
              } ${thread.orphaned ? "opacity-60" : ""}`}
              aria-current={thread.threadId === activeThreadId ? "true" : undefined}
              onClick={() => openThreadAndReveal(thread.threadId)}
              onMouseEnter={() => onHoverThread?.(thread.threadId)}
              onMouseLeave={() => onHoverThread?.(null)}
              data-testid="page-thread-list-item"
              data-thread-id={thread.threadId}
              data-kind={thread.kind}
              data-resolved={thread.resolved ? "true" : undefined}
              data-orphaned={thread.orphaned ? "true" : undefined}
            >
              <span className="flex items-start gap-1.5">
                {isThreadUnread(thread.threadId) && (
                  <span
                    className="mt-1.5 size-1.5 shrink-0 rounded-full bg-accent-primary"
                    data-testid="page-thread-unread-dot"
                    aria-label={t("page_comments.thread.unread")}
                  />
                )}
                <span
                  className="block min-w-0 flex-1 truncate text-body-sm-regular text-secondary"
                  data-testid="page-thread-list-item-header"
                >
                  {threadLabel(thread, t)}
                </span>
                {thread.resolved && (
                  <span
                    className="inline-flex shrink-0 items-center gap-0.5 text-body-xs-medium text-tertiary"
                    data-testid="page-thread-list-item-resolved"
                  >
                    <CheckDoneOutline className="size-3" aria-hidden />
                    {t("issue.comments.thread.status.resolved")}
                  </span>
                )}
              </span>
              <span className="mt-1 flex items-center gap-1.5 text-body-xs-regular text-tertiary">
                <span className="truncate text-primary" data-testid="page-thread-list-item-author">
                  {thread.authorName}
                </span>
                {thread.createdAt && <CommentTime iso={thread.createdAt} testId="page-thread-list-item-time" />}
                {thread.replyCount > 0 && (
                  <span className="shrink-0" data-testid="page-thread-list-item-count">
                    {thread.replyCount === 1
                      ? t("page_comments.gutter.reply_one")
                      : t("page_comments.gutter.reply_other", { count: thread.replyCount })}
                  </span>
                )}
              </span>
              <span
                className={`mt-1 block truncate text-body-xs-regular text-tertiary ${thread.orphaned ? "opacity-60" : ""}`}
                data-testid="page-thread-list-item-opening"
              >
                {thread.openingLine}
              </span>
              {thread.orphaned && (
                <span
                  className="mt-1 block truncate text-body-xs-regular text-tertiary"
                  data-testid="page-thread-list-item-orphaned-note"
                >
                  {t("issue.comments.thread.panel.orphaned")}
                </span>
              )}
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
    >
      {title}
      {body}
    </aside>
  );
});

/**
 * One thread's comments with edit/delete on your own comments, "edited" when
 * the body changed, and the collapse rule for long threads: the first
 * comment, the last two, and "show N more".
 */
function PageThreadComments(props: {
  threadId: string;
  comments: TPageComment[];
  currentUserId: string | undefined;
  workspaceId: string;
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  disabled: boolean;
  variant: "card" | "pane";
  onUpdate: (commentId: string, commentHtml: string) => Promise<void>;
  onRemove: (commentId: string) => void;
}) {
  const {
    threadId,
    comments,
    currentUserId,
    workspaceId,
    workspaceSlug,
    projectId,
    pageId,
    disabled,
    variant,
    onUpdate,
    onRemove,
  } = props;
  const { t } = useTranslation();
  const { getUserDetails } = useMember();
  const [editingCommentId, setEditingCommentId] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const { visible, hiddenCount } = visibleThreadComments(comments, showAll);
  const rowClassName = variant === "pane" ? "flex gap-2 py-2" : "flex gap-2";
  const hiddenGap = hiddenCount > 0 && !showAll;
  const threads = useOptionalPageCommentThreads();
  const runs = threads?.getCopilotRunsForThread?.(threadId) ?? [];

  const renderComment = (comment: TPageComment) => {
    const commentAuthor = getUserDetails(comment.actor);
    const commentName = commentAuthor?.display_name ?? comment.actor_detail?.display_name ?? "";
    const isBot = Boolean(comment.actor_detail?.is_bot);
    // A bot reply with no body yet is the Copilot still working on its answer:
    // the server-stamped comment row is the thinking state.
    if (isBot && !comment.is_deleted && !htmlToPlainText(comment.comment_html ?? "").trim()) {
      return (
        <div
          key={comment.id}
          className={rowClassName}
          data-testid="page-thread-comment"
          data-thinking="true"
          data-comment-id={comment.id}
        >
          <Avatar alt={commentName} fallback={commentName?.[0]?.toUpperCase()} size="2xs" />
          <div className="min-w-0 flex-1">
            <span className="flex items-baseline gap-2">
              <span className="text-body-xs-medium text-primary">{commentName}</span>
              <CommentTime iso={comment.created_at} />
            </span>
            <span
              className="flex items-center gap-1.5 text-body-xs-regular text-tertiary"
              data-testid="page-thread-copilot-thinking"
              role="status"
            >
              <span className="inline-block size-1.5 animate-pulse rounded-full bg-accent-primary" aria-hidden />
              {t("copilot.thinking")}
            </span>
          </div>
        </div>
      );
    }
    const run = isBot ? runs.find((candidate) => candidate.reply_comment_id === comment.id) : undefined;
    if (comment.is_deleted) {
      return (
        <div key={comment.id} className={rowClassName} data-testid="page-thread-comment" data-deleted="true">
          <span className="text-body-xs-regular text-tertiary italic" data-testid="page-thread-comment-deleted">
            {t("page_comments.labels.comment_deleted")}
          </span>
        </div>
      );
    }
    return (
      <div key={comment.id} className={rowClassName} data-testid="page-thread-comment">
        <Avatar
          alt={commentName}
          fallback={commentName?.[0]?.toUpperCase()}
          size="2xs"
          src={commentAuthor?.avatar_url ? getFileURL(commentAuthor.avatar_url) : undefined}
        />
        <div className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="text-body-xs-medium text-primary">{commentName}</span>
            <CommentTime iso={comment.created_at} edited={Boolean(comment.edited_at)} />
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
              {run && run.cards.length > 0 && <ThreadCopilotCards cards={run.cards} />}
              {threads?.supportsCommentReactions && threads.reactToComment && (
                <PageCommentReactions
                  comment={comment}
                  currentUserId={currentUserId}
                  disabled={disabled}
                  onReact={(commentId, reaction) => threads.reactToComment(commentId, reaction, currentUserId ?? "")}
                />
              )}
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
  };

  return (
    <div className="comment-gutter-card-thread flex flex-col gap-2" data-testid="comment-gutter-card-thread">
      {visible.map((comment, index) => {
        // In a collapsed long thread the hidden middle sits between the first
        // comment and the last two: offer "show N more" right there.
        const isFirstBeforeHiddenGap = hiddenGap && index === 0;
        return (
          <div key={comment.id} className="contents">
            {renderComment(comment)}
            {isFirstBeforeHiddenGap && (
              <button
                type="button"
                className="self-start text-body-xs-medium text-accent-primary hover:underline"
                onClick={(event) => {
                  event.stopPropagation();
                  setShowAll(true);
                }}
                data-testid="page-thread-show-more"
              >
                {t("page_comments.thread.show_more", { count: hiddenCount })}
              </button>
            )}
          </div>
        );
      })}
      {showAll && hiddenCount > 0 && (
        <button
          type="button"
          className="self-start text-body-xs-medium text-tertiary hover:text-primary"
          onClick={(event) => {
            event.stopPropagation();
            setShowAll(false);
          }}
          data-testid="page-thread-show-less"
        >
          {t("page_comments.thread.show_less")}
        </button>
      )}
    </div>
  );
}

/** The status label of an in-thread Copilot approval card. */
const CARD_STATUS_KEY: Record<TThreadCopilotCard["status"], string> = {
  waiting: "copilot.actions.waiting",
  pending: "copilot.actions.waiting",
  approved: "copilot.actions.approved",
  rejected: "copilot.actions.rejected_short",
  skipped: "copilot.inbox.status_skipped",
  failed: "copilot.inbox.status_failed",
  expired: "copilot.inbox.status_expired",
};

/**
 * The approval cards a Copilot reply carries, rendered inside the thread.
 * A change the Copilot proposed is never applied by the reply itself: a
 * person approves or rejects it here, and the server runs (or declines) the
 * write through the same locked decision path the chat cards use.
 */
function ThreadCopilotCards(props: { cards: TThreadCopilotCard[] }) {
  const { cards } = props;
  const { t } = useTranslation();
  const threads = useOptionalPageCommentThreads();
  const [busyId, setBusyId] = useState<string | null>(null);
  const decide = async (cardId: string, outcome: "approved" | "rejected") => {
    if (!threads || busyId) return;
    setBusyId(cardId);
    try {
      await threads.decideThreadCard(cardId, outcome);
    } finally {
      setBusyId(null);
    }
  };
  return (
    <div className="mt-1.5 flex flex-col gap-1.5" data-testid="thread-copilot-cards">
      {cards.map((card) => {
        const waiting = card.status === "waiting";
        const busy = busyId === card.id;
        return (
          <div
            key={card.id}
            className="rounded-sm border border-subtle bg-layer-1 px-2 py-1.5"
            data-testid="thread-copilot-card"
            data-status={card.status}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="min-w-0 flex-1 text-body-xs-medium text-primary">{card.description}</span>
              <span className="shrink-0 text-body-xs-regular text-tertiary" data-testid="thread-copilot-card-status">
                {t(CARD_STATUS_KEY[card.status] ?? "copilot.actions.waiting")}
              </span>
            </div>
            {card.status === "failed" && card.error && (
              <p className="mt-1 text-body-xs-regular text-danger-primary">{card.error}</p>
            )}
            {waiting && threads && (
              <div className="mt-1.5 flex items-center gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={(event) => {
                    event.stopPropagation();
                    void decide(card.id, "approved");
                  }}
                  className="rounded-sm bg-accent-primary px-2 py-0.5 text-body-xs-medium text-white hover:opacity-90 disabled:opacity-50"
                  data-testid="thread-copilot-approve"
                >
                  {t("copilot.actions.approve")}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={(event) => {
                    event.stopPropagation();
                    void decide(card.id, "rejected");
                  }}
                  className="rounded-sm px-2 py-0.5 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary disabled:opacity-50"
                  data-testid="thread-copilot-reject"
                >
                  {t("copilot.actions.reject")}
                </button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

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
  const canDeleteThread = useCanDeleteThread(threadId, workspaceSlug, projectId);
  const unread = useOptionalPageCommentThreads()?.isThreadUnread?.(threadId) ?? false;
  const root = comments[0];
  const member = root ? getUserDetails(root.actor) : undefined;
  const name = member?.display_name ?? root?.actor_detail?.display_name ?? "";
  const firstLine = root?.is_deleted
    ? t("page_comments.labels.comment_deleted")
    : (root?.comment_stripped ?? root?.comment_html ?? "").replace(/<[^>]*>/g, " ").trim();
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
      {unread && (
        <span
          className="size-1.5 shrink-0 rounded-full bg-accent-primary"
          data-testid="page-thread-unread-dot"
          aria-label={t("page_comments.thread.unread")}
        />
      )}
      <Avatar
        alt={name}
        fallback={name?.[0]?.toUpperCase()}
        size="2xs"
        src={member?.avatar_url ? getFileURL(member.avatar_url) : undefined}
      />
      <span className="min-w-0 flex-1 truncate text-body-xs-medium text-primary">{name}</span>
      {root && <CommentTime iso={root.created_at} edited={Boolean(root.edited_at)} testId="comment-card-time" />}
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
        <div className="flex shrink-0 items-center gap-0.5">
          {replyCount > 0 && (
            <span className="text-body-xs-regular text-tertiary" data-testid="comment-card-expanded-reply-count">
              {replyCount === 1
                ? t("page_comments.gutter.reply_one")
                : t("page_comments.gutter.reply_other", { count: replyCount })}
            </span>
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
          <ThreadMenu threadId={threadId} canDelete={canDeleteThread} />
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
        </div>
      </div>
      <PageThreadComments
        threadId={threadId}
        comments={comments}
        currentUserId={currentUserId}
        workspaceId={workspaceId}
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        pageId={pageId}
        disabled={disabled}
        variant="card"
        onUpdate={onUpdate}
        onRemove={onRemove}
      />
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

type ThreadFilter = "open" | "resolved" | "mine" | "mentions";
type ThreadSort = "position" | "newest";
const FILTERS: ThreadFilter[] = ["open", "resolved", "mine", "mentions"];

/** One thread as the list shows it. */
type TThreadRow = TPageThreadSummary & {
  authorName: string;
  createdAt: string;
  replyCount: number;
  openingLine: string;
  /** The words around a spot's anchor, from its stored context. */
  spotContext: string;
  /** Index in the caller's list, the fallback order for threads with no position yet. */
  order: number;
};

const htmlToPlainText = (html: string): string =>
  html
    .replace(/<[^>]*>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/\s+/g, " ")
    .trim();

const openingLineOf = (comment: TPageComment | undefined, deletedLabel: string): string => {
  if (!comment) return "";
  if (comment.is_deleted) return deletedLabel;
  const plain = comment.comment_stripped?.trim() || htmlToPlainText(comment.comment_html ?? "");
  return plain.length > 120 ? `${plain.slice(0, 120).trimEnd()}…` : plain;
};

/** The words around a spot's caret: the tail of the prefix and head of the suffix. */
const spotContextOf = (anchor: TPageCommentAnchor | undefined): string => {
  if (!anchor) return "";
  const before = anchor.prefix.trim().split(/\s+/).slice(-3).join(" ");
  const after = anchor.suffix.trim().split(/\s+/).slice(0, 3).join(" ");
  return [before, after].filter(Boolean).join(" ");
};

const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Whether a comment's body mentions a user: a mention chip by id, or "@Name" in its text. */
const commentMentions = (comment: TPageComment, userId: string | undefined, name: string): boolean => {
  const html = comment.comment_html ?? "";
  // A mention node stores the mentioned user's id in `entity_identifier`
  // (`id` is the node's per-insert transaction id, a random UUID — never the user).
  if (userId && new RegExp(`<mention-component[^>]*\\sentity_identifier="${escapeRegExp(userId)}"`, "i").test(html)) {
    return true;
  }
  // A plain typed mention ("@Ada") matches the display name in the stripped text or HTML.
  if (!name) return false;
  const pattern = new RegExp(`(^|[^\\w@])@${escapeRegExp(name)}(?![\\w-])`, "i");
  return pattern.test(htmlToPlainText(html)) || pattern.test(comment.comment_stripped ?? "");
};

/**
 * The thread list: filters (Open default, Resolved, Mine, Mentions me), search
 * over comment bodies and quotes, and ordering by document position (default)
 * or newest activity. Comments keep the store's fetch order (oldest first); a
 * defensive timestamp sort keeps a reply after the comment it answered.
 */
function buildThreadRows(args: {
  threads: TPageThreadSummary[];
  filter: ThreadFilter;
  sort: ThreadSort;
  query: string;
  anchorPositions: Record<string, number>;
  currentUserId: string | undefined;
  currentUserName: string;
  getComments: (threadId: string) => TPageComment[];
  getAuthorName: (actor: string) => string;
  deletedLabel: string;
}): TThreadRow[] {
  const {
    threads,
    filter,
    sort,
    query,
    anchorPositions,
    currentUserId,
    currentUserName,
    getComments,
    getAuthorName,
    deletedLabel,
  } = args;
  const needle = query.trim().toLowerCase();
  const rows: TThreadRow[] = [];
  threads.forEach((thread, order) => {
    // oxlint-disable-next-line no-array-sort -- sorts a copy, never the store
    const comments = [...getComments(thread.threadId)].sort((a, b) =>
      a.created_at === b.created_at ? 0 : a.created_at < b.created_at ? -1 : 1
    );
    if (needle) {
      const quote = thread.kind === "range" ? thread.quotedText : "";
      const bodies = comments
        .filter((comment) => !comment.is_deleted)
        .map((comment) => `${comment.comment_stripped ?? ""} ${htmlToPlainText(comment.comment_html ?? "")}`);
      if (!`${quote} ${bodies.join(" ")}`.toLowerCase().includes(needle)) return;
    }
    if (filter === "open" && thread.resolved) return;
    if (filter === "resolved" && !thread.resolved) return;
    const participantIds = thread.participantIds ?? comments.map((comment) => comment.actor);
    if (filter === "mine" && !participantIds.includes(currentUserId ?? "")) return;
    if (filter === "mentions" && !comments.some((comment) => commentMentions(comment, currentUserId, currentUserName)))
      return;
    const root = comments[0];
    const anchor = comments
      .flatMap((comment) => comment.anchors ?? [])
      .find((entry) => entry.thread_id === thread.threadId);
    rows.push({
      ...thread,
      authorName: getAuthorName(thread.authorId) || root?.actor_detail?.display_name || "",
      createdAt: root?.created_at ?? "",
      replyCount: Math.max(0, comments.length > 0 ? comments.length - 1 : thread.commentCount - 1),
      openingLine: openingLineOf(root, deletedLabel),
      spotContext: spotContextOf(anchor),
      order,
    });
  });
  rows.sort((a, b) => {
    if (sort === "newest") {
      const aTime = a.lastActivityAt ?? a.createdAt;
      const bTime = b.lastActivityAt ?? b.createdAt;
      return aTime === bTime ? a.order - b.order : aTime < bTime ? 1 : -1;
    }
    const aPos = anchorPositions[a.threadId];
    const bPos = anchorPositions[b.threadId];
    if (aPos !== undefined && bPos !== undefined) return aPos - bPos;
    if (aPos !== undefined) return -1;
    if (bPos !== undefined) return 1;
    return a.order - b.order;
  });
  return rows;
}

/** The one list label: quoted text for a range, "At: <words around the spot>" for a spot. */
function threadLabel(
  thread: TThreadRow | TPageThreadSummary,
  t: (key: string, params?: Record<string, unknown>) => string
): string {
  if (thread.kind === "spot") {
    const context = "spotContext" in thread ? thread.spotContext : "";
    return context ? t("page_comments.at_spot", { text: context }) : t("page_comments.labels.comment");
  }
  return thread.quotedText || t("page_comments.labels.comment");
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
  orphaned: boolean;
  onResolve: () => void;
  onReopen: () => void;
  onReveal: () => void;
  /** The one reply path: the provider anchors it on this thread (range or spot). */
  onSubmitComment: (data: Partial<Omit<TIssueComment, "anchors">>) => Promise<string | undefined>;
  /** What the reply composer's selection bar offers besides "Ask copilot". */
  selectionActions?: TEditorSelectionActions;
  /** Whether the reply composer must take focus on mount (a dedup "Comment" opened this thread). */
  autoFocusReply?: boolean;
}) {
  const {
    currentUserId,
    workspaceId,
    onRemove,
    onUpdate,
    workspaceSlug,
    projectId,
    pageId,
    disabled,
    threadId,
    comments,
    resolved,
    orphaned,
    onResolve,
    onReopen,
    onReveal,
    onSubmitComment,
    selectionActions,
    autoFocusReply = false,
  } = props;
  const { t } = useTranslation();
  const { getUserDetails } = useMember();
  const canDeleteThread = useCanDeleteThread(threadId, workspaceSlug, projectId);
  const anchor: TPageCommentAnchor | undefined = comments
    .flatMap((comment) => comment.anchors ?? [])
    .find((entry) => entry.thread_id === threadId);
  const quotes: TCommentQuote[] = anchor?.quoted_text ? [{ threadId, text: anchor.quoted_text }] : [];
  // Who and when resolved the thread (recorded on the anchor / comment).
  const resolvedAt = anchor?.resolved_at ?? comments.find((comment) => comment.resolved_at)?.resolved_at ?? null;
  const resolvedById = anchor?.resolved_by ?? comments.find((comment) => comment.resolved_by)?.resolved_by ?? null;
  const resolver = resolvedById ? getUserDetails(resolvedById) : undefined;
  const resolverName = resolver?.display_name ?? "";
  // Replies after the first comment, shown consistently as "N replies".
  const replyCount = Math.max(0, comments.length - 1);

  // The reply composer takes focus on mount when a dedup "Comment" opened this
  // thread (passed as `autoFocus` to CommentCreate below). The request is
  // cleared by the provider when the panel closes or another thread opens, so
  // a later re-render cannot yank focus back into the composer.

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {anchor?.quoted_text ? (
        <div className="px-4 pt-3" data-testid="page-thread-panel-quote">
          <QuoteChip text={anchor.quoted_text} onClick={onReveal} />
        </div>
      ) : (
        <div className="px-4 pt-3 text-body-xs-medium text-tertiary" data-testid="page-thread-panel-kind">
          {t("page_comments.labels.comment")}
        </div>
      )}
      {orphaned && (
        <div
          className="mx-4 mt-3 rounded-sm border border-subtle bg-surface-2 px-3 py-2 text-body-xs-regular text-tertiary"
          data-testid="page-thread-orphaned"
        >
          {t("issue.comments.thread.panel.orphaned")}
        </div>
      )}
      <div className="flex items-center justify-between gap-2 px-4 pt-3">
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
        <div className="flex items-center gap-2">
          {replyCount > 0 && (
            <span className="text-body-xs-regular text-tertiary" data-testid="page-thread-reply-count">
              {replyCount === 1
                ? t("page_comments.gutter.reply_one")
                : t("page_comments.gutter.reply_other", { count: replyCount })}
            </span>
          )}
          <ThreadMenu threadId={threadId} canDelete={canDeleteThread} />
        </div>
      </div>
      {resolved && (
        <div
          className="flex items-baseline gap-1 px-4 text-body-xs-regular text-tertiary"
          data-testid="page-thread-resolved-info"
        >
          <span>{t("page_comments.thread.resolved_by", { name: resolverName || t("notification.unknown_user") })}</span>
          {resolvedAt && <CommentTime iso={resolvedAt} testId="page-thread-resolved-time" />}
        </div>
      )}
      <div className={`flex-1 overflow-y-auto px-3 py-2 ${orphaned ? "opacity-60" : ""}`}>
        {comments.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary">{t("issue.comments.thread.panel.empty")}</p>
        ) : null}
        <PageThreadComments
          key={threadId}
          threadId={threadId}
          comments={comments}
          currentUserId={currentUserId}
          workspaceId={workspaceId}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          pageId={pageId}
          disabled={disabled}
          variant="pane"
          onUpdate={onUpdate}
          onRemove={onRemove}
        />
      </div>
      {!disabled && (
        <div className="border-t border-subtle px-2 py-2" data-testid="page-thread-panel-composer">
          <CommentCreate
            workspaceSlug={workspaceSlug}
            entityId={props.pageId}
            projectId={projectId}
            // oxlint-disable-next-line jsx-a11y/no-autofocus -- a dedup "Comment" opens this thread ready to reply
            autoFocus={autoFocusReply}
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

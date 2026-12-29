/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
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

type Props = {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  disabled?: boolean;
};

const MOBILE_BREAKPOINT = 768;

/**
 * Page comments, shown the same way work item threads are: a right-side panel
 * on desktop and a bottom sheet on a phone. A page body is collaborative, so
 * this lists the page's threads and opens one to reply, resolve or reopen.
 * Unanchored general discussion threads live under their own section with an
 * always-available composer.
 */
export const PageCommentPanel = observer(function PageCommentPanel(props: Props) {
  const { workspaceSlug, projectId, pageId, disabled = false } = props;
  // hooks
  const { t } = useTranslation();
  const {
    activeThreadId,
    isPanelOpen,
    closeThread,
    openThread,
    openThreads,
    pendingQuotes,
    removePendingQuote,
    getCommentsForThread,
    getThreads,
    isThreadResolved,
    resolveThread,
    reopenThread,
    revealThread,
    submitAnchoredComment,
    submitDiscussionComment,
    replyToDiscussionThread,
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

  if (!isPanelOpen) return null;

  const allThreads = getThreads();
  const discussionThreads = allThreads.filter((thread) => !thread.quotedText);
  const threads = allThreads.filter((thread) =>
    filter === "open" ? !thread.resolved : filter === "resolved" ? thread.resolved : true
  );

  const openThreadAndReveal = (threadId: string) => {
    openThread(threadId);
    revealThread(threadId);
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
      onSubmitQuote={async (data, quotes) => {
        const anchor = getCommentsForThread(threadId)
          .flatMap((comment) => comment.anchors)
          .find((entry) => entry.thread_id === threadId);
        const comment = await submitAnchoredComment(data, [
          {
            thread_id: threadId,
            quoted_text: quotes[0]?.text ?? "",
            prefix: anchor?.prefix ?? "",
            suffix: anchor?.suffix ?? "",
          },
        ]);
        return comment?.id;
      }}
      onSubmitDiscussion={async (data) => {
        const comment = await replyToDiscussionThread(data, threadId);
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
              // Rebuild each anchor from the quote it names; prefix/suffix come
              // from the pending quote the composer only hands back text.
              const anchors = quotes.map((quote) => {
                const pending = pendingQuotes.find((item) => item.threadId === quote.threadId);
                return {
                  thread_id: quote.threadId,
                  quoted_text: quote.text,
                  prefix: pending?.prefix ?? "",
                  suffix: pending?.suffix ?? "",
                };
              });
              const comment = await submitAnchoredComment(data, anchors);
              return comment?.id;
            }}
          />
        </div>
      )}
      {!disabled && (
        <div className="border-b border-subtle px-2 py-2" data-testid="page-discussion-section">
          <div className="px-1 pb-1 text-body-xs-medium text-secondary">{t("page_comments.discussion.title")}</div>
          <div data-testid="page-discussion-composer">
            <CommentCreate
              workspaceSlug={workspaceSlug}
              entityId={pageId}
              projectId={projectId}
              selectionActions={composerSelectionActions}
              onSubmit={async (data) => {
                const comment = await submitDiscussionComment(data);
                return comment?.id;
              }}
            />
          </div>
          {discussionThreads.length > 0 && (
            <div className="mt-2 flex flex-col gap-1" data-testid="page-discussion-threads">
              {discussionThreads.map((thread) => (
                <div
                  key={thread.threadId}
                  className="rounded-md border border-subtle bg-surface-2 px-2 py-1.5"
                  data-testid="page-discussion-thread"
                  data-thread-id={thread.threadId}
                >
                  <button
                    type="button"
                    className="flex w-full items-center justify-between gap-2 text-left text-body-xs-medium text-secondary hover:text-primary"
                    onClick={() => openThreadAndReveal(thread.threadId)}
                    data-testid="page-discussion-thread-open"
                  >
                    <span>{t("page_comments.discussion.title")}</span>
                    <span className="text-body-xs-regular text-tertiary">
                      {thread.commentCount} {thread.commentCount === 1 ? t("common.comment") : t("common.comments")}
                    </span>
                  </button>
                  <div className="mt-1 flex flex-col gap-1.5">
                    {getCommentsForThread(thread.threadId).map((comment) => (
                      <ThreadComment
                        key={comment.id}
                        comment={comment}
                        workspaceId={workspaceId}
                        workspaceSlug={workspaceSlug}
                        projectId={projectId}
                      />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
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
      <div className="flex-1 overflow-y-auto px-2 py-2">
        {threads.length === 0 ? (
          <p className="px-2 py-4 text-body-sm-regular text-tertiary" data-testid="page-thread-list-empty">
            {t("issue.comments.thread.panel.list_empty")}
          </p>
        ) : (
          threads.map((thread) => (
            <button
              key={thread.threadId}
              type="button"
              className="w-full rounded-md border border-transparent p-2 text-left hover:bg-surface-2"
              onClick={() => openThreadAndReveal(thread.threadId)}
              data-testid="page-thread-list-item"
              data-thread-id={thread.threadId}
            >
              <span className="block truncate text-body-sm-regular text-secondary">
                {thread.quotedText || t("page_comments.discussion.title")}
              </span>
              <span className="mt-1 flex items-center gap-2 text-body-xs-regular text-tertiary">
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
          data-testid="page-thread-panel"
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
      {/* Kept below the work-item peek (z-[25]) so a peek opened from the page
          stacks above the panel instead of being covered by its backdrop. */}
      <button
        type="button"
        aria-label={t("issue.comments.thread.panel.close")}
        className="absolute inset-0 z-10 bg-black/20"
        onClick={closeThread}
        data-testid="page-thread-panel-backdrop"
      />
      <aside
        className="shadow-lg absolute inset-y-0 right-0 z-20 flex w-[380px] max-w-full flex-col border-l border-subtle bg-surface-1"
        role="dialog"
        aria-modal="true"
        data-testid="page-thread-panel"
        data-variant="side"
      >
        {title}
        {body}
      </aside>
    </>
  );
});

/** One comment body inside a discussion thread preview or a thread detail. */
function ThreadComment(props: {
  comment: TPageComment;
  workspaceId: string;
  workspaceSlug: string;
  projectId: string;
}) {
  const { comment, workspaceId, workspaceSlug, projectId } = props;
  const { getUserDetails } = useMember();
  const member = getUserDetails(comment.actor);
  const name = member?.display_name ?? comment.actor_detail?.display_name ?? "";
  return (
    <div className="flex gap-2">
      <Avatar
        alt={name}
        fallback={name?.[0]?.toUpperCase()}
        size="2xs"
        src={member?.avatar_url ? getFileURL(member.avatar_url) : undefined}
      />
      <div className="min-w-0 flex-1">
        <span className="text-body-xs-medium text-primary">{name}</span>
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
      </div>
    </div>
  );
}

function PageThreadDetail(props: {
  currentUserId: string | undefined;
  workspaceId: string;
  onRemove: (commentId: string) => void;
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
  /** The composer hands only the body; the thread supplies the anchor. */
  onSubmitQuote: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    quotes: TCommentQuote[]
  ) => Promise<string | undefined>;
  /** Reply to an unanchored (general discussion) thread. */
  onSubmitDiscussion: (data: Partial<Omit<TIssueComment, "anchors">>) => Promise<string | undefined>;
  /** What the reply composer's selection bar offers besides "Ask copilot". */
  selectionActions?: TEditorSelectionActions;
}) {
  const {
    currentUserId,
    workspaceId,
    onRemove,
    workspaceSlug,
    projectId,
    disabled,
    threadId,
    comments,
    resolved,
    onResolve,
    onReopen,
    onReveal,
    onSubmitQuote,
    onSubmitDiscussion,
    selectionActions,
  } = props;
  const { t } = useTranslation();
  const { getUserDetails } = useMember();
  const anchor: TPageCommentAnchor | undefined = comments
    .flatMap((comment) => comment.anchors ?? [])
    .find((entry) => entry.thread_id === threadId);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {anchor?.quoted_text && (
        <div className="px-4 pt-3" data-testid="page-thread-panel-quote">
          <QuoteChip text={anchor.quoted_text} onClick={onReveal} />
        </div>
      )}
      {!disabled && (
        <div className="flex items-center gap-2 px-4 pt-3">
          {resolved ? (
            <button
              type="button"
              onClick={onReopen}
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
              data-testid="page-thread-reopen"
            >
              <RefreshOutline className="size-3.5" />
              {t("issue.comments.thread.actions.reopen")}
            </button>
          ) : (
            <button
              type="button"
              onClick={onResolve}
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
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
                </div>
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
                  <button
                    type="button"
                    className="mt-1 text-body-xs-regular text-tertiary hover:text-primary"
                    onClick={() => onRemove(comment.id)}
                    data-testid="page-thread-comment-remove"
                  >
                    {t("common.remove")}
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {!disabled &&
        (anchor ? (
          <div className="border-t border-subtle px-2 py-2" data-testid="page-thread-panel-composer">
            <CommentCreate
              workspaceSlug={workspaceSlug}
              entityId={props.pageId}
              projectId={projectId}
              quotes={[{ threadId, text: anchor.quoted_text }]}
              selectionActions={selectionActions}
              onSubmitQuote={onSubmitQuote}
            />
          </div>
        ) : (
          <div className="border-t border-subtle px-2 py-2" data-testid="page-thread-panel-composer">
            <CommentCreate
              workspaceSlug={workspaceSlug}
              entityId={props.pageId}
              projectId={projectId}
              selectionActions={selectionActions}
              onSubmit={onSubmitDiscussion}
            />
          </div>
        ))}
    </div>
  );
}

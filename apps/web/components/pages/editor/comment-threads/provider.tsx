/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import { useSearchParams } from "next/navigation";
import { mutate } from "swr";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { requestPageCommentMark, waitForPageCommentMark } from "@plane/editor";
import type { EditorRefApi, TEditorSelectionActions } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type { TIssueComment, TPageComment, TPageCommentAnchor } from "@plane/types";
// hooks
import { usePageCommentStore } from "@/store/page-comments";
// local imports
import type { TCommentThreadSummary } from "@/components/issues/issue-detail/comment-threads/provider";
import { pageOpenThreadCountKey } from "./open-thread-count";

/**
 * A quote selected in the page body, waiting for its comment.
 *
 * The rest of the thread UI (panel, composer, quote chip) is shared with work
 * items; only the storage differs, because a page body is collaborative.
 */
export type TPagePendingQuote = {
  threadId: string;
  text: string;
  prefix: string;
  suffix: string;
};

type TPageCommentThreadsContext = {
  pendingQuotes: TPagePendingQuote[];
  startCommentOnQuote: (quote: Omit<TPagePendingQuote, "threadId">) => void;
  removePendingQuote: (threadId: string) => void;
  clearPendingQuotes: () => void;
  activeThreadId: string | null;
  isPanelOpen: boolean;
  openThread: (threadId: string) => void;
  openThreads: () => void;
  closeThread: () => void;
  revealThread: (threadId: string) => void;
  copyThreadLink: (threadId: string) => void;
  getCommentsForThread: (threadId: string) => TPageComment[];
  getThreads: () => TCommentThreadSummary[];
  /** Number of unresolved (open) threads on this page. */
  getOpenThreadCount: () => number;
  isThreadResolved: (threadId: string) => boolean;
  isThreadOrphaned: (threadId: string) => boolean;
  resolveThread: (threadId: string) => Promise<void>;
  reopenThread: (threadId: string) => Promise<void>;
  /**
   * Create an anchored comment, then ask the live server to place its mark in
   * the page body. The highlight arrives through the collaboration connection,
   * so it is visible a moment later rather than immediately.
   */
  submitAnchoredComment: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    anchors: { thread_id: string; quoted_text: string; prefix?: string; suffix?: string }[]
  ) => Promise<TPageComment | undefined>;
  /**
   * Start a general discussion thread: a comment with no anchors. The server
   * numbers the thread; the reply and the list read `comment.thread_id`.
   */
  submitDiscussionComment: (data: Partial<Omit<TIssueComment, "anchors">>) => Promise<TPageComment | undefined>;
  /** Reply to an unanchored discussion thread on this page (`{"thread_id"}` only). */
  replyToDiscussionThread: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    threadId: string
  ) => Promise<TPageComment | undefined>;
  /** Delete one comment (its author, the page owner or an admin). */
  destroyComment: (commentId: string) => Promise<void>;
  selectionActions: TEditorSelectionActions;
  setEditorRef: (ref: React.RefObject<EditorRefApi | null>) => void;
};

const PageCommentThreadsContext = createContext<TPageCommentThreadsContext | null>(null);

export const usePageCommentThreads = (): TPageCommentThreadsContext => {
  const context = useContext(PageCommentThreadsContext);
  if (!context) throw new Error("usePageCommentThreads must be used within a PageCommentThreadsProvider");
  return context;
};

export const useOptionalPageCommentThreads = (): TPageCommentThreadsContext | null =>
  useContext(PageCommentThreadsContext);

type Props = {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  enabled?: boolean;
  children: React.ReactNode;
};

export const PageCommentThreadsProvider = observer(function PageCommentThreadsProvider(props: Props) {
  const { workspaceSlug, projectId, pageId, enabled = true, children } = props;
  // state
  const [pendingQuotes, setPendingQuotes] = useState<TPagePendingQuote[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [isPanelOpen, setIsPanelOpen] = useState(false);
  // refs
  const editorRefHolder = useRef<React.RefObject<EditorRefApi | null> | null>(null);
  // hooks
  const { t } = useTranslation();
  const commentStore = usePageCommentStore();

  // Load the page's comments once per page.
  useEffect(() => {
    if (!commentStore) return;
    commentStore.fetchComments(workspaceSlug, projectId, pageId).catch((error) => {
      console.error("Failed to load page comments:", error);
    });
    return () => commentStore.clear();
  }, [commentStore, workspaceSlug, projectId, pageId]);

  const setEditorRef = useCallback((ref: React.RefObject<EditorRefApi | null>) => {
    editorRefHolder.current = ref;
  }, []);

  const getEditor = () => editorRefHolder.current?.current ?? null;

  const revealThread = useCallback((threadId: string) => {
    if (!threadId) return;
    const revealed = getEditor()?.revealCommentThread(threadId);
    if (!revealed) {
      setActiveThreadId(threadId);
      setIsPanelOpen(true);
    }
  }, []);

  const openThread = useCallback((threadId: string) => {
    if (!threadId) return;
    setActiveThreadId(threadId);
    setIsPanelOpen(true);
  }, []);

  // Deep link: `?thread=<id>` opens the panel on that thread and reveals it.
  // An anchored thread has a highlight in the document, which is revealed once
  // the editor is ready; a general discussion thread has none, so the panel
  // simply opens on it.
  const searchParams = useSearchParams();
  const linkedThreadId = searchParams.get("thread");
  useEffect(() => {
    if (!linkedThreadId) return;
    setActiveThreadId(linkedThreadId);
    setIsPanelOpen(true);
    // The editor ref arrives after mount; retry on animation frames until the
    // highlight is found, so a deep link still reveals it once the document loads.
    let cancelled = false;
    let attempts = 0;
    const reveal = () => {
      if (cancelled) return;
      if (getEditor()?.revealCommentThread(linkedThreadId)) return;
      attempts += 1;
      if (attempts < 60) requestAnimationFrame(reveal);
    };
    requestAnimationFrame(reveal);
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linkedThreadId]);

  const openThreads = useCallback(() => {
    setActiveThreadId(null);
    setIsPanelOpen(true);
  }, []);

  const closeThread = useCallback(() => {
    setActiveThreadId(null);
    setIsPanelOpen(false);
  }, []);

  const startCommentOnQuote = useCallback((quote: Omit<TPagePendingQuote, "threadId">) => {
    // Each selection is a distinct quote with its own thread id; a second
    // selection must not replace the first. Open the panel so the composer (with
    // a chip per quote) is where the reader types.
    setPendingQuotes((current) => [...current, { threadId: generateThreadId(), ...quote }]);
    setActiveThreadId(null);
    setIsPanelOpen(true);
  }, []);

  const removePendingQuote = useCallback((threadId: string) => {
    setPendingQuotes((current) => current.filter((quote) => quote.threadId !== threadId));
  }, []);

  const clearPendingQuotes = useCallback(() => setPendingQuotes([]), []);

  const getCommentsForThread = useCallback(
    (threadId: string): TPageComment[] =>
      (commentStore?.getComments() ?? []).filter(
        (comment) => comment.thread_id === threadId || comment.anchors?.some((anchor) => anchor.thread_id === threadId)
      ),
    [commentStore]
  );

  const getThreads = useCallback((): TCommentThreadSummary[] => {
    const byThread = new Map<string, Array<{ comment: TPageComment; anchor?: TPageCommentAnchor }>>();
    for (const comment of commentStore?.getComments() ?? []) {
      const anchors = comment.anchors ?? [];
      if (anchors.length > 0) {
        for (const anchor of anchors) {
          const threadId = anchor.thread_id;
          if (!threadId) continue;
          byThread.set(threadId, [...(byThread.get(threadId) ?? []), { comment, anchor }]);
        }
      } else if (comment.thread_id) {
        // A general discussion thread: no quoted range, grouped by its own id.
        byThread.set(comment.thread_id, [...(byThread.get(comment.thread_id) ?? []), { comment }]);
      }
    }
    return Array.from(byThread.entries()).map(([threadId, entries]) => {
      const root = entries[0];
      const anchor = entries.find((entry) => entry.anchor)?.anchor;
      return {
        threadId,
        quotedText: anchor?.quoted_text ?? "",
        authorId: root?.comment?.actor ?? "",
        commentCount: entries.length,
        resolved: entries.some((entry) => Boolean(entry.anchor?.resolved_at ?? entry.comment.resolved_at)),
        orphaned: false,
      };
    });
  }, [commentStore]);

  const isThreadResolved = useCallback(
    (threadId: string) =>
      getCommentsForThread(threadId).some(
        (comment) =>
          Boolean(comment.resolved_at) ||
          comment.anchors.some((anchor) => anchor.thread_id === threadId && Boolean(anchor.resolved_at))
      ),
    [getCommentsForThread]
  );

  const getOpenThreadCount = useCallback(() => getThreads().filter((thread) => !thread.resolved).length, [getThreads]);

  // Track the open-thread count as comments load or change, and keep the module
  // Page tab's badge (which reads it through SWR) in step with this page.
  const openThreadCount = getOpenThreadCount();
  useEffect(() => {
    void mutate(pageOpenThreadCountKey(workspaceSlug, projectId, pageId), openThreadCount, false);
  }, [workspaceSlug, projectId, pageId, openThreadCount]);

  // A page body is collaborative, so whether the quote still exists is decided
  // by the live document; the server reports it when the comment is created.
  const isThreadOrphaned = useCallback((_threadId: string) => false, []);

  const resolveThread = useCallback(
    async (threadId: string) => {
      if (!commentStore) return;
      await commentStore.setThreadResolved(workspaceSlug, projectId, pageId, threadId, true);
    },
    [commentStore, workspaceSlug, projectId, pageId]
  );

  const reopenThread = useCallback(
    async (threadId: string) => {
      if (!commentStore) return;
      await commentStore.setThreadResolved(workspaceSlug, projectId, pageId, threadId, false);
    },
    [commentStore, workspaceSlug, projectId, pageId]
  );

  // Read the store on every render (not memoized on the store object) so a
  // resolve/reopen reaches the editor's highlight styling immediately.
  const resolvedThreadIds = (() => {
    const ids = new Set<string>();
    for (const comment of commentStore?.getComments() ?? []) {
      for (const anchor of comment.anchors ?? []) {
        if (anchor.thread_id && anchor.resolved_at) ids.add(anchor.thread_id);
      }
      if (comment.thread_id && comment.resolved_at && (comment.anchors?.length ?? 0) === 0) {
        ids.add(comment.thread_id);
      }
    }
    return Array.from(ids);
  })();

  // Keep the editor's resolved styling in sync as comments load or change.
  useEffect(() => {
    getEditor()?.setResolvedCommentThreads(resolvedThreadIds);
  }, [resolvedThreadIds]);

  const copyThreadLink = useCallback(
    (threadId: string) => {
      if (!threadId) return;
      // The page URL plus the thread hash opens the page on that comment.
      const url = `${window.location.origin}${window.location.pathname}#page-comment-thread-${threadId}`;
      navigator.clipboard
        ?.writeText(url)
        .then(() =>
          setToast({ title: t("common.success"), type: "success", message: t("issue.comments.copy_link.success") })
        )
        .catch(() =>
          setToast({ title: t("common.error.label"), type: "error", message: t("issue.comments.copy_link.error") })
        );
    },
    [t]
  );

  const submitAnchoredComment = useCallback(
    async (
      data: Partial<Omit<TIssueComment, "anchors">>,
      anchors: { thread_id: string; quoted_text: string; prefix?: string; suffix?: string }[]
    ) => {
      if (!commentStore) return undefined;
      const comment = await commentStore.createComment(workspaceSlug, projectId, pageId, {
        comment_html: data.comment_html ?? "<p></p>",
        anchors,
      });
      // The body belongs to the live server, and its Yjs document is the only
      // copy that survives the next save. Ask it to place each mark in that
      // document; every editor then receives them through normal document sync,
      // so a concurrent edit merges instead of overwriting the highlights.
      const emit = getEditor()?.emitRealTimeUpdate as ((payload: string) => void) | undefined;
      const allRequested = anchors.every((anchor) =>
        requestPageCommentMark(emit, {
          thread_id: anchor.thread_id,
          quoted_text: anchor.quoted_text,
          prefix: anchor.prefix ?? "",
          suffix: anchor.suffix ?? "",
        })
      );
      if (!allRequested) {
        setToast({ title: t("common.error.label"), type: "error", message: t("issue.comments.thread.resolve.error") });
      } else {
        // The highlights land through the collaboration connection, a moment
        // after the request. Waiting for them means the reader finds out here
        // rather than noticing later that a quote was never highlighted.
        const placed = await waitForPageCommentMark(() =>
          anchors.every((anchor) => Boolean(getEditor()?.hasCommentThread(anchor.thread_id)))
        );
        if (!placed) {
          setToast({
            title: t("common.error.label"),
            type: "warning",
            message: t("issue.comments.thread.panel.orphaned"),
          });
        }
      }
      setPendingQuotes([]);
      return comment;
    },
    [commentStore, workspaceSlug, projectId, pageId, t]
  );

  const submitDiscussionComment = useCallback(
    async (data: Partial<Omit<TIssueComment, "anchors">>) => {
      if (!commentStore) return undefined;
      return commentStore.createComment(workspaceSlug, projectId, pageId, {
        comment_html: data.comment_html ?? "<p></p>",
      });
    },
    [commentStore, workspaceSlug, projectId, pageId]
  );

  const replyToDiscussionThread = useCallback(
    async (data: Partial<Omit<TIssueComment, "anchors">>, threadId: string) => {
      if (!commentStore) return undefined;
      return commentStore.createComment(workspaceSlug, projectId, pageId, {
        comment_html: data.comment_html ?? "<p></p>",
        thread_id: threadId,
      });
    },
    [commentStore, workspaceSlug, projectId, pageId]
  );

  const selectionActions: TEditorSelectionActions = useMemo(
    () =>
      enabled
        ? {
            commentLabel: t("issue.comments.thread.actions.comment"),
            onCommentSelection: ({ text, prefix, suffix }) => startCommentOnQuote({ text, prefix, suffix }),
            onCommentThreadClick: (threadId) => openThread(threadId),
          }
        : {},
    [enabled, t, startCommentOnQuote, openThread]
  );

  const destroyComment = useCallback(
    async (commentId: string) => {
      if (!commentStore) return;
      const removed = commentStore.getComments().find((comment) => comment.id === commentId);
      const threadId = removed?.thread_id ?? removed?.anchors?.map((anchor) => anchor.thread_id).find(Boolean) ?? null;
      await commentStore.removeComment(workspaceSlug, projectId, pageId, commentId);
      // Deleting a thread's last comment drops its highlight from the document
      // (a general discussion thread has no highlight to drop).
      if (threadId && getCommentsForThread(threadId).length === 0) {
        getEditor()?.removeCommentThread(threadId);
      }
    },
    [commentStore, workspaceSlug, projectId, pageId, getCommentsForThread]
  );

  const value = useMemo<TPageCommentThreadsContext>(
    () => ({
      pendingQuotes,
      startCommentOnQuote,
      removePendingQuote,
      clearPendingQuotes,
      activeThreadId,
      isPanelOpen,
      openThread,
      openThreads,
      closeThread,
      revealThread,
      copyThreadLink,
      getCommentsForThread,
      getThreads,
      getOpenThreadCount,
      isThreadResolved,
      isThreadOrphaned,
      resolveThread,
      reopenThread,
      submitAnchoredComment,
      submitDiscussionComment,
      replyToDiscussionThread,
      selectionActions,
      setEditorRef,
      destroyComment,
    }),
    [
      pendingQuotes,
      startCommentOnQuote,
      removePendingQuote,
      clearPendingQuotes,
      activeThreadId,
      isPanelOpen,
      openThread,
      openThreads,
      closeThread,
      revealThread,
      copyThreadLink,
      getCommentsForThread,
      getThreads,
      getOpenThreadCount,
      isThreadResolved,
      isThreadOrphaned,
      resolveThread,
      reopenThread,
      submitAnchoredComment,
      submitDiscussionComment,
      replyToDiscussionThread,
      selectionActions,
      destroyComment,
      setEditorRef,
    ]
  );

  return <PageCommentThreadsContext.Provider value={value}>{children}</PageCommentThreadsContext.Provider>;
});

/** Generate a thread id on the client so the comment and its mark share one id. */
function generateThreadId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

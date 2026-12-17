/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { requestPageCommentMark, waitForPageCommentMark } from "@plane/editor";
import type { EditorRefApi, TEditorSelectionActions } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type { TIssueComment, TPageComment } from "@plane/types";
// hooks
import { usePageCommentStore } from "@/store/page-comments";
// local imports
import type { TCommentThreadSummary } from "@/components/issues/issue-detail/comment-threads/provider";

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
  pendingQuote: TPagePendingQuote | null;
  startCommentOnQuote: (quote: Omit<TPagePendingQuote, "threadId">) => void;
  clearPendingQuote: () => void;
  activeThreadId: string | null;
  isPanelOpen: boolean;
  openThread: (threadId: string) => void;
  openThreads: () => void;
  closeThread: () => void;
  revealThread: (threadId: string) => void;
  copyThreadLink: (threadId: string) => void;
  getCommentsForThread: (threadId: string) => TPageComment[];
  getThreads: () => TCommentThreadSummary[];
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
    data: Partial<Omit<TIssueComment, "anchor">>,
    anchor: { thread_id: string; quoted_text: string; prefix?: string; suffix?: string }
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
  const [pendingQuote, setPendingQuote] = useState<TPagePendingQuote | null>(null);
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

  const openThreads = useCallback(() => {
    setActiveThreadId(null);
    setIsPanelOpen(true);
  }, []);

  const closeThread = useCallback(() => {
    setActiveThreadId(null);
    setIsPanelOpen(false);
  }, []);

  const startCommentOnQuote = useCallback((quote: Omit<TPagePendingQuote, "threadId">) => {
    setPendingQuote({ threadId: generateThreadId(), ...quote });
    setActiveThreadId(null);
    setIsPanelOpen(false);
  }, []);

  const clearPendingQuote = useCallback(() => setPendingQuote(null), []);

  const getCommentsForThread = useCallback(
    (threadId: string): TPageComment[] =>
      (commentStore?.getComments() ?? []).filter((comment) => comment.anchor?.thread_id === threadId),
    [commentStore]
  );

  const getThreads = useCallback((): TCommentThreadSummary[] => {
    const byThread = new Map<string, TPageComment[]>();
    for (const comment of commentStore?.getComments() ?? []) {
      const threadId = comment.anchor?.thread_id;
      if (!threadId) continue;
      byThread.set(threadId, [...(byThread.get(threadId) ?? []), comment]);
    }
    return Array.from(byThread.entries()).map(([threadId, comments]) => {
      const root = comments[0];
      return {
        threadId,
        quotedText: root?.anchor?.quoted_text ?? "",
        authorId: root?.actor ?? "",
        commentCount: comments.length,
        resolved: comments.some((comment) => Boolean(comment.anchor?.resolved_at)),
        orphaned: false,
      };
    });
  }, [commentStore]);

  const isThreadResolved = useCallback(
    (threadId: string) => getCommentsForThread(threadId).some((comment) => Boolean(comment.anchor?.resolved_at)),
    [getCommentsForThread]
  );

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

  const resolvedThreadIds = useMemo(() => {
    const ids = new Set<string>();
    for (const comment of commentStore?.getComments() ?? []) {
      if (comment.anchor?.thread_id && comment.anchor.resolved_at) ids.add(comment.anchor.thread_id);
    }
    return Array.from(ids);
  }, [commentStore]);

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
      data: Partial<Omit<TIssueComment, "anchor">>,
      anchor: { thread_id: string; quoted_text: string; prefix?: string; suffix?: string }
    ) => {
      if (!commentStore) return undefined;
      const comment = await commentStore.createComment(workspaceSlug, projectId, pageId, {
        comment_html: data.comment_html ?? "<p></p>",
        anchor,
      });
      // The body belongs to the live server, and its Yjs document is the only
      // copy that survives the next save. Ask it to place the mark in that
      // document; every editor then receives it through normal document sync,
      // so a concurrent edit merges instead of overwriting the highlight.
      const requested = requestPageCommentMark(
        getEditor()?.emitRealTimeUpdate as ((payload: string) => void) | undefined,
        {
          thread_id: anchor.thread_id,
          quoted_text: anchor.quoted_text,
          prefix: anchor.prefix ?? "",
          suffix: anchor.suffix ?? "",
        }
      );
      if (!requested) {
        setToast({ title: t("common.error.label"), type: "error", message: t("issue.comments.thread.resolve.error") });
      } else {
        // The highlight lands through the collaboration connection, a moment
        // after the request. Waiting for it means the reader finds out here
        // rather than noticing later that the quote was never highlighted.
        const placed = await waitForPageCommentMark(
          () => Boolean(getEditor()?.hasCommentThread(anchor.thread_id))
        );
        if (!placed) {
          setToast({ title: t("common.error.label"), type: "warning", message: t("issue.comments.thread.panel.orphaned") });
        }
      }
      setPendingQuote(null);
      return comment;
    },
    [commentStore, workspaceSlug, projectId, pageId, t]
  );

  const selectionActions: TEditorSelectionActions = useMemo(
    () =>
      enabled
        ? {
            commentLabel: t("issue.comments.thread.actions.comment"),
            copyLinkLabel: t("issue.comments.thread.actions.copy_link"),
            onCommentSelection: ({ text, prefix, suffix }) => startCommentOnQuote({ text, prefix, suffix }),
            onCopyLinkSelection: ({ text }) => {
              if (!text.trim()) return;
              const threadId = getEditor()?.getCommentThreadAtSelection();
              copyThreadLink(threadId ?? "");
            },
            onCommentThreadClick: (threadId) => openThread(threadId),
          }
        : {},
    [enabled, t, startCommentOnQuote, copyThreadLink, openThread]
  );

  const destroyComment = useCallback(
    async (commentId: string) => {
      if (!commentStore) return;
      await commentStore.removeComment(workspaceSlug, projectId, pageId, commentId);
    },
    [commentStore, workspaceSlug, projectId, pageId]
  );

  const value = useMemo<TPageCommentThreadsContext>(
    () => ({
      pendingQuote,
      startCommentOnQuote,
      clearPendingQuote,
      activeThreadId,
      isPanelOpen,
      openThread,
      openThreads,
      closeThread,
      revealThread,
      copyThreadLink,
      getCommentsForThread,
      getThreads,
      isThreadResolved,
      isThreadOrphaned,
      resolveThread,
      reopenThread,
      submitAnchoredComment,
      selectionActions,
      setEditorRef,
      destroyComment,
    }),
    [
      pendingQuote,
      startCommentOnQuote,
      clearPendingQuote,
      activeThreadId,
      isPanelOpen,
      openThread,
      openThreads,
      closeThread,
      revealThread,
      copyThreadLink,
      getCommentsForThread,
      getThreads,
      isThreadResolved,
      isThreadOrphaned,
      resolveThread,
      reopenThread,
      submitAnchoredComment,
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

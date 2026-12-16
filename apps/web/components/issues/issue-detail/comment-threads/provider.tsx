/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { setToast } from "@plane/blocks/toast";
import type { EditorRefApi, TEditorSelectionActions } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type { TCommentsOperations, TCreateCommentAnchor, TIssueComment } from "@plane/types";
import { copyUrlToClipboard, generateWorkItemLink } from "@plane/utils";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
// services
import { IssueCommentService } from "@/services/issue";
// local imports
import { wrapQuotedRange } from "./wrap-quote";

/** A quote the reader selected and is about to comment on. */
export type TPendingCommentQuote = {
  threadId: string;
  text: string;
  prefix: string;
  suffix: string;
};

type TCommentThreadsContext = {
  /** The quote awaiting a comment, or null. */
  pendingQuote: TPendingCommentQuote | null;
  /** Begin a comment on a quote; opens the composer with the quote chip. */
  startCommentOnQuote: (quote: Omit<TPendingCommentQuote, "threadId">) => void;
  /** Dismiss the pending quote (the composer's chip close button). */
  clearPendingQuote: () => void;
  /** The thread open in the side panel / bottom sheet, or null. */
  activeThreadId: string | null;
  /** Open a thread in the panel. */
  openThread: (threadId: string) => void;
  /** Close the thread panel. */
  closeThread: () => void;
  /** Scroll to a thread's highlight and flash it. */
  revealThread: (threadId: string) => void;
  /** Copy a deep link that opens the item scrolled to the thread's highlight. */
  copyThreadLink: (threadId: string) => void;
  /** Comments belonging to a thread (usually one, until replies are added). */
  getCommentsForThread: (threadId: string) => TIssueComment[];
  /**
   * Persist an anchored comment: create the comment with its anchor and write the
   * thread mark into the description so the quote is highlighted.
   */
  submitAnchoredComment: (
    data: Partial<Omit<TIssueComment, "anchor">>,
    anchor: TCreateCommentAnchor
  ) => Promise<Partial<TIssueComment> | undefined>;
  /** The value to hand to the description editor's `selectionActions`. */
  selectionActions: TEditorSelectionActions;
  /** Size of the description editor ref, used to reveal/annotate in place. */
  setEditorRef: (ref: React.RefObject<EditorRefApi | null>) => void;
};

const CommentThreadsContext = createContext<TCommentThreadsContext | null>(null);

export const useCommentThreads = (): TCommentThreadsContext => {
  const context = useContext(CommentThreadsContext);
  if (!context) throw new Error("useCommentThreads must be used within a CommentThreadsProvider");
  return context;
};

/** Like {@link useCommentThreads} but returns null when no provider is mounted. */
export const useOptionalCommentThreads = (): TCommentThreadsContext | null => useContext(CommentThreadsContext);

type Props = {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  activityOperations: TCommentsOperations;
  /** When false the selection actions and thread panel are disabled (e.g. read-only). */
  enabled?: boolean;
  children: React.ReactNode;
};

export const CommentThreadsProvider = observer(function CommentThreadsProvider(props: Props) {
  const { workspaceSlug, projectId, issueId, activityOperations, enabled = true, children } = props;
  // states
  const [pendingQuote, setPendingQuote] = useState<TPendingCommentQuote | null>(null);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  // refs
  const editorRefHolder = useRef<React.RefObject<EditorRefApi | null> | null>(null);
  // hooks
  const { t } = useTranslation();
  const {
    comment: { commentMap, getCommentsByIssueId },
    issue: { getIssueById },
  } = useIssueDetail();
  const { getProjectById } = useProject();
  const issueCommentService = useMemo(() => new IssueCommentService(), []);
  // derived values
  const issueDetails = issueId ? getIssueById(issueId) : undefined;
  const projectDetails = projectId ? getProjectById(projectId) : undefined;

  const setEditorRef = useCallback((ref: React.RefObject<EditorRefApi | null>) => {
    // Store the ref object so reads at call time see the mounted editor, even
    // though the editor mounts asynchronously after the provider.
    editorRefHolder.current = ref;
  }, []);

  const getEditor = () => editorRefHolder.current?.current ?? null;

  const getThreadAnchor = useCallback(
    (threadId: string): string | null => {
      // The item link plus the thread hash; opening it scrolls to the highlight.
      if (!issueDetails) return null;
      const workItemLink = generateWorkItemLink({
        workspaceSlug,
        projectId: issueDetails.project_id,
        issueId,
        projectIdentifier: projectDetails?.identifier,
        sequenceId: issueDetails.sequence_id,
      });
      return `${workItemLink}#comment-thread-${threadId}`;
    },
    [issueDetails, projectDetails?.identifier, workspaceSlug, issueId]
  );

  const revealThread = useCallback((threadId: string) => {
    if (!threadId) return;
    const revealed = getEditor()?.revealCommentThread(threadId);
    if (!revealed) {
      // The thread exists but its mark is missing (e.g. the description was
      // edited) — still open the panel so the comment stays reachable.
      setActiveThreadId(threadId);
    }
  }, []);

  const openThread = useCallback((threadId: string) => {
    if (!threadId) return;
    setActiveThreadId(threadId);
  }, []);

  const closeThread = useCallback(() => setActiveThreadId(null), []);

  const startCommentOnQuote = useCallback((quote: Omit<TPendingCommentQuote, "threadId">) => {
    const threadId = generateThreadId();
    setPendingQuote({ threadId, ...quote });
    setActiveThreadId(null);
  }, []);

  const clearPendingQuote = useCallback(() => setPendingQuote(null), []);

  const copyThreadLink = useCallback(
    (threadId: string) => {
      const link = getThreadAnchor(threadId);
      if (!link) return;
      copyUrlToClipboard(link)
        .then(() =>
          setToast({ title: t("common.success"), type: "success", message: t("issue.comments.copy_link.success") })
        )
        .catch(() =>
          setToast({ title: t("common.error.label"), type: "error", message: t("issue.comments.copy_link.error") })
        );
    },
    [getThreadAnchor, t]
  );

  const getCommentsForThread = useCallback(
    (threadId: string): TIssueComment[] => {
      const ids = getCommentsByIssueId(issueId) ?? [];
      return ids
        .map((id) => commentMap[id])
        .filter((comment): comment is TIssueComment =>
          Boolean(comment?.anchor && comment.anchor.thread_id === threadId)
        );
    },
    [commentMap, getCommentsByIssueId, issueId]
  );

  const submitAnchoredComment = useCallback(
    async (data: Partial<Omit<TIssueComment, "anchor">>, anchor: TCreateCommentAnchor) => {
      const comment = await activityOperations.createComment({ ...data, anchor });
      if (!comment?.id) return comment;
      // Write the thread mark into the description so the quote is highlighted.
      // The current editor HTML is the source of truth; wrap the quoted range
      // so the mark ends up in the stored description.
      const currentHtml = getEditor()?.getDocument().html;
      if (currentHtml) {
        const markedHtml = wrapQuotedRange(
          currentHtml,
          anchor.quoted_text,
          anchor.thread_id,
          anchor.prefix,
          anchor.suffix
        );
        if (markedHtml && markedHtml !== currentHtml) {
          try {
            const saved = await issueCommentService.updateDescriptionCommentMarks(
              workspaceSlug,
              projectId,
              issueId,
              markedHtml
            );
            // Reflect the highlighted HTML in the editor without emitting an update
            // (the mark endpoint has already persisted it).
            getEditor()?.setEditorValue(saved.description_html, false);
          } catch (error) {
            console.error("Failed to apply the comment highlight:", error);
          }
        }
      }
      setPendingQuote(null);
      return comment;
    },
    [activityOperations, issueCommentService, issueId, projectId, workspaceSlug]
  );

  const selectionActions: TEditorSelectionActions = useMemo(
    () =>
      enabled
        ? {
            commentLabel: t("issue.comments.thread.actions.comment"),
            copyLinkLabel: t("issue.comments.thread.actions.copy_link"),
            onCommentSelection: ({ text, prefix, suffix }) => startCommentOnQuote({ text, prefix, suffix }),
            onCopyLinkSelection: ({ text }) => {
              const threadId = getEditor()?.getCommentThreadAtSelection();
              if (threadId) {
                copyThreadLink(threadId);
              } else if (text.trim()) {
                // No thread under the selection yet: copy the plain item link.
                const link = getThreadAnchor("")?.replace(/#.*$/, "");
                if (link)
                  copyUrlToClipboard(link).then(() =>
                    setToast({
                      title: t("common.success"),
                      type: "success",
                      message: t("issue.comments.copy_link.success"),
                    })
                  );
              }
            },
            onCommentThreadClick: (threadId) => openThread(threadId),
          }
        : {},
    [enabled, t, startCommentOnQuote, copyThreadLink, getThreadAnchor, openThread]
  );

  const value = useMemo<TCommentThreadsContext>(
    () => ({
      pendingQuote,
      startCommentOnQuote,
      clearPendingQuote,
      activeThreadId,
      openThread,
      closeThread,
      revealThread,
      copyThreadLink,
      getCommentsForThread,
      submitAnchoredComment,
      selectionActions,
      setEditorRef,
    }),
    [
      pendingQuote,
      startCommentOnQuote,
      clearPendingQuote,
      activeThreadId,
      openThread,
      closeThread,
      revealThread,
      copyThreadLink,
      getCommentsForThread,
      submitAnchoredComment,
      selectionActions,
      setEditorRef,
    ]
  );

  return <CommentThreadsContext.Provider value={value}>{children}</CommentThreadsContext.Provider>;
});

/** Generate a thread id on the client so the mark and the anchor share it. */
function generateThreadId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  // Fallback for older browsers; RFC 4122 v4 shape so the server UUIDField accepts it.
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

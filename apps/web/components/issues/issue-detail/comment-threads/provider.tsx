/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { setToast } from "@plane/blocks/toast";
import type { EditorRefApi, TEditorSelectionActions } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type {
  TCommentsOperations,
  TCommentAnchorTarget,
  TCreateCommentAnchor,
  TIssueComment,
  TIssueCommentAnchor,
} from "@plane/types";
import { copyUrlToClipboard, generateWorkItemLink } from "@plane/utils";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
// services
import { IssueCommentService } from "@/services/issue";
// local imports
import { wrapQuotedRange, quotedTextPresent, targetPresent } from "./wrap-quote";

/** A quote the reader selected and is about to comment on. */
export type TPendingCommentQuote = {
  threadId: string;
  text: string;
  prefix: string;
  suffix: string;
  /** The card/row/field id the anchor points at, when the selection was on a block. */
  target?: TCommentAnchorTarget;
};

/** How a thread shows up in the thread list. */
export type TCommentThreadSummary = {
  threadId: string;
  /** The quoted range; empty string when the anchor was lost entirely. */
  quotedText: string;
  /** The stable card/row/field id the thread points at, when on a data block. */
  target?: TCommentAnchorTarget;
  /** The enclosing template section id, when the thread sits inside one. */
  sectionId?: string;
  /** Author of the thread's first comment (used for the "mine" filter). */
  authorId: string;
  commentCount: number;
  resolved: boolean;
  /** True when the quoted text (or the target id) can no longer be found. */
  orphaned: boolean;
};

/** Thread-list filters shown in the thread panel. */
export type TCommentThreadFilter = "all" | "open" | "mine" | "resolved";

type TCommentThreadsContext = {
  /** The quotes awaiting a comment — one highlight (and one chip) each. */
  pendingQuotes: TPendingCommentQuote[];
  /** Add a quote to the pending list; opens the composer with a chip per quote. */
  startCommentOnQuote: (quote: Omit<TPendingCommentQuote, "threadId">) => void;
  /** Dismiss one pending quote (a chip's close button), dropping its highlight. */
  removePendingQuote: (threadId: string) => void;
  /** Dismiss every pending quote (and every not-yet-committed highlight). */
  clearPendingQuotes: () => void;
  /** The thread open in the side panel / bottom sheet, or null. */
  activeThreadId: string | null;
  /** Whether the thread panel (list or detail) is shown. */
  isPanelOpen: boolean;
  /** Open a thread in the panel. */
  openThread: (threadId: string) => void;
  /** Open the panel showing the thread list (no thread active). */
  openThreads: () => void;
  /** Close the thread panel. */
  closeThread: () => void;
  /** Scroll to a thread's highlight and flash it. */
  revealThread: (threadId: string) => void;
  /** Copy a deep link that opens the item scrolled to the thread's highlight. */
  copyThreadLink: (threadId: string) => void;
  /** Comments belonging to a thread (usually one, until replies are added). */
  getCommentsForThread: (threadId: string) => TIssueComment[];
  /** All threads in the work item, newest first, with their resolved/orphan state. */
  getThreads: () => TCommentThreadSummary[];
  /** Open (unresolved) thread count per template section id. */
  getOpenCountBySection: () => Map<string, number>;
  /** Open (unresolved) thread count per data block id. */
  getOpenCountByBlock: () => Map<string, number>;
  /** Whether a thread has been resolved. */
  isThreadResolved: (threadId: string) => boolean;
  /** Whether a thread's quoted text can no longer be found in the description. */
  isThreadOrphaned: (threadId: string) => boolean;
  /** Resolve a thread (drops its highlight). */
  resolveThread: (threadId: string) => Promise<void>;
  /** Reopen a resolved thread (restores its highlight). */
  reopenThread: (threadId: string) => Promise<void>;
  /**
   * Persist an anchored comment: create one comment with all its anchors and
   * write the thread marks into the description so each quote is highlighted.
   */
  submitAnchoredComment: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    anchors: TCreateCommentAnchor[]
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
  const [pendingQuotes, setPendingQuotes] = useState<TPendingCommentQuote[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [isPanelOpen, setIsPanelOpen] = useState(false);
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
      setIsPanelOpen(true);
    }
  }, []);

  const openThread = useCallback((threadId: string) => {
    if (!threadId) return;
    setActiveThreadId(threadId);
    setIsPanelOpen(true);
  }, []);

  /** Open the thread list (no specific thread active). */
  const openThreads = useCallback(() => {
    setActiveThreadId(null);
    setIsPanelOpen(true);
  }, []);

  const closeThread = useCallback(() => {
    setActiveThreadId(null);
    setIsPanelOpen(false);
  }, []);

  const startCommentOnQuote = useCallback((quote: Omit<TPendingCommentQuote, "threadId">) => {
    const threadId = generateThreadId();
    // Highlight the range in the document right away so it is obvious which text
    // was added to the comment box. The mark is visual only at this point: it is
    // tagged to skip the debounced body save and committed by the submit path.
    // A structural (data-block) target is skipped here because its whole card /
    // row / field is highlighted on submit instead of only the selected text.
    if (!quote.target) getEditor()?.setCommentThreadOnSelection(threadId);
    // Each selection is a distinct quote with its own mark; the second selection
    // must not replace the first.
    setPendingQuotes((current) => [...current, { threadId, ...quote }]);
    setActiveThreadId(null);
    setIsPanelOpen(false);
  }, []);

  const removePendingQuote = useCallback((threadId: string) => {
    // Dropping one pending quote also drops its (not yet committed) highlight.
    setPendingQuotes((current) => {
      const removed = current.find((quote) => quote.threadId === threadId);
      if (removed) getEditor()?.removeCommentThread(removed.threadId);
      return current.filter((quote) => quote.threadId !== threadId);
    });
  }, []);

  const clearPendingQuotes = useCallback(() => {
    // Dropping every pending quote also drops its (not yet committed) highlight.
    setPendingQuotes((current) => {
      for (const quote of current) getEditor()?.removeCommentThread(quote.threadId);
      return [];
    });
  }, []);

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
          Boolean(comment?.anchors?.some((anchor) => anchor.thread_id === threadId))
        );
    },
    [commentMap, getCommentsByIssueId, issueId]
  );

  /** Whether a thread is resolved, read from the anchor that names it. */
  const isThreadResolved = useCallback(
    (threadId: string): boolean => {
      const comments = getCommentsForThread(threadId);
      return comments.some((comment) =>
        comment.anchors.some((anchor) => anchor.thread_id === threadId && Boolean(anchor.resolved_at))
      );
    },
    [getCommentsForThread]
  );

  /** The rendered location of every thread, read fresh from the live document. */
  const getThreadLocations = useCallback(() => getEditor()?.getCommentThreadLocations() ?? [], []);

  /**
   * Whether a thread's quoted text can no longer be found in the current
   * description. A thread whose mark was lost but whose text still matches is not
   * orphaned (the quote can be re-found); one whose text was changed/deleted is.
   */
  const isThreadOrphaned = useCallback(
    (threadId: string): boolean => {
      // The anchor that names the thread, from whichever comment carries it.
      const anchor = getCommentsForThread(threadId)
        .flatMap((comment) => comment.anchors)
        .find((entry) => entry.thread_id === threadId);
      if (!anchor) return false;
      const quotedText = anchor.quoted_text ?? "";
      if (!quotedText) return false;
      const editorDoc = getEditor();
      const text = editorDoc?.getDocumentText() ?? issueDetails?.description_html ?? "";
      // An id-anchored thread is orphaned exactly when its card/row/field id is
      // gone (regenerated away), not when its text merely changed.
      const target = anchor.target;
      if (target) return !targetPresent(text, target);
      return !quotedTextPresent(text, quotedText);
    },
    [getCommentsForThread, issueDetails?.description_html]
  );

  /** Group every anchor into its thread, newest activity first. */
  const getThreads = useCallback((): TCommentThreadSummary[] => {
    const ids = getCommentsByIssueId(issueId) ?? [];
    // A comment may carry several anchors (one thread per anchor), so group each
    // (comment, anchor) pair by the anchor's thread id.
    const byThread = new Map<string, Array<{ comment: TIssueComment; anchor: TIssueCommentAnchor }>>();
    for (const id of ids) {
      const comment = commentMap[id];
      for (const anchor of comment?.anchors ?? []) {
        const threadId = anchor.thread_id;
        if (!threadId) continue;
        const list = byThread.get(threadId) ?? [];
        list.push({ comment, anchor });
        byThread.set(threadId, list);
      }
    }

    const documentText = getEditor()?.getDocumentText() ?? issueDetails?.description_html ?? "";
    const summaries = Array.from(byThread.entries()).map(([threadId, entries]) => {
      // The thread's first (root) comment is its entry with the earliest `created_at`.
      const root = entries.reduce((oldest, entry) =>
        new Date(entry.comment.created_at).getTime() < new Date(oldest.comment.created_at).getTime() ? entry : oldest
      );
      const rootAnchor = root.anchor;
      const target = rootAnchor.target ?? undefined;
      const orphaned = target
        ? !targetPresent(documentText, target)
        : !quotedTextPresent(documentText, rootAnchor.quoted_text ?? "");
      const location = getThreadLocations().find((entry) => entry.threadId === threadId);
      return {
        threadId,
        quotedText: rootAnchor.quoted_text ?? "",
        target,
        sectionId: location?.sectionId,
        authorId: root.comment.actor ?? "",
        commentCount: entries.length,
        resolved: entries.some((entry) => Boolean(entry.anchor.resolved_at)),
        orphaned,
      };
    });

    // Newest activity first: order threads by their most recent comment.
    const newest = new Map<string, number>();
    for (const [threadId, entries] of byThread) {
      for (const { comment } of entries) {
        const time = new Date(comment.created_at).getTime();
        if (!(threadId in newest) || time > (newest.get(threadId) ?? 0)) newest.set(threadId, time);
      }
    }
    return summaries.reduce<TCommentThreadSummary[]>((acc, summary) => {
      const time = newest.get(summary.threadId) ?? 0;
      const insertAt = acc.findIndex((s) => (newest.get(s.threadId) ?? 0) < time);
      if (insertAt === -1) acc.push(summary);
      else acc.splice(insertAt, 0, summary);
      return acc;
    }, []);
  }, [commentMap, getCommentsByIssueId, issueId, issueDetails?.description_html, getThreadLocations]);

  const resolveThread = useCallback(
    async (threadId: string) => {
      await activityOperations.setThreadResolved(threadId, true);
    },
    [activityOperations]
  );

  /** Open (unresolved) thread count per template section. */
  const getOpenCountBySection = useCallback((): Map<string, number> => {
    const resolved = new Set(
      getThreads()
        .filter((summary) => summary.resolved)
        .map((summary) => summary.threadId)
    );
    const counts = new Map<string, number>();
    for (const location of getThreadLocations()) {
      if (!location.sectionId || resolved.has(location.threadId)) continue;
      counts.set(location.sectionId, (counts.get(location.sectionId) ?? 0) + 1);
    }
    return counts;
  }, [getThreadLocations, getThreads]);

  /** Open (unresolved) thread count per data block. */
  const getOpenCountByBlock = useCallback((): Map<string, number> => {
    const resolved = new Set(
      getThreads()
        .filter((summary) => summary.resolved)
        .map((summary) => summary.threadId)
    );
    const counts = new Map<string, number>();
    for (const location of getThreadLocations()) {
      if (!location.blockId || resolved.has(location.threadId)) continue;
      counts.set(location.blockId, (counts.get(location.blockId) ?? 0) + 1);
    }
    return counts;
  }, [getThreadLocations, getThreads]);

  const reopenThread = useCallback(
    async (threadId: string) => {
      await activityOperations.setThreadResolved(threadId, false);
    },
    [activityOperations]
  );

  // Keep the editor's resolved styling in sync as comments load or change.
  const resolvedThreadIds = useMemo(() => {
    const ids = new Set<string>();
    for (const id of getCommentsByIssueId(issueId) ?? []) {
      const comment = commentMap[id];
      for (const anchor of comment?.anchors ?? []) {
        if (anchor.thread_id && anchor.resolved_at) ids.add(anchor.thread_id);
      }
    }
    return Array.from(ids);
  }, [commentMap, getCommentsByIssueId, issueId]);

  useEffect(() => {
    getEditor()?.setResolvedCommentThreads(resolvedThreadIds);
  }, [resolvedThreadIds, issueDetails?.description_html]);

  const submitAnchoredComment = useCallback(
    async (data: Partial<Omit<TIssueComment, "anchors">>, anchors: TCreateCommentAnchor[]) => {
      const comment = await activityOperations.createComment({ ...data, anchors });
      if (!comment?.id) return comment;
      // Write the thread marks into the description so each quote is highlighted.
      // The current editor HTML is the source of truth; wrap any quoted range
      // whose mark was not already applied at selection time (a structural
      // data-block target) so every mark ends up in the stored description.
      // Ranges already carrying their mark are persisted as-is (never wrapped twice).
      const currentHtml = getEditor()?.getDocument().html;
      if (currentHtml) {
        let markedHtml = currentHtml;
        for (const anchor of anchors) {
          const alreadyMarked = getEditor()?.hasCommentThread(anchor.thread_id) ?? false;
          if (alreadyMarked) continue;
          const wrapped = wrapQuotedRange(
            markedHtml,
            anchor.quoted_text,
            anchor.thread_id,
            anchor.prefix,
            anchor.suffix,
            anchor.target
          );
          if (wrapped && wrapped !== markedHtml) markedHtml = wrapped;
        }
        if (markedHtml !== currentHtml) {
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
      setPendingQuotes([]);
      return comment;
    },
    [activityOperations, issueCommentService, issueId, projectId, workspaceSlug]
  );

  const selectionActions: TEditorSelectionActions = useMemo(
    () =>
      enabled
        ? {
            commentLabel: t("issue.comments.thread.actions.comment"),
            onCommentSelection: ({ text, prefix, suffix, target }) =>
              startCommentOnQuote({ text, prefix, suffix, target }),
            onCommentThreadClick: (threadId) => openThread(threadId),
          }
        : {},
    [enabled, t, startCommentOnQuote, openThread]
  );

  const value = useMemo<TCommentThreadsContext>(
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
      getOpenCountBySection,
      getOpenCountByBlock,
      isThreadResolved,
      isThreadOrphaned,
      resolveThread,
      reopenThread,
      submitAnchoredComment,
      selectionActions,
      setEditorRef,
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
      getOpenCountBySection,
      getOpenCountByBlock,
      isThreadResolved,
      isThreadOrphaned,
      resolveThread,
      reopenThread,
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

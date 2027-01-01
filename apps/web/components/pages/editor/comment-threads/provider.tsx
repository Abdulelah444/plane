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
import type {
  TCommentTargetKind,
  TIssueComment,
  TPageComment,
  TPageCommentAnchor,
  TThreadCopilotCard,
  TThreadCopilotRun,
} from "@plane/types";
// hooks
import { usePageCommentStore } from "@/store/page-comments";
// services
import { IssueCommentService } from "@/services/issue";
import { PageCommentService } from "@/services/page";
// local imports
import type { TCommentThreadSummary } from "@/components/issues/issue-detail/comment-threads/provider";
import { PageCommentGutterCard } from "./gutter-card";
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

/** What a thread is anchored to: a quoted range or a caret spot. */
export type TPageThreadKind = "range" | "spot";

/** A thread as the unified stream lists it. */
export type TPageThreadSummary = TCommentThreadSummary & {
  kind: TPageThreadKind;
  /** Server timestamp of the thread's newest activity (its last comment). */
  lastActivityAt?: string;
  /** Every actor who commented in this thread (for the "Mine" filter). */
  participantIds?: string[];
};

/** The anchor shape the create endpoint (and the live mark request) accept. */
export type TPageCommentAnchorInput = {
  thread_id: string;
  kind?: "range" | "spot";
  quoted_text?: string;
  prefix?: string;
  suffix?: string;
};

/** Where a new comment goes: a quoted range, or a spot inserted at the caret. */
export type TPageCommentTarget =
  | { kind: "range"; threadId?: string; quotedText: string; prefix?: string; suffix?: string }
  | { kind: "spot"; threadId: string; prefix: string; suffix: string };

export type TPageCommentThreadsContext = {
  pendingQuotes: TPagePendingQuote[];
  /** A spot inserted at the caret, waiting for its first comment. */
  pendingSpot: TPageCommentTarget | null;
  startCommentOnQuote: (quote: Omit<TPagePendingQuote, "threadId">) => void;
  removePendingQuote: (threadId: string) => void;
  clearPendingQuotes: () => void;
  /** Whether a thread id is an un-posted draft (a draft card in the margin). */
  isDraftThread: (threadId: string) => boolean;
  /** Drop a draft and remove its mark from the page body. */
  cancelDraft: (threadId: string) => void;
  /** Threads marked unread from the "..." menu (cleared once opened). */
  unreadThreadIds: string[];
  isThreadUnread: (threadId: string) => boolean;
  markThreadUnread: (threadId: string) => void;
  /** Delete a whole thread (its starter and page admins only). */
  deleteThread: (threadId: string) => Promise<void>;
  activeThreadId: string | null;
  /** The thread whose card is expanded in the margin gutter. */
  expandedThreadId: string | null;
  /**
   * When set, the reply composer of this thread must take focus as soon as it
   * mounts (after a dedup "Comment" opened an existing thread). Cleared on use.
   */
  focusReplyThreadId: string | null;
  /** Whether a reply-focus is pending for the given thread (reads a ref: safe in effects). */
  isReplyFocusPending: (threadId: string | null) => boolean;
  /** Collapse the expanded card without closing the thread. */
  collapseThreadCard: () => void;
  /** Whether the margin gutter (cards or markers) is shown; highlights stay when hidden. */
  isGutterVisible: boolean;
  setGutterVisible: (visible: boolean) => void;
  toggleGutter: () => void;
  isPanelOpen: boolean;
  /** The thread hovered in the body or margin; the pane follows it when one is open. */
  hoveredThreadId: string | null;
  /** The hover popover's anchor: the thread under the pointer, its rect and any overlapping threads. */
  hoverDetail: { threadId: string; rect: DOMRect; threadIds: string[] } | null;
  /** Cancel the pending hover clear (the pointer moved into the popover). */
  cancelHoverDetailClear: () => void;
  /** ProseMirror position of each anchored thread's first mark or spot, for document-order sorting. */
  getAnchorPositions: () => Record<string, number>;
  /** Mark a thread as hovered (mirrors its highlight in the body and margin). */
  hoverThread: (threadId: string | null) => void;
  openThread: (threadId: string) => void;
  openThreads: () => void;
  closeThread: () => void;
  revealThread: (threadId: string) => void;
  /** Move focus to the next (`1`) or previous (`-1`) anchored thread in document order. */
  focusAdjacentThread: (delta: 1 | -1) => void;
  copyThreadLink: (threadId: string) => void;
  getCommentsForThread: (threadId: string) => TPageComment[];
  getThreads: () => TPageThreadSummary[];
  /** Number of unresolved (open) threads on this page. */
  getOpenThreadCount: () => number;
  isThreadResolved: (threadId: string) => boolean;
  isThreadOrphaned: (threadId: string) => boolean;
  resolveThread: (threadId: string) => Promise<void>;
  reopenThread: (threadId: string) => Promise<void>;
  /**
   * The one way to post a page comment: start an anchored range/spot thread or
   * reply to an existing thread (`threadId`, no target). A new anchored comment
   * also asks the live server to place its mark in the page body; the highlight
   * arrives through the collaboration connection, so it is visible a moment
   * later rather than immediately.
   */
  submitComment: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    options?: { target?: TPageCommentTarget; threadId?: string }
  ) => Promise<TPageComment | undefined>;
  /**
   * The caret "New comment": insert a comment spot at the caret (when the
   * editor is live), open the panel and return the new spot thread. Without an
   * editor the panel opens on the pending composer with a spot target.
   */
  startCommentAtCaret: () => void;
  /** Insert a spot at the caret and return its thread id + context (null off a caret). */
  newCommentAtCaret: () => { threadId: string; prefix: string; suffix: string } | null;
  /** Edit one comment's body (its author, the page owner or an admin). */
  updateComment: (commentId: string, commentHtml: string) => Promise<void>;
  /** Delete one comment (its author, the page owner or an admin). */
  destroyComment: (commentId: string) => Promise<void>;
  /** Whether this document's comments support emoji reactions (pages only). */
  supportsCommentReactions: boolean;
  /** Toggle the current user's reaction on a comment (`reaction` is the emoji code string). */
  reactToComment: (commentId: string, reaction: string, currentUserId: string) => Promise<void>;
  selectionActions: TEditorSelectionActions;
  setEditorRef: (ref: React.RefObject<EditorRefApi | null>) => void;
  /** Render one thread's margin card for this page (the editor passes it to the gutter). */
  renderCommentCard: (threadId: string) => React.ReactNode;
  /** Whether the panel always renders as a bottom sheet (and the gutter as markers): the peek view. */
  isSheet: boolean;
  /** The Copilot replies (and their approval cards) in this document's threads. */
  getCopilotRunsForThread: (threadId: string) => TThreadCopilotRun[];
  /** Decide one in-thread Copilot approval card. Resolves true when the server accepted it. */
  decideThreadCard: (
    proposalId: string,
    outcome: Extract<TThreadCopilotCard["status"], "approved" | "rejected" | "skipped">,
    note?: string
  ) => Promise<boolean>;
  /** Re-read the Copilot runs (e.g. after a fresh mention). */
  refreshCopilotRuns: () => Promise<void>;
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
  /** The page id, or the work item id when `kind="issue"`. */
  pageId: string;
  /** Whether the target is a page body or a work item description (default page). */
  kind?: TCommentTargetKind;
  /** Compact host (the peek view): margin markers and a bottom sheet, never cards. */
  compact?: boolean;
  enabled?: boolean;
  children: React.ReactNode;
};

export const PageCommentThreadsProvider = observer(function PageCommentThreadsProvider(props: Props) {
  const { workspaceSlug, projectId, pageId, kind = "page", compact = false, enabled = true, children } = props;
  // state
  const [pendingQuotes, setPendingQuotes] = useState<TPagePendingQuote[]>([]);
  const [pendingSpot, setPendingSpot] = useState<TPageCommentTarget | null>(null);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [expandedThreadId, setExpandedThreadId] = useState<string | null>(null);
  const [focusReplyThreadId, setFocusReplyThreadId] = useState<string | null>(null);
  const collapseThreadCard = useCallback(() => setExpandedThreadId(null), []);
  const [isGutterVisible, setGutterVisible] = useState(true);
  const [isPanelOpen, setIsPanelOpen] = useState(false);
  const [hoveredThreadId, setHoveredThreadId] = useState<string | null>(null);
  const [hoverDetail, setHoverDetail] = useState<{
    threadId: string;
    rect: DOMRect;
    threadIds: string[];
  } | null>(null);
  const [unreadThreadIds, setUnreadThreadIds] = useState<string[]>([]);
  const [copilotRuns, setCopilotRuns] = useState<TThreadCopilotRun[]>([]);
  // Bumped when the set of anchored threads in the live document changes, so
  // orphan state (a thread whose mark/spot is no longer in the body) follows edits.
  const [docVersion, setDocVersion] = useState(0);
  // refs
  const editorRefHolder = useRef<React.RefObject<EditorRefApi | null> | null>(null);
  // Draft ids, readable from callbacks defined above the draft state helpers.
  const draftIdsRef = useRef<string[]>([]);
  // Threads whose anchor re-placement has already been attempted this session.
  const replaceAttemptedRef = useRef<Set<string>>(new Set());
  const replaceInFlightRef = useRef(false);
  const presentThreadsRef = useRef<string>("");
  // Mark/spot thread ids already removed this session for having no comment.
  const orphanStripAttemptedRef = useRef<Set<string>>(new Set());
  // Reply-focus request readable synchronously (the panel's focus effect runs
  // before a batched state update commits, so it must read the ref, not state).
  const focusReplyThreadIdRef = useRef<string | null>(null);
  const requestReplyFocus = useCallback((threadId: string | null) => {
    focusReplyThreadIdRef.current = threadId;
    setFocusReplyThreadId(threadId);
  }, []);
  const isReplyFocusPending = useCallback((threadId: string | null): boolean => {
    return Boolean(threadId) && focusReplyThreadIdRef.current === threadId;
  }, []);
  // hooks
  const { t } = useTranslation();
  const commentStore = usePageCommentStore();
  const issueCommentService = useMemo(() => new IssueCommentService(), []);
  const pageCommentService = useMemo(() => new PageCommentService(), []);

  draftIdsRef.current = [
    ...pendingQuotes.map((quote) => quote.threadId),
    ...(pendingSpot?.threadId ? [pendingSpot.threadId] : []),
  ];

  // Tell floating surfaces (the Copilot launcher) when a docked side panel
  // opens/closes, so they can move clear — without watching the whole DOM.
  useEffect(() => {
    window.dispatchEvent(new CustomEvent("plane:side-panel-change"));
  }, [isPanelOpen, compact]);

  // Load the page's comments once per page.
  useEffect(() => {
    if (!commentStore) return;
    commentStore.fetchComments(workspaceSlug, projectId, pageId).catch((error) => {
      console.error("Failed to load page comments:", error);
    });
    return () => commentStore.clear();
  }, [commentStore, workspaceSlug, projectId, pageId]);

  // A draft is a local (in-memory) decoration, never written to the document, so
  // reload, crash or leaving the page needs no cleanup.

  // The Copilot replies and their approval cards in this document's threads.
  const refreshCopilotRuns = useCallback(async () => {
    try {
      const runs = await pageCommentService.fetchThreadCopilotRuns(workspaceSlug, projectId, pageId, kind);
      setCopilotRuns(runs);
    } catch {
      // A missing or failed runs list never breaks the thread UI.
    }
  }, [pageCommentService, workspaceSlug, projectId, pageId, kind]);

  useEffect(() => {
    void refreshCopilotRuns();
  }, [refreshCopilotRuns]);

  // While the Copilot is thinking (or a fresh mention has just been posted),
  // poll the runs and the comments so its thinking row and reply appear on
  // their own. Polling stops the moment nothing is thinking.
  const hasThinkingRun = copilotRuns.some((run) => run.status === "thinking");
  useEffect(() => {
    if (!commentStore) return;
    if (!hasThinkingRun) return;
    const timer = window.setInterval(() => {
      void refreshCopilotRuns();
      commentStore.fetchComments(workspaceSlug, projectId, pageId).catch(() => {});
    }, 1500);
    return () => window.clearInterval(timer);
  }, [hasThinkingRun, commentStore, refreshCopilotRuns, workspaceSlug, projectId, pageId]);

  // A comment just posted may carry an @copilot mention: the reply task runs
  // in the background and can finish before the first refresh, so poll the
  // runs and the comments for a short window until the bot's reply lands in
  // the thread (then the thinking-run poll keeps it fresh while it thinks).
  const commentCount = commentStore?.getComments().length ?? 0;
  useEffect(() => {
    if (!commentStore || commentCount === 0) return;
    let ticks = 0;
    const timer = window.setInterval(() => {
      void refreshCopilotRuns();
      commentStore.fetchComments(workspaceSlug, projectId, pageId).catch(() => {});
      ticks += 1;
      const answered = commentStore.getComments().some((comment) => comment.actor_detail?.is_bot);
      if (answered || ticks >= 8) window.clearInterval(timer);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [commentCount, commentStore, refreshCopilotRuns, workspaceSlug, projectId, pageId]);

  const getCopilotRunsForThread = useCallback(
    (threadId: string): TThreadCopilotRun[] => copilotRuns.filter((run) => run.thread_id === threadId),
    [copilotRuns]
  );

  const decideThreadCard = useCallback(
    async (
      proposalId: string,
      outcome: Extract<TThreadCopilotCard["status"], "approved" | "rejected" | "skipped">,
      note?: string
    ): Promise<boolean> => {
      try {
        await pageCommentService.decideThreadCopilotCard(
          workspaceSlug,
          projectId,
          pageId,
          kind,
          proposalId,
          outcome,
          note
        );
      } catch {
        return false;
      }
      await refreshCopilotRuns();
      if (outcome === "approved") {
        // The write may have changed the document behind the page.
        if (commentStore) await commentStore.fetchComments(workspaceSlug, projectId, pageId).catch(() => {});
        window.dispatchEvent(new CustomEvent("plane:copilot-refresh", { detail: { workspaceSlug } }));
      }
      return true;
    },
    [pageCommentService, refreshCopilotRuns, workspaceSlug, projectId, pageId, kind, commentStore]
  );

  // Seed the unread threads from the notification system (pages only; a work
  // item description has no page notification surface).
  useEffect(() => {
    if (kind !== "page") return;
    pageCommentService
      .fetchUnreadThreads(workspaceSlug, projectId, pageId)
      .then(({ thread_ids }) => setUnreadThreadIds(thread_ids))
      .catch(() => {});
  }, [pageCommentService, workspaceSlug, projectId, pageId, kind]);

  const setEditorRef = useCallback((ref: React.RefObject<EditorRefApi | null>) => {
    editorRefHolder.current = ref;
  }, []);

  const getEditor = () => editorRefHolder.current?.current ?? null;

  const markThreadRead = useCallback(
    (threadId: string) => {
      setUnreadThreadIds((current) => (current.includes(threadId) ? current.filter((id) => id !== threadId) : current));
      if (kind === "page") {
        pageCommentService.markThreadsRead(workspaceSlug, projectId, pageId, threadId).catch(() => {});
      }
    },
    [pageCommentService, workspaceSlug, projectId, pageId, kind]
  );

  const revealThread = useCallback(
    (threadId: string) => {
      if (!threadId) return;
      setActiveThreadId(threadId);
      setExpandedThreadId(threadId);
      setIsPanelOpen(true);
      markThreadRead(threadId);
      getEditor()?.revealCommentThread(threadId);
    },
    [markThreadRead]
  );

  const hoverThread = useCallback((threadId: string | null) => {
    setHoveredThreadId(threadId);
  }, []);

  // The popover opens on a hovered highlight. When the pointer leaves the
  // highlight to travel into the popover, the editor reports null first; keep
  // the popover open briefly so the pointer can reach it (the popover cancels
  // the clear on mouseenter).
  const hoverDetailClearTimerRef = useRef<number | null>(null);
  const setHoverDetailFromEditor = useCallback(
    (detail: { threadId: string; rect: DOMRect; threadIds: string[] } | null) => {
      if (hoverDetailClearTimerRef.current !== null) {
        window.clearTimeout(hoverDetailClearTimerRef.current);
        hoverDetailClearTimerRef.current = null;
      }
      if (detail) {
        setHoverDetail(detail);
        return;
      }
      hoverDetailClearTimerRef.current = window.setTimeout(() => {
        hoverDetailClearTimerRef.current = null;
        setHoverDetail(null);
      }, 220);
    },
    []
  );
  const cancelHoverDetailClear = useCallback(() => {
    if (hoverDetailClearTimerRef.current !== null) {
      window.clearTimeout(hoverDetailClearTimerRef.current);
      hoverDetailClearTimerRef.current = null;
    }
  }, []);

  const openThread = useCallback(
    (threadId: string) => {
      if (!threadId) return;
      if (draftIdsRef.current.includes(threadId)) {
        // A draft has no posted comments yet: open the panel on its composer.
        setActiveThreadId(null);
        setExpandedThreadId(threadId);
        setIsPanelOpen(true);
        return;
      }
      setActiveThreadId(threadId);
      setExpandedThreadId(threadId);
      setIsPanelOpen(true);
      markThreadRead(threadId);
    },
    [markThreadRead]
  );

  const markThreadUnread = useCallback((threadId: string) => {
    if (!threadId) return;
    setUnreadThreadIds((current) => (current.includes(threadId) ? current : [...current, threadId]));
    setActiveThreadId((current) => (current === threadId ? null : current));
    setExpandedThreadId((current) => (current === threadId ? null : current));
    setIsPanelOpen(false);
  }, []);

  const isThreadUnread = useCallback((threadId: string) => unreadThreadIds.includes(threadId), [unreadThreadIds]);

  // Deep link: `?thread=<id>` opens the panel on that thread and reveals it.
  // Every thread is anchored to a highlight or spot in the document, which is
  // revealed once the editor is ready.
  const searchParams = useSearchParams();
  const linkedThreadId = searchParams.get("thread");
  useEffect(() => {
    if (!linkedThreadId) return;
    setActiveThreadId(linkedThreadId);
    setExpandedThreadId(linkedThreadId);
    setIsPanelOpen(true);
    setUnreadThreadIds((current) => current.filter((id) => id !== linkedThreadId));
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
    requestReplyFocus(null);
    setIsPanelOpen(true);
  }, [requestReplyFocus]);

  const closeThread = useCallback(() => {
    setActiveThreadId(null);
    setExpandedThreadId(null);
    requestReplyFocus(null);
    setPendingSpot((current) => {
      if (current?.threadId) getEditor()?.removeDraftComment?.(current.threadId);
      return null;
    });
    // An unposted draft leaves nothing behind: drop its decoration with the panel.
    setPendingQuotes((current) => {
      for (const quote of current) getEditor()?.removeDraftComment?.(quote.threadId);
      return [];
    });
    setIsPanelOpen(false);
  }, [requestReplyFocus]);

  const toggleGutter = useCallback(() => setGutterVisible((visible) => !visible), []);

  // Ref for the latest panel-open state so `startCommentOnQuote` (stable, read by
  // the editor's selection bar) never closes over a stale `isPanelOpen`.
  const isPanelOpenRef = useRef(isPanelOpen);
  isPanelOpenRef.current = isPanelOpen;

  /** Start a fresh draft for a selected quote (marks the selection, opens the draft). */
  const beginDraft = useCallback(
    (quote: Omit<TPagePendingQuote, "threadId">) => {
      // Each selection is a distinct quote with its own thread id; a second
      // selection must not replace the first. The selection is marked right away
      // (a local draft decoration), so the gutter places a draft card at that line
      // with the composer focused; dropping the draft removes the decoration.
      const threadId = generateThreadId();
      const marked = getEditor()?.setDraftCommentOnSelection?.(threadId) ?? false;
      setPendingSpot(null);
      setPendingQuotes((current) => [...current, { threadId, ...quote }]);
      setActiveThreadId(null);
      requestReplyFocus(null);
      setExpandedThreadId(threadId);
      // A panel already open stays open and shows the new draft in its pending
      // composer; only a closed panel stays closed (the gutter shows the draft).
      if (marked && !isPanelOpenRef.current) {
        setIsPanelOpen(false);
      } else {
        setIsPanelOpen(true);
      }
    },
    [requestReplyFocus]
  );

  /** "Comment" on a selection: open the existing thread if it covers the range, else draft. */
  const startCommentOnQuote = useCallback(
    (quote: Omit<TPagePendingQuote, "threadId">) => {
      // A selection already inside an open thread's mark opens that thread (reply
      // box focused) rather than starting a second one. The match is by the actual
      // range in the document, so the same words appearing twice never collide.
      const existingId = getEditor()?.getCommentThreadAtSelection?.() ?? null;
      // A mark whose comments are all deleted (a thread removed since the live
      // doc was saved) is stale: it must not block a new draft on that range.
      const hasRealThread = existingId
        ? (commentStore?.getComments() ?? []).some(
            (comment) =>
              !comment.is_deleted &&
              (comment.thread_id === existingId || comment.anchors?.some((anchor) => anchor.thread_id === existingId))
          )
        : false;
      if (existingId && hasRealThread) {
        openThread(existingId);
        requestReplyFocus(existingId);
        return;
      }
      beginDraft(quote);
    },
    [beginDraft, openThread, commentStore, requestReplyFocus]
  );

  /** "Start a new thread here": always a fresh draft, even on a range that already has one. */
  const startNewThreadOnQuote = useCallback(
    (quote: Omit<TPagePendingQuote, "threadId">) => beginDraft(quote),
    [beginDraft]
  );

  /** Anchor a local spot draft at the caret; null when there is no live editor or caret. */
  const insertSpotAtCaret = useCallback(() => {
    const editor = getEditor();
    const insert = editor?.setDraftSpotAtCaret;
    if (!editor || !insert) return null;
    return insert(generateThreadId());
  }, []);

  const startCommentAtCaret = useCallback(() => {
    const spot = insertSpotAtCaret();
    setPendingQuotes([]);
    setActiveThreadId(null);
    if (spot) {
      // The spot glyph is a local decoration in the body, so the gutter shows a
      // draft card at that line with the composer focused.
      setPendingSpot({ kind: "spot", threadId: spot.threadId, prefix: spot.prefix, suffix: spot.suffix });
      setExpandedThreadId(spot.threadId);
      setIsPanelOpen(false);
    } else {
      // No live caret to anchor a spot at: fall back to the caret's text context
      // so the panel composer can still anchor the thread.
      const context = getEditor()?.getSelectionContext?.();
      setPendingSpot(
        context ? { kind: "spot", threadId: generateThreadId(), prefix: context.prefix, suffix: context.suffix } : null
      );
      setIsPanelOpen(true);
    }
  }, [insertSpotAtCaret]);

  const newCommentAtCaret = useCallback(() => insertSpotAtCaret(), [insertSpotAtCaret]);

  const removePendingQuote = useCallback((threadId: string) => {
    // Dropping a pending quote also drops its local draft decoration.
    getEditor()?.removeDraftComment?.(threadId);
    setPendingQuotes((current) => current.filter((quote) => quote.threadId !== threadId));
    setExpandedThreadId((current) => (current === threadId ? null : current));
  }, []);

  const clearPendingQuotes = useCallback(() => {
    setPendingQuotes((current) => {
      for (const quote of current) getEditor()?.removeDraftComment?.(quote.threadId);
      setExpandedThreadId((expanded) => (current.some((quote) => quote.threadId === expanded) ? null : expanded));
      return [];
    });
  }, []);

  const isDraftThread = useCallback(
    (threadId: string) =>
      pendingQuotes.some((quote) => quote.threadId === threadId) || pendingSpot?.threadId === threadId,
    [pendingQuotes, pendingSpot]
  );

  /** Drop a draft (Esc, empty post): remove the draft state and its local decoration. */
  const cancelDraft = useCallback((threadId: string) => {
    getEditor()?.removeDraftComment?.(threadId);
    setPendingQuotes((current) => current.filter((quote) => quote.threadId !== threadId));
    setPendingSpot((current) => (current && current.threadId === threadId ? null : current));
    setExpandedThreadId((current) => (current === threadId ? null : current));
    setActiveThreadId((current) => (current === threadId ? null : current));
  }, []);

  const getCommentsForThread = useCallback(
    (threadId: string): TPageComment[] =>
      (commentStore?.getComments() ?? []).filter(
        (comment) => comment.thread_id === threadId || comment.anchors?.some((anchor) => anchor.thread_id === threadId)
      ),
    [commentStore]
  );

  // A page body is collaborative: a thread is anchored only while its mark or
  // spot is in the live document. A thread whose text was deleted (or whose
  // section was regenerated away) still exists in the pane, marked orphaned —
  // never re-attached at the end of the document.
  const isThreadOrphaned = useCallback(
    (threadId: string): boolean => {
      // `docVersion` is read so this callback (and the threads derived from it)
      // re-evaluates whenever the live document's anchored-thread set changes.
      void docVersion;
      const editor = getEditor();
      if (!editor?.hasCommentThread) return false;
      try {
        return !editor.hasCommentThread(threadId);
      } catch {
        return false;
      }
    },
    [docVersion]
  );

  const getThreads = useCallback((): TPageThreadSummary[] => {
    const byThread = new Map<string, Array<{ comment: TPageComment; anchor?: TPageCommentAnchor }>>();
    // Comments come back in the store's fetch order (oldest first from the
    // server); keep it so a reply stays after the comment it answered.
    for (const comment of commentStore?.getComments() ?? []) {
      const anchors = comment.anchors ?? [];
      if (anchors.length > 0) {
        for (const anchor of anchors) {
          const threadId = anchor.thread_id;
          if (!threadId) continue;
          byThread.set(threadId, [...(byThread.get(threadId) ?? []), { comment, anchor }]);
        }
      } else if (comment.thread_id) {
        // A comment with no anchor in `anchors[]` (e.g. a reply carrying only
        // `thread_id`): grouped by its own id. Every thread is a range or a spot.
        byThread.set(comment.thread_id, [...(byThread.get(comment.thread_id) ?? []), { comment }]);
      }
    }
    return Array.from(byThread.entries()).map(([threadId, entries]) => {
      const root = entries[0];
      const anchor = entries.find((entry) => entry.anchor)?.anchor;
      const threadKind: TPageThreadKind = anchor && anchor.kind !== "spot" && anchor.quoted_text ? "range" : "spot";
      return {
        threadId,
        kind: threadKind,
        quotedText: threadKind === "range" ? (anchor?.quoted_text ?? "") : "",
        authorId: root?.comment?.actor ?? "",
        commentCount: entries.length,
        resolved: entries.some((entry) => Boolean(entry.anchor?.resolved_at ?? entry.comment.resolved_at)),
        orphaned: isThreadOrphaned(threadId),
        lastActivityAt: entries[entries.length - 1]?.comment?.created_at,
        participantIds: entries.map((entry) => entry.comment.actor),
      };
    });
  }, [commentStore, isThreadOrphaned]);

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
    // The module Page tab's badge reads the page key; a work item has no such badge.
    if (kind !== "page") return;
    void mutate(pageOpenThreadCountKey(workspaceSlug, projectId, pageId), openThreadCount, false);
  }, [workspaceSlug, projectId, pageId, openThreadCount, kind]);

  // Keep orphan state in step with the live document: when the set of anchored
  // threads changes (text deleted, section regenerated, a mark re-placed), the
  // pane re-renders and an un-anchored thread shows as orphaned.
  const refreshPresentThreads = useCallback(() => {
    const editor = getEditor();
    if (!editor?.getCommentThreadPositions) return;
    // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source
    const present = Object.keys(editor.getCommentThreadPositions()).sort().join("|");
    if (present === presentThreadsRef.current) return;
    presentThreadsRef.current = present;
    setDocVersion((version) => version + 1);
  }, []);

  // Try to re-place an anchor whose mark/spot was lost (the quoted text or
  // spot context may still be in the body). Each thread is attempted once per
  // session; if it cannot be placed, it stays in the pane only, marked orphaned.
  const tryReplaceAnchors = useCallback(async () => {
    if (replaceInFlightRef.current) return;
    const editor = getEditor();
    if (!editor?.hasCommentThread || !editor.emitRealTimeUpdate) return;
    const comments = commentStore?.getComments() ?? [];
    const pending = new Map<string, TPageCommentAnchor>();
    for (const comment of comments) {
      for (const anchor of comment.anchors ?? []) {
        const threadId = anchor.thread_id;
        if (!threadId || pending.has(threadId) || replaceAttemptedRef.current.has(threadId)) continue;
        if (editor.hasCommentThread(threadId)) continue;
        pending.set(threadId, anchor);
      }
    }
    if (pending.size === 0) return;
    replaceInFlightRef.current = true;
    try {
      const waits: Array<Promise<boolean>> = [];
      for (const [threadId, anchor] of pending) {
        replaceAttemptedRef.current.add(threadId);
        if (getEditor()?.hasCommentThread(threadId)) continue;
        const mark =
          anchor.kind === "spot"
            ? {
                thread_id: threadId,
                kind: "spot" as const,
                quoted_text: "",
                prefix: anchor.prefix ?? "",
                suffix: anchor.suffix ?? "",
              }
            : {
                thread_id: threadId,
                quoted_text: anchor.quoted_text ?? "",
                prefix: anchor.prefix ?? "",
                suffix: anchor.suffix ?? "",
              };
        const emit = getEditor()?.emitRealTimeUpdate as ((payload: string) => void) | undefined;
        if (!requestPageCommentMark(emit, mark)) continue;
        waits.push(waitForPageCommentMark(() => Boolean(getEditor()?.hasCommentThread(threadId)), 1500));
      }
      await Promise.all(waits);
    } finally {
      replaceInFlightRef.current = false;
      refreshPresentThreads();
      setDocVersion((version) => version + 1);
    }
  }, [commentStore, refreshPresentThreads]);

  // Self-healing: a mark or spot whose thread has no live comment at all is an
  // orphan left behind by a deleted thread (or a stale write). Remove it from
  // the live document so nothing is drawn for it; the SKIP_ON_CHANGE transaction
  // means the change only persists on the next real save, so it never races a
  // fresh comment. Runs once per comments/editor load.
  const stripOrphanMarks = useCallback(() => {
    const editor = getEditor();
    if (!editor?.getCommentThreadPositions || !editor.removeCommentThread) return;
    // Only run once the comments have loaded: stripping before the fetch lands
    // would remove every mark, mistaking an empty list for "no threads".
    if (commentStore?.loader === "fetch") return;
    const known = new Set<string>();
    for (const comment of commentStore?.getComments() ?? []) {
      if (comment.thread_id) known.add(comment.thread_id);
      for (const anchor of comment.anchors ?? []) {
        if (anchor.thread_id) known.add(anchor.thread_id);
      }
    }
    let stripped = false;
    for (const threadId of Object.keys(editor.getCommentThreadPositions() ?? {})) {
      if (!known.has(threadId) && !orphanStripAttemptedRef.current.has(threadId)) {
        orphanStripAttemptedRef.current.add(threadId);
        editor.removeCommentThread(threadId);
        stripped = true;
      }
    }
    return stripped;
  }, [commentStore]);

  // Subscribe to document changes once the editor is mounted, and run the
  // anchor re-placement + orphan-mark pass when comments load or the editor
  // arrives. Drafts are local decorations and never need re-placement or
  // stripping.
  const commentSignature = (commentStore?.getComments() ?? [])
    .map(
      (comment) => `${comment.thread_id ?? ""}:${(comment.anchors ?? []).map((anchor) => anchor.thread_id).join(",")}`
    )
    .join("|");
  // The fetch finishing is its own trigger: with no live comments the signature
  // stays "" so the orphan pass would otherwise never re-run after the load.
  const commentsLoaded = commentStore?.loader !== "fetch";
  useEffect(() => {
    let unsubscribe: (() => void) | undefined;
    let cancelled = false;
    let started = false;
    let settledAt = 0;
    const timer = window.setInterval(() => {
      const editor = getEditor();
      if (!editor?.hasCommentThread) return;
      if (cancelled) return;
      if (!started) {
        started = true;
        settledAt = Date.now();
        refreshPresentThreads();
        void tryReplaceAnchors();
      }
      // Strip stale marks every tick for a settling window. On the first tick
      // the live doc may not have registered the orphan marks as comment
      // threads yet (positions come up empty), so a one-shot pass would miss
      // them; re-stripping through the window lets a late-registering mark get
      // caught. `orphanStripAttemptedRef` stops an id being stripped more than
      // once, so repeats are safe.
      stripOrphanMarks();
      if (Date.now() - settledAt > 3500) {
        window.clearInterval(timer);
      }
      unsubscribe = editor.onStateChange?.(() => refreshPresentThreads());
    }, 250);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      unsubscribe?.();
    };
    // `docVersion` is deliberately not a dependency: the subscription lives as
    // long as the editor does, and the re-place pass is gated per thread.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [commentSignature, commentsLoaded, refreshPresentThreads, tryReplaceAnchors, stripOrphanMarks]);

  const getAnchorPositions = useCallback((): Record<string, number> => {
    const editor = getEditor();
    if (!editor) return {};
    try {
      return editor.getCommentThreadPositions?.() ?? {};
    } catch {
      return {};
    }
  }, []);

  /** Move focus to the next or previous anchored thread, in document order. */
  const focusAdjacentThread = useCallback(
    (delta: 1 | -1) => {
      const positions = getAnchorPositions();
      const threads = getThreads().filter((thread) => !thread.orphaned);
      if (threads.length === 0) return;
      // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source
      const ordered = [...threads].sort(
        (a, b) =>
          (positions[a.threadId] ?? Number.POSITIVE_INFINITY) - (positions[b.threadId] ?? Number.POSITIVE_INFINITY)
      );
      const currentId = activeThreadId ?? expandedThreadId;
      const index = ordered.findIndex((thread) => thread.threadId === currentId);
      const next = ordered[index === -1 ? 0 : (index + delta + ordered.length) % ordered.length];
      openThread(next.threadId);
      getEditor()?.revealCommentThread(next.threadId);
    },
    [getAnchorPositions, getThreads, activeThreadId, expandedThreadId, openThread]
  );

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
  // resolve/reopen reaches the editor's highlight styling immediately. Keyed by
  // the resolved ids themselves, so an unrelated re-render (a lock flipping
  // `editable`, which recreates the editor) does not re-run the highlight sync
  // against an editor whose view is not mounted.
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
  const resolvedThreadSignature = resolvedThreadIds.join("|");

  // Keep the editor's resolved styling in sync as comments load or change.
  useEffect(() => {
    getEditor()?.setResolvedCommentThreads(resolvedThreadIds);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolvedThreadSignature]);

  // Per-thread accessible labels ("Comment by Ada") for the marks and spots
  // in the body, and the bubble's label lookup; read from the comments store
  // so a rename or new comment updates them.
  const getThreadAuthorLabel = useCallback(
    (threadId: string): string | undefined => {
      const comments = commentStore?.getComments() ?? [];
      const root = comments.find(
        (comment) => comment.thread_id === threadId || comment.anchors?.some((anchor) => anchor.thread_id === threadId)
      );
      const name = root?.actor_detail?.display_name?.trim();
      return name ? t("page_comments.aria.comment_by", { name }) : t("page_comments.aria.comment");
    },
    [commentStore, t]
  );

  // Read the store on every render (not memoized on the store object) so a
  // new comment or a rename updates the marks' accessible names immediately.
  const threadAriaLabels = (() => {
    const labels: Record<string, string> = {};
    for (const thread of getThreads()) {
      labels[thread.threadId] = getThreadAuthorLabel(thread.threadId) ?? t("page_comments.aria.comment");
    }
    return labels;
  })();
  const threadAriaLabelSignature = JSON.stringify(threadAriaLabels);
  const latestAriaLabelsRef = useRef(threadAriaLabels);
  latestAriaLabelsRef.current = threadAriaLabels;

  useEffect(() => {
    getEditor()?.setCommentThreadAriaLabels(latestAriaLabelsRef.current);
    // The signature re-runs the effect only when a label actually changed.
  }, [threadAriaLabelSignature]);

  // The editor's active highlight follows the thread open in the pane or
  // hovered in the body/margin.
  useEffect(() => {
    getEditor()?.setActiveCommentThread(hoveredThreadId ?? activeThreadId);
  }, [hoveredThreadId, activeThreadId]);

  const copyThreadLink = useCallback(
    (threadId: string) => {
      if (!threadId) return;
      // The existing `?thread=<id>` deep link opens the page on that thread
      // (the same link notifications use); other query params are kept.
      const url = new URL(window.location.href);
      url.searchParams.set("thread", threadId);
      navigator.clipboard
        ?.writeText(url.toString())
        .then(() =>
          setToast({ title: t("common.success"), type: "success", message: t("issue.comments.copy_link.success") })
        )
        .catch(() =>
          setToast({ title: t("common.error.label"), type: "error", message: t("issue.comments.copy_link.error") })
        );
    },
    [t]
  );

  const submitComment = useCallback(
    async (
      data: Partial<Omit<TIssueComment, "anchors">>,
      options: { target?: TPageCommentTarget; threadId?: string } = {}
    ) => {
      if (!commentStore) return undefined;
      const { target, threadId } = options;
      const comment_html = data.comment_html ?? "<p></p>";
      if (!target) {
        // A reply to an existing thread reuses its `thread_id` (range or spot).
        return commentStore.createComment(workspaceSlug, projectId, pageId, {
          comment_html,
          ...(threadId ? { thread_id: threadId } : {}),
        });
      }
      // The draft the selection anchored, followed through edits. Posting anchors
      // THIS mapped range (never re-finding the quote text), so a repeated quote or
      // an edit typed before it while the draft was open lands on the right words.
      const draftAnchor = target.threadId ? (getEditor()?.getDraftCommentAnchor?.(target.threadId) ?? null) : null;
      const anchorThreadId = draftAnchor?.threadId ?? target.threadId ?? generateThreadId();

      let spotTarget = target.kind === "spot" ? target : null;
      let quotedText = target.kind === "range" ? target.quotedText : "";
      let prefix = target.prefix ?? "";
      let suffix = target.suffix ?? "";
      if (draftAnchor) {
        quotedText = draftAnchor.quotedText;
        prefix = draftAnchor.prefix;
        suffix = draftAnchor.suffix;
        spotTarget =
          draftAnchor.kind === "spot"
            ? { kind: "spot", threadId: anchorThreadId, prefix: draftAnchor.prefix, suffix: draftAnchor.suffix }
            : null;
      }
      if (spotTarget && !spotTarget.prefix.trim() && !spotTarget.suffix.trim()) {
        // An empty page leaves no caret context; the server needs one side of
        // prefix/suffix for a spot, so an empty document anchors to the start.
        const context = getEditor()?.getSelectionContext?.();
        spotTarget = {
          ...spotTarget,
          prefix: spotTarget.prefix || context?.prefix || "",
          suffix: spotTarget.suffix || context?.suffix || "",
        };
        if (!spotTarget.prefix.trim() && !spotTarget.suffix.trim()) {
          setToast({
            title: t("common.error.label"),
            type: "error",
            message: t("issue.comments.thread.panel.orphaned"),
          });
          return undefined;
        }
      }
      const anchor: TPageCommentAnchorInput = spotTarget
        ? {
            thread_id: anchorThreadId,
            kind: "spot",
            quoted_text: "",
            prefix: spotTarget.prefix,
            suffix: spotTarget.suffix,
          }
        : {
            thread_id: anchorThreadId,
            kind: "range",
            quoted_text: quotedText,
            prefix,
            suffix,
          };
      const comment = await commentStore.createComment(workspaceSlug, projectId, pageId, {
        comment_html,
        anchors: [anchor],
      });
      const mark = {
        thread_id: anchor.thread_id,
        ...(anchor.kind === "spot"
          ? { kind: "spot" as const, quoted_text: "", prefix: anchor.prefix ?? "", suffix: anchor.suffix ?? "" }
          : { quoted_text: anchor.quoted_text ?? "", prefix: anchor.prefix ?? "", suffix: anchor.suffix ?? "" }),
      };

      // Write the persisted mark/node at the draft's CURRENT range: re-read the
      // anchor after the await, because the user (or the other person) may have
      // edited while the request was in flight. A draft the editor no longer
      // resolves (its words were deleted, -1/-1) is not marked at all.
      let placed = false;
      // Whether the comment is anchored to a live range at all: a draft whose
      // words were deleted while the request was in flight (the anchor resolves
      // to -1/-1) is NOT looked up by text — nothing is guessed for it.
      let anchorStillLive = true;
      if (draftAnchor) {
        const current = getEditor()?.getDraftCommentAnchor?.(anchorThreadId) ?? null;
        if (current && current.from >= 0 && (current.kind === "spot" || current.to > current.from)) {
          placed =
            current.kind === "spot"
              ? (getEditor()?.insertCommentSpotAtPosition?.(anchorThreadId, current.from) ?? false)
              : (getEditor()?.setCommentMarkOnRange?.(anchorThreadId, current.from, current.to) ?? false);
        } else {
          anchorStillLive = false;
          setToast({
            title: t("common.error.label"),
            type: "warning",
            message: t("issue.comments.thread.panel.orphaned"),
          });
        }
        getEditor()?.removeDraftComment?.(anchorThreadId);
      }

      if (kind === "issue") {
        // A work item description is plain HTML and not collaborative: the mark
        // already placed in the editor at the draft's mapped range (above) is the
        // one to keep — the stored HTML gets it with the next body save. Asking
        // the marks endpoint by quoted text as well would place a SECOND wrapper
        // (on the first occurrence when the words repeat), which is the bug this
        // avoids. Only when this client could not mark the range itself does the
        // text lookup run, as a fallback.
        if (!placed && anchorStillLive) {
          try {
            const result = await issueCommentService.placeDescriptionCommentMarks(workspaceSlug, projectId, pageId, [
              mark,
            ]);
            if (result?.unplaced?.includes(anchor.thread_id)) {
              setToast({
                title: t("common.error.label"),
                type: "warning",
                message: t("issue.comments.thread.panel.orphaned"),
              });
            }
          } catch {
            setToast({
              title: t("common.error.label"),
              type: "error",
              message: t("issue.comments.thread.resolve.error"),
            });
          }
        }
      } else if (!placed && anchorStillLive) {
        // No live range left to anchor (the quote was edited away, or a spot with
        // no live editor): fall back to the server's text placement, which reports
        // unplaced rather than guessing. (A draft whose words were deleted is
        // not searched for at all — nothing is guessed for it.)
        const emit = getEditor()?.emitRealTimeUpdate as ((payload: string) => void) | undefined;
        const requested = requestPageCommentMark(emit, mark);
        if (!requested) {
          setToast({
            title: t("common.error.label"),
            type: "error",
            message: t("issue.comments.thread.resolve.error"),
          });
        } else {
          const landed = await waitForPageCommentMark(() => Boolean(getEditor()?.hasCommentThread(anchor.thread_id)));
          if (!landed) {
            setToast({
              title: t("common.error.label"),
              type: "warning",
              message: t("issue.comments.thread.panel.orphaned"),
            });
          }
        }
      }
      setPendingQuotes([]);
      setPendingSpot(null);
      // The posted thread's card is the expanded one from now on.
      setExpandedThreadId(anchor.thread_id);
      return comment;
    },
    [commentStore, workspaceSlug, projectId, pageId, t, kind, issueCommentService]
  );

  const renderCommentCard = useCallback(
    (threadId: string) => (
      <PageCommentGutterCard workspaceSlug={workspaceSlug} projectId={projectId} pageId={pageId} threadId={threadId} />
    ),
    [workspaceSlug, projectId, pageId]
  );

  const selectionActions: TEditorSelectionActions = useMemo(
    () =>
      enabled
        ? {
            commentLabel: t("issue.comments.thread.actions.comment"),
            onCommentSelection: ({ text, prefix, suffix }) => startCommentOnQuote({ text, prefix, suffix }),
            newThreadLabel: t("issue.comments.thread.actions.new_thread"),
            onStartNewThreadSelection: ({ text, prefix, suffix }) => startNewThreadOnQuote({ text, prefix, suffix }),
            // A gutter card/marker or highlight click opens the thread and reveals it, without a dialog.
            onCommentThreadClick: (threadId) => {
              openThread(threadId);
              getEditor()?.revealCommentThread(threadId);
            },
            onCommentThreadHover: hoverThread,
            onCommentThreadHoverDetail: setHoverDetailFromEditor,
            activeCommentThreadId: activeThreadId,
            expandedCommentThreadId: expandedThreadId,
            // While the docked pane is open the margin cards/markers hide so a
            // thread never shows twice; the highlights in the body stay.
            isCommentGutterVisible: isGutterVisible && !isPanelOpen,
            // The peek view has no room for cards: margin markers open the sheet.
            markerOnlyGutter: compact,
            renderCommentCard,
            isDraftCommentThread: isDraftThread,
            getCommentThreadLabel: getThreadAuthorLabel,
          }
        : {},
    [
      enabled,
      t,
      startCommentOnQuote,
      startNewThreadOnQuote,
      openThread,
      hoverThread,
      setHoverDetailFromEditor,
      activeThreadId,
      expandedThreadId,
      isGutterVisible,
      isPanelOpen,
      compact,
      renderCommentCard,
      isDraftThread,
      getThreadAuthorLabel,
    ]
  );

  const updateComment = useCallback(
    async (commentId: string, commentHtml: string) => {
      if (!commentStore) return;
      await commentStore.updateComment(workspaceSlug, projectId, pageId, commentId, { comment_html: commentHtml });
    },
    [commentStore, workspaceSlug, projectId, pageId]
  );

  const reactToComment = useCallback(
    async (commentId: string, reaction: string, currentUserId: string) => {
      if (!commentStore || !currentUserId) return;
      try {
        await commentStore.reactToComment(workspaceSlug, projectId, pageId, commentId, reaction, currentUserId);
      } catch {
        setToast({
          title: t("common.error.label"),
          type: "error",
          message: t("common.something_went_wrong"),
        });
      }
    },
    [commentStore, workspaceSlug, projectId, pageId, t]
  );

  const destroyComment = useCallback(
    async (commentId: string) => {
      if (!commentStore) return;
      const removed = commentStore.getComments().find((comment) => comment.id === commentId);
      const threadId = removed?.thread_id ?? removed?.anchors?.map((anchor) => anchor.thread_id).find(Boolean) ?? null;
      await commentStore.removeComment(workspaceSlug, projectId, pageId, commentId);
      // Deleting a thread's last comment drops its highlight (range) or spot
      // marker from the document.
      if (threadId && getCommentsForThread(threadId).length === 0) {
        getEditor()?.removeCommentThread(threadId);
      }
    },
    [commentStore, workspaceSlug, projectId, pageId, getCommentsForThread]
  );

  const deleteThread = useCallback(
    async (threadId: string) => {
      if (!commentStore || !threadId) return;
      try {
        await commentStore.deleteThread(workspaceSlug, projectId, pageId, threadId);
      } catch {
        setToast({ title: t("common.error.label"), type: "error", message: t("issue.comments.thread.resolve.error") });
        return;
      }
      // A deleted thread leaves no highlight or spot marker behind.
      getEditor()?.removeCommentThread(threadId);
      setActiveThreadId((current) => (current === threadId ? null : current));
      setExpandedThreadId((current) => (current === threadId ? null : current));
      setUnreadThreadIds((current) => current.filter((id) => id !== threadId));
    },
    [commentStore, workspaceSlug, projectId, pageId, t]
  );

  const value = useMemo<TPageCommentThreadsContext>(
    () => ({
      pendingQuotes,
      pendingSpot,
      startCommentOnQuote,
      removePendingQuote,
      clearPendingQuotes,
      isDraftThread,
      cancelDraft,
      unreadThreadIds,
      isThreadUnread,
      markThreadUnread,
      deleteThread,
      activeThreadId,
      expandedThreadId,
      focusReplyThreadId,
      isReplyFocusPending,
      collapseThreadCard,
      isGutterVisible,
      setGutterVisible,
      toggleGutter,
      isPanelOpen,
      hoveredThreadId,
      hoverDetail,
      cancelHoverDetailClear,
      hoverThread,
      getAnchorPositions,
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
      submitComment,
      startCommentAtCaret,
      newCommentAtCaret,
      selectionActions,
      setEditorRef,
      renderCommentCard,
      updateComment,
      destroyComment,
      supportsCommentReactions: kind === "page",
      reactToComment,
      isSheet: compact,
      getCopilotRunsForThread,
      decideThreadCard,
      refreshCopilotRuns,
      focusAdjacentThread,
    }),
    [
      pendingQuotes,
      pendingSpot,
      startCommentOnQuote,
      removePendingQuote,
      clearPendingQuotes,
      isDraftThread,
      cancelDraft,
      unreadThreadIds,
      isThreadUnread,
      markThreadUnread,
      deleteThread,
      activeThreadId,
      expandedThreadId,
      focusReplyThreadId,
      isReplyFocusPending,
      collapseThreadCard,
      isGutterVisible,
      setGutterVisible,
      toggleGutter,
      isPanelOpen,
      hoveredThreadId,
      hoverDetail,
      cancelHoverDetailClear,
      hoverThread,
      getAnchorPositions,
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
      submitComment,
      startCommentAtCaret,
      newCommentAtCaret,
      selectionActions,
      renderCommentCard,
      updateComment,
      destroyComment,
      reactToComment,
      kind,
      setEditorRef,
      compact,
      getCopilotRunsForThread,
      decideThreadCard,
      refreshCopilotRuns,
      focusAdjacentThread,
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

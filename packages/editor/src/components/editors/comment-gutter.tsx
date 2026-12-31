/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/core";
import type { ReactNode } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
// plane imports
import { cn } from "@plane/utils";
// helpers
import { collectCommentGutterItems, placeGutterCards, sortGutterBubbles } from "@/helpers/comment-gutter";
import type { TCommentGutterBubble } from "@/helpers/comment-gutter";
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
import { setActiveCommentThread, revealCommentThread } from "@/helpers/comment-thread";
import { getDraftCommentThreads } from "@/plugins/draft-comment";

/** Width of a gutter card; the narrow fallback marker is a fixed square. */
const CARD_WIDTH = 300;
/** Below this the margin is too narrow for a readable card: use a marker. */
const MIN_CARD_WIDTH = 160;
/** Fallback card height when layout is not available (tests). */
const CARD_HEADER_HEIGHT = 72;
const MARKER_SIZE = 22;
const GUTTER_GAP = 16;
/** Horizontal room a marker needs on the right of the text before falling back to the left. */
const MARKER_ROOM = MARKER_SIZE + 8;

type Props = {
  editor: Editor;
  onCommentThreadClick?: (threadId: string) => void;
  onCommentThreadHover?: (threadId: string | null) => void;
  /** Accessible name of a card (the host's translated "Comment" label). */
  label?: string;
  /** Per-thread accessible name, e.g. "Comment by Ada". */
  getThreadLabel?: (threadId: string) => string | undefined;
  /** Thread currently open in the host's pane, highlighted in the margin. */
  activeThreadId?: string | null;
  /** Thread whose card is expanded to the whole thread. */
  expandedThreadId?: string | null;
  /** Card body; laid out inside the gutter when the host passes it. */
  renderCard?: (threadId: string) => ReactNode;
  /** Un-posted drafts render their card without the clickable button shell. */
  isDraftThread?: (threadId: string) => boolean;
  /** One switch hides the gutter (highlights stay); the host owns the state. */
  hidden?: boolean;
  /** No room for cards at all (the peek view): always the small margin marker. */
  markerOnly?: boolean;
};

const lineTopOf = (view: Editor["view"], pos: number): number | null => {
  try {
    return view.coordsAtPos(Math.min(Math.max(pos, 0), view.state.doc.content.size)).top;
  } catch {
    return null;
  }
};

const attrEscape = (value: string) => value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');

/**
 * Word-style comment cards in the right margin of a page editor: every open
 * thread is a card level with the first line of its anchor; cards stack so
 * they never overlap, and the active thread holds its exact line. Positions
 * are measured from the anchors' live layout on every reflow (typing, resize,
 * scroll, pane changes, Copilot docking, zoom, images loading) — nothing is
 * stored. When there is no room for cards (narrow window, phone) the gutter
 * falls back to small markers beside the line, never over the text, which
 * open the thread in the host's sheet.
 */
export function CommentGutter({
  editor,
  onCommentThreadClick,
  onCommentThreadHover,
  label,
  getThreadLabel,
  activeThreadId = null,
  expandedThreadId = null,
  renderCard,
  isDraftThread,
  hidden = false,
  markerOnly = false,
}: Props) {
  const [cards, setCards] = useState<TCommentGutterBubble[]>([]);
  const [resolvedIds, setResolvedIds] = useState<string[]>([]);
  const [left, setLeft] = useState(0);
  const [cardWidth, setCardWidth] = useState(CARD_WIDTH);
  const [topBound, setTopBoundState] = useState(0);
  const [hoveredThreadId, setHoveredThreadId] = useState<string | null>(null);
  const frameRef = useRef<number | null>(null);
  const lastSignatureRef = useRef("");
  const lastResolvedRef = useRef<Array<[string, boolean]>>([]);
  const gutterRef = useRef<HTMLDivElement>(null);
  const heightsRef = useRef<Record<string, number>>({});
  const expandedThreadIdRef = useRef<string | null>(expandedThreadId);
  expandedThreadIdRef.current = expandedThreadId;
  // While the gutter is hidden (the docked pane lists every thread) keep the
  // last layout on screen, so resizing or rescanning behind a closed pane
  // never rebuilds the cards.
  const shownCardsRef = useRef<TCommentGutterBubble[]>([]);
  const shownLeftRef = useRef(0);
  const shownTopBoundRef = useRef(0);

  const measure = useCallback(() => {
    if (editor.isDestroyed) return;
    // Persisted threads come from the document; local drafts are decorations outside
    // the document, so they are appended from the draft plugin (same card layout).
    const items = [
      ...collectCommentGutterItems(editor.state.doc),
      ...getDraftCommentThreads(editor).map((draft) => ({
        threadId: draft.threadId,
        pos: draft.from,
        kind: draft.kind,
        resolved: false,
      })),
    ];
    const view = editor.view;
    const dom = view.dom;
    if (!dom) return;
    const pmRect = dom.getBoundingClientRect();
    const container = dom.closest(".editor-container") ?? dom;
    const gutterRect = container.getBoundingClientRect();
    const containerWidth = container.clientWidth || gutterRect.width;
    // Short test views (happy-dom gives an 80x20 window) still have a layout
    // box; never enlarge or shrink the window based on that stub.
    const measuredViewport = document.documentElement.clientWidth;
    // The viewport width decides whether there is room for cards: docking a
    // pane (comments, Copilot, navigation) shrinks the text column, not the
    // window, and at 1440 the margin is unchanged by the pane opening.
    const viewportWidth = measuredViewport || window.innerWidth || containerWidth;

    // Where the text column ends: the page's content width when one is set,
    // the editor's own right edge otherwise.
    const css = getComputedStyle(dom);
    const contentWidth = parseFloat(css.getPropertyValue("--editor-content-width"));
    // A width clamp never widens the column: on a narrow screen the clamped
    // ProseMirror can be squeezed narrower than `--editor-content-width`.
    let contentRight =
      pmRect.left +
      (Number.isFinite(contentWidth) && contentWidth > 0 ? Math.min(pmRect.width, contentWidth) : pmRect.width);
    let textLeft = pmRect.left;
    // On a wide editor the text column may be centred inside the ProseMirror
    // box (a 720px column inside a full-width editor). The rendered blocks
    // carry the real column: use their right/left edges when the layout has
    // measured them, so a card never lands on the text.
    let blockLeft = Number.POSITIVE_INFINITY;
    let blockRight = Number.NEGATIVE_INFINITY;
    for (const child of Array.from(dom.children) as HTMLElement[]) {
      // Full-width blocks (tables) intentionally span the whole editor, past
      // the text column: counting them would say there is no room for cards.
      if (child.classList.contains("editor-full-width-block")) continue;
      const rect = child.getBoundingClientRect();
      if (rect.width <= 0) continue;
      blockLeft = Math.min(blockLeft, rect.left);
      blockRight = Math.max(blockRight, rect.right);
    }
    if (Number.isFinite(blockRight) && blockRight - pmRect.left >= 1) {
      contentRight = blockRight;
      textLeft = Number.isFinite(blockLeft) ? blockLeft : pmRect.left;
    }
    const contentRightInGutter = contentRight - gutterRect.left;
    const textLeftInGutter = textLeft - gutterRect.left;

    const measured: TCommentGutterBubble[] = [];
    for (const item of items) {
      const top = lineTopOf(view, item.pos);
      if (top === null) continue;
      // Resolved state lives on the rendered anchor (the highlight and spot
      // carry `comment-thread-resolved`), so the card follows it directly.
      const anchor = dom.querySelector<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}="${attrEscape(item.threadId)}"]`);
      measured.push({
        ...item,
        resolved: anchor?.classList.contains("comment-thread-resolved") ?? item.resolved,
        top: top - gutterRect.top,
      });
    }
    // Resolved threads leave the margin (their highlight stays in the body
    // and the pane lists them).
    const open = measured;

    // Card heights are read from the rendered cards so stacking follows the
    // real content: an expanded card is taller, a collapsed one is its header
    // plus first line. In a layout-less test environment the height is 0; a
    // zero height still stacks overlaps (the next card moves below).
    const heights: Record<string, number> = {};
    gutterRef.current?.querySelectorAll<HTMLElement>("[data-gutter-thread-id]").forEach((element) => {
      const id = element.getAttribute("data-gutter-thread-id");
      if (!id) return;
      const card = element.closest<HTMLElement>('[data-layout="card"]') ?? element;
      const height = card.offsetHeight || card.getBoundingClientRect().height;
      heights[id] = height > 0 ? height : (heightsRef.current[id] ?? CARD_HEADER_HEIGHT);
    });

    const resolvedState = measured.map((item): [string, boolean] => [item.threadId, item.resolved]);
    if (hidden) {
      // Hidden for the docked pane: nothing to place, and the cards' last
      // layout is kept for when the pane closes.
      lastSignatureRef.current = "";
      lastResolvedRef.current = resolvedState;
      // No state updates here: the DOM is gone while hidden, so the last
      // rendered layout needs no rebuild and re-rendering would loop.
      return;
    }

    // The card sits in the margin to the right of the text column, bleeding
    // past the editor container: there is room when the viewport leaves that
    // much space beyond the text column (docking a pane narrows the text
    // column, not the window; a narrow window or phone has no margin at all).
    // Compare in viewport coordinates: the container can sit inside a page
    // column that doesn't span the window (issue description, peek).
    const contentRightInViewport = gutterRect.left + contentRightInGutter;
    // The margin right of the text column may be narrower than a full card (a
    // 720px column centred in a 1172px editor leaves ~235px at 1440). Shrink the
    // card to the room that is there, never over the text; below the minimum
    // use markers instead.
    const availableMargin = viewportWidth - contentRightInViewport - GUTTER_GAP - 8;
    const hasRoomForCards = !markerOnly && availableMargin >= MIN_CARD_WIDTH;
    const nextCardWidth = Math.max(MIN_CARD_WIDTH, Math.min(CARD_WIDTH, Math.floor(availableMargin)));
    let nextLeft = contentRightInGutter + GUTTER_GAP;
    let nextCards: TCommentGutterBubble[];
    let nextSignature = "";

    const openOnly = open.filter((item) => !item.resolved);
    if (hasRoomForCards) {
      nextCards = placeGutterCards(
        openOnly.map((item) => ({ ...item, layout: "card" as const, threadCount: 1 })),
        heights,
        expandedThreadId
      );
      nextSignature = nextCards
        .map(
          (card) =>
            `${card.threadId}:${Math.round(card.placedTop ?? card.top)}:${heights[card.threadId] ?? 0}:${card.resolved}`
        )
        .join(",");
    } else {
      // No room for cards: a small marker beside the line, never over text.
      const hasRightRoom = containerWidth - contentRightInGutter >= MARKER_ROOM;
      const markerX = hasRightRoom
        ? Math.min(containerWidth - MARKER_SIZE, contentRightInGutter + 4)
        : Math.max(0, Math.min(textLeftInGutter - MARKER_SIZE - 4, containerWidth - MARKER_SIZE));
      nextLeft = markerX;
      const markerTop = Math.max(0, pmRect.top - gutterRect.top);
      // Group threads whose markers would touch on the same line into one
      // marker showing a count (the active thread wins the group).
      const sorted = sortGutterBubbles(
        // oxlint-disable-next-line oxc/no-map-spread -- marker layout is derived per thread.
        openOnly.map((item) => ({
          ...item,
          layout: "marker" as const,
          threadCount: 1,
          markerSide: hasRightRoom ? ("right" as const) : ("left" as const),
        }))
      );
      const groups: TCommentGutterBubble[] = [];
      for (const item of sorted) {
        const top = Math.max(markerTop, item.top);
        const previous = groups[groups.length - 1];
        if (previous && top < (previous.markerTop ?? previous.top) + MARKER_SIZE + 2) {
          const ids = previous.threadIds ?? [previous.threadId];
          const active = activeThreadId ?? expandedThreadId;
          const keepPrevious = previous.threadId === active || item.threadId !== active;
          groups[groups.length - 1] = {
            ...(keepPrevious ? previous : { ...item, top, markerTop: top, markerLeft: markerX }),
            threadCount: ids.length + 1,
            threadIds: [...ids, item.threadId],
            markerTop: keepPrevious ? (previous.markerTop ?? previous.top) : top,
          };
        } else {
          groups.push({ ...item, top, markerTop: top, markerLeft: markerX });
        }
      }
      nextCards = groups;
      nextSignature = nextCards
        .map(
          (card) =>
            `${card.threadId}:${Math.round(card.markerTop ?? card.top)}:${Math.round(card.markerLeft ?? markerX)}:${card.threadCount ?? 1}:${card.resolved}`
        )
        .join(",");
    }
    // Markers never sit above the text column's top (the title area).
    const nextTopBound = Math.max(0, pmRect.top - gutterRect.top);
    const signature = `${hidden}|${Math.round(nextLeft)}|${Math.round(nextTopBound)}|${Math.round(viewportWidth)}|${hasRoomForCards ? Math.round(nextCardWidth) : ""}|${nextSignature}`;
    const resolvedChanged =
      resolvedState.length !== lastResolvedRef.current.length ||
      resolvedState.some(
        ([id, resolved], index) =>
          lastResolvedRef.current[index]?.[0] !== id || lastResolvedRef.current[index]?.[1] !== resolved
      );
    if (signature === lastSignatureRef.current && !resolvedChanged) return;
    lastSignatureRef.current = signature;
    lastResolvedRef.current = resolvedState;
    heightsRef.current = heights;
    shownCardsRef.current = nextCards;
    shownLeftRef.current = nextLeft;
    shownTopBoundRef.current = nextTopBound;
    setCardWidth(Math.round(nextCardWidth));
    setResolvedIds(resolvedState.filter(([, resolved]) => resolved).map(([id]) => id));
    setLeft(nextLeft);
    setTopBoundState(nextTopBound);
    setCards(nextCards);
  }, [editor, activeThreadId, expandedThreadId, hidden, markerOnly]);

  const scheduleMeasure = useCallback(() => {
    if (typeof requestAnimationFrame === "undefined") {
      measure();
      return;
    }
    if (frameRef.current !== null) return;
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      measure();
    });
  }, [measure]);

  const setHovered = useCallback(
    (threadId: string | null) => {
      setHoveredThreadId(threadId);
      setActiveCommentThread(editor, threadId);
      onCommentThreadHover?.(threadId);
    },
    [editor, onCommentThreadHover]
  );

  // Re-measure after every render: expanding a card changes its height and
  // therefore where the cards below it stack. Runs with the effect so a
  // resolved class set between render and flush is seen.
  useEffect(() => {
    measure();
  });

  useEffect(() => {
    measure();
    const onScroll = () => scheduleMeasure();
    const onResize = () => scheduleMeasure();
    const onTransaction = () => scheduleMeasure();
    const onZoom = () => scheduleMeasure();
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    window.visualViewport?.addEventListener("resize", onZoom);
    window.visualViewport?.addEventListener("scroll", onZoom);
    editor.on("transaction", onTransaction);
    editor.on("update", onTransaction);
    editor.on("selectionUpdate", onTransaction);

    // Layout changes when the editor container resizes (pane opens/closes,
    // Copilot docks, zoom); observe it when the environment supports it.
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => scheduleMeasure());
      observer.observe(editor.view.dom.closest(".editor-container") ?? editor.view.dom);
    }
    // Images (and anything else) loading changes line positions without a transaction.
    const dom = editor.view.dom;
    const onLoad = () => scheduleMeasure();
    dom.addEventListener("load", onLoad, true);

    // Hovering a highlighted range or spot in the body marks its card, so the
    // margin and the text move together in both directions.
    const onPointerOver = (event: Event) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}]`);
      const threadId = anchor?.getAttribute(COMMENT_MARK_ATTRIBUTE);
      if (!anchor || !threadId) return;
      setHovered(threadId);
    };
    const onPointerOut = (event: Event) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}]`);
      if (!anchor) return;
      const related = (event as MouseEvent).relatedTarget as HTMLElement | null;
      if (related && anchor.contains(related)) return;
      setHovered(null);
    };
    dom.addEventListener("mouseover", onPointerOver);
    dom.addEventListener("mouseout", onPointerOut);

    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
      window.visualViewport?.removeEventListener("resize", onZoom);
      window.visualViewport?.removeEventListener("scroll", onZoom);
      editor.off("transaction", onTransaction);
      editor.off("update", onTransaction);
      editor.off("selectionUpdate", onTransaction);
      observer?.disconnect();
      dom.removeEventListener("load", onLoad, true);
      dom.removeEventListener("mouseover", onPointerOver);
      dom.removeEventListener("mouseout", onPointerOut);
      if (frameRef.current !== null && typeof cancelAnimationFrame !== "undefined") {
        cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
    };
  }, [editor, measure, scheduleMeasure, setHovered]);

  // Keep the body highlight in step with the thread open in the host's pane.
  useEffect(() => {
    setActiveCommentThread(editor, hoveredThreadId ?? activeThreadId);
    return () => setActiveCommentThread(editor, null);
  }, [editor, hoveredThreadId, activeThreadId]);

  if (hidden) return null;

  const layout = cards[0]?.layout ?? "card";

  return (
    <div
      ref={gutterRef}
      className="comment-gutter pointer-events-none absolute inset-0 overflow-visible"
      contentEditable={false}
      data-testid="comment-gutter"
      data-layout={layout}
    >
      {resolvedIds.length > 0 && <span className="hidden" data-resolved-thread-ids={resolvedIds.join(" ")} />}
      {cards.map((card) => {
        const active = card.threadId === hoveredThreadId || card.threadId === activeThreadId;
        // Cards keep their computed placement; markers clamp to the text top.
        const cardTop =
          card.layout === "marker" ? Math.max(topBound, card.markerTop ?? card.top) : (card.placedTop ?? card.top);
        const cardLeft = card.layout === "marker" ? (card.markerLeft ?? left) : left;
        if (card.layout === "marker") {
          return (
            <button
              key={card.threadId}
              type="button"
              className={cn(
                "comment-gutter-bubble comment-gutter-marker shadow-sm pointer-events-auto absolute grid place-items-center rounded-full border border-strong bg-surface-1 text-body-xs-medium text-tertiary transition-colors hover:bg-surface-2 hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1",
                active && "comment-thread-active bg-surface-2 text-primary"
              )}
              style={{ top: cardTop, left: cardLeft, width: MARKER_SIZE, height: MARKER_SIZE, zIndex: 30 }}
              aria-label={getThreadLabel?.(card.threadId) ?? label}
              aria-current={card.threadId === activeThreadId ? "true" : undefined}
              data-thread-id={card.threadId}
              data-kind={card.kind}
              data-testid="comment-gutter-bubble"
              data-gutter-thread-id={card.threadId}
              data-layout="marker"
              onMouseEnter={() => setHovered(card.threadId)}
              onMouseLeave={() => setHovered(null)}
              onFocus={() => setHovered(card.threadId)}
              onBlur={() => setHovered(null)}
              onClick={(event) => {
                event.stopPropagation();
                onCommentThreadClick?.(card.threadId);
                revealCommentThread(editor, card.threadId);
              }}
            >
              {(card.threadCount ?? 1) > 1 ? (
                <span className="comment-gutter-marker-count" data-testid="comment-gutter-marker-count">
                  {card.threadCount}
                </span>
              ) : (
                <svg viewBox="0 0 16 16" width="12" height="12" fill="none" aria-hidden="true">
                  <path
                    d="M2.5 3.5h11a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H7.5L4 14v-2.5H2.5a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1Z"
                    stroke="currentColor"
                    strokeWidth="1.25"
                    strokeLinejoin="round"
                  />
                </svg>
              )}
            </button>
          );
        }
        const isDraft = isDraftThread?.(card.threadId) ?? false;
        return (
          <div
            key={card.threadId}
            className={cn("comment-gutter-card pointer-events-auto absolute", active && "comment-thread-active")}
            style={{ top: cardTop, left: cardLeft, width: cardWidth, zIndex: 30 }}
            data-thread-id={card.threadId}
            data-kind={card.kind}
            data-testid="comment-gutter-bubble"
            data-gutter-thread-id={card.threadId}
            data-layout="card"
            data-draft={isDraft ? "true" : undefined}
            data-expanded={card.threadId === expandedThreadId ? "true" : "false"}
            onMouseEnter={() => setHovered(card.threadId)}
            onMouseLeave={() => setHovered(null)}
          >
            {isDraft ? (
              // A draft card is the composer itself: no button shell around its editor.
              <div
                className={cn(
                  "comment-gutter-bubble comment-gutter-draft shadow-sm w-full rounded-md border border-strong bg-surface-1 text-left"
                )}
                data-testid="comment-gutter-draft-card"
              >
                {renderCard ? renderCard(card.threadId) : null}
              </div>
            ) : (
              <button
                type="button"
                className={cn(
                  "comment-gutter-bubble shadow-sm w-full rounded-md border border-strong bg-surface-1 text-left transition-colors hover:bg-surface-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1",
                  active && "comment-thread-active"
                )}
                aria-label={getThreadLabel?.(card.threadId) ?? label}
                aria-current={card.threadId === activeThreadId ? "true" : undefined}
                aria-expanded={card.threadId === expandedThreadId}
                onFocus={() => setHovered(card.threadId)}
                onBlur={() => setHovered(null)}
                onClick={(event) => {
                  event.stopPropagation();
                  // Typing a space inside the reply composer (a contenteditable
                  // inside this button) makes the browser activate the button;
                  // that is the user typing, never a click on the card.
                  const focused = typeof document !== "undefined" ? document.activeElement : null;
                  if (
                    focused &&
                    focused !== event.currentTarget &&
                    event.currentTarget.contains(focused) &&
                    (focused as HTMLElement).isContentEditable
                  ) {
                    return;
                  }
                  onCommentThreadClick?.(card.threadId);
                  revealCommentThread(editor, card.threadId);
                }}
              >
                {renderCard ? (
                  renderCard(card.threadId)
                ) : (
                  <span className="flex items-center gap-2 p-2 text-body-xs-regular text-secondary">
                    {getThreadLabel?.(card.threadId) ?? label}
                  </span>
                )}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

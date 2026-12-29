/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/core";
import { useCallback, useEffect, useRef, useState } from "react";
// plane imports
import { cn } from "@plane/utils";
// helpers
import { collectCommentGutterItems, sortGutterBubbles } from "@/helpers/comment-gutter";
import type { TCommentGutterBubble } from "@/helpers/comment-gutter";
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
import { setActiveCommentThread, revealCommentThread } from "@/helpers/comment-thread";

const GUTTER_GAP = 16;

type Props = {
  editor: Editor;
  onCommentThreadClick?: (threadId: string) => void;
  onCommentThreadHover?: (threadId: string | null) => void;
  /** Accessible name of a bubble (the host's translated "Comment" label). */
  label?: string;
  /** Per-thread accessible name, e.g. "Comment by Ada". */
  getThreadLabel?: (threadId: string) => string | undefined;
  /** Thread currently open in the host's pane, highlighted in the margin. */
  activeThreadId?: string | null;
};

const lineTopOf = (view: Editor["view"], pos: number): number | null => {
  try {
    return view.coordsAtPos(Math.min(Math.max(pos, 0), view.state.doc.content.size)).top;
  } catch {
    return null;
  }
};

/**
 * Word-style comment bubbles in the right margin of a page editor: one
 * clickable bubble per thread, aligned to the thread's first line.
 *
 * The bubble list comes from the document, so a mark or spot added, moved or
 * removed by anyone (local typing or a remote collaborator) shows up on the
 * next transaction. Positions are measured against the editor container and
 * re-measured as the page scrolls, so a bubble stays next to its line and is
 * visible while scrolling. A bubble is a plain button: clicking it tells the
 * host to open/reveal its thread and never opens a dialog or locks scrolling.
 */
export function CommentGutter({
  editor,
  onCommentThreadClick,
  onCommentThreadHover,
  label,
  getThreadLabel,
  activeThreadId = null,
}: Props) {
  const [bubbles, setBubbles] = useState<TCommentGutterBubble[]>([]);
  const [left, setLeft] = useState(0);
  const [hoveredThreadId, setHoveredThreadId] = useState<string | null>(null);
  const frameRef = useRef<number | null>(null);
  const lastSignatureRef = useRef("");

  const measure = useCallback(() => {
    if (editor.isDestroyed) return;
    const items = collectCommentGutterItems(editor.state.doc);
    const view = editor.view;
    const dom = view.dom;
    if (!dom) return;
    const pmRect = dom.getBoundingClientRect();
    const container = dom.closest(".editor-container") ?? dom;
    const gutterRect = container.getBoundingClientRect();

    // Where the text column ends: the page's content width when one is set,
    // the editor's own right edge otherwise.
    const css = getComputedStyle(dom);
    const contentWidth = parseFloat(css.getPropertyValue("--editor-content-width"));
    const contentRight =
      pmRect.left +
      (Number.isFinite(contentWidth) && contentWidth > 0 ? Math.min(pmRect.width, contentWidth) : pmRect.width);
    const nextLeft = contentRight - gutterRect.left + GUTTER_GAP;

    const measured: TCommentGutterBubble[] = [];
    for (const item of items) {
      const top = lineTopOf(view, item.pos);
      if (top === null) continue;
      // Resolved state lives on the rendered anchor (the highlight and spot
      // carry `comment-thread-resolved`), so the bubble follows it directly.
      const anchor = dom.querySelector<HTMLElement>(
        `[data-comment-thread-id="${item.threadId.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"]`
      );
      measured.push({
        ...item,
        resolved: anchor?.classList.contains("comment-thread-resolved") ?? item.resolved,
        top: top - gutterRect.top,
      });
    }
    const sorted = sortGutterBubbles(measured);
    // Scroll fires many frames in a row with the same measured values; skip
    // the re-render when nothing moved so the bubbles never flicker.
    const signature = `${nextLeft}|${sorted.map((bubble) => `${bubble.threadId}:${bubble.top}:${bubble.resolved}`).join(",")}`;
    if (signature === lastSignatureRef.current) return;
    lastSignatureRef.current = signature;
    setLeft(nextLeft);
    setBubbles(sorted);
  }, [editor]);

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

  useEffect(() => {
    measure();
    const onScroll = () => scheduleMeasure();
    const onResize = () => scheduleMeasure();
    const onTransaction = () => scheduleMeasure();
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    editor.on("transaction", onTransaction);
    editor.on("update", onTransaction);
    editor.on("selectionUpdate", onTransaction);

    // Layout changes when the editor container resizes; observe it when the
    // environment has ResizeObserver (happy-dom may not).
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => scheduleMeasure());
      observer.observe(editor.view.dom.closest(".editor-container") ?? editor.view.dom);
    }

    // Hovering a highlighted range or spot in the body marks its bubble, so
    // the margin and the text move together in both directions.
    const dom = editor.view.dom;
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
      editor.off("transaction", onTransaction);
      editor.off("update", onTransaction);
      editor.off("selectionUpdate", onTransaction);
      observer?.disconnect();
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

  return (
    <div
      className="comment-gutter pointer-events-none absolute inset-0 overflow-visible"
      contentEditable={false}
      data-testid="comment-gutter"
    >
      {bubbles.map((bubble) => (
        <button
          key={bubble.threadId}
          type="button"
          className={cn(
            "comment-gutter-bubble shadow-sm pointer-events-auto absolute grid size-6 place-items-center rounded-full border border-strong bg-surface-1 text-tertiary transition-colors hover:bg-surface-2 hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1",
            bubble.resolved && "comment-thread-resolved opacity-50",
            (bubble.threadId === hoveredThreadId || bubble.threadId === activeThreadId) &&
              "comment-thread-active bg-surface-2 text-primary"
          )}
          style={{ top: bubble.top, left }}
          aria-label={getThreadLabel?.(bubble.threadId) ?? label}
          aria-current={bubble.threadId === activeThreadId ? "true" : undefined}
          data-thread-id={bubble.threadId}
          data-kind={bubble.kind}
          data-testid="comment-gutter-bubble"
          onMouseEnter={() => setHovered(bubble.threadId)}
          onMouseLeave={() => setHovered(null)}
          onFocus={() => setHovered(bubble.threadId)}
          onBlur={() => setHovered(null)}
          onClick={(event) => {
            event.stopPropagation();
            onCommentThreadClick?.(bubble.threadId);
            revealCommentThread(editor, bubble.threadId);
          }}
        >
          <svg viewBox="0 0 16 16" width="12" height="12" fill="none" aria-hidden="true">
            <path
              d="M2.5 3.5h11a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H7.5L4 14v-2.5H2.5a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1Z"
              stroke="currentColor"
              strokeWidth="1.25"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      ))}
    </div>
  );
}

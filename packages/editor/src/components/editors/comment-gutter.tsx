/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/core";
import { useCallback, useEffect, useState } from "react";
// plane imports
import { cn } from "@plane/utils";
// helpers
import { collectCommentGutterItems, sortGutterBubbles } from "@/helpers/comment-gutter";
import type { TCommentGutterBubble } from "@/helpers/comment-gutter";
import { revealCommentThread } from "@/helpers/comment-thread";

const GUTTER_GAP = 16;

type Props = {
  editor: Editor;
  onCommentThreadClick?: (threadId: string) => void;
  /** Accessible name of a bubble (the host's translated "Comment" label). */
  label?: string;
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
export function CommentGutter({ editor, onCommentThreadClick, label }: Props) {
  const [bubbles, setBubbles] = useState<TCommentGutterBubble[]>([]);
  const [left, setLeft] = useState(0);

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
    setLeft(contentRight - gutterRect.left + GUTTER_GAP);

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
    setBubbles(sortGutterBubbles(measured));
  }, [editor]);

  useEffect(() => {
    measure();
    const onScroll = () => measure();
    const onResize = () => measure();
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    editor.on("transaction", measure);
    editor.on("update", measure);
    editor.on("selectionUpdate", measure);

    // Layout changes when the editor container resizes; observe it when the
    // environment has ResizeObserver (happy-dom may not).
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => measure());
      observer.observe(editor.view.dom.closest(".editor-container") ?? editor.view.dom);
    }

    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
      editor.off("transaction", measure);
      editor.off("update", measure);
      editor.off("selectionUpdate", measure);
      observer?.disconnect();
    };
  }, [editor, measure]);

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
            bubble.resolved && "comment-thread-resolved opacity-50"
          )}
          style={{ top: bubble.top, left }}
          aria-label={label}
          data-thread-id={bubble.threadId}
          data-kind={bubble.kind}
          data-testid="comment-gutter-bubble"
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

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useRef } from "react";
// constants
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
// types
import type { TEditorSelectionActions } from "@/types";

/** How long the pointer must rest on a highlight before the popover opens. */
const HOVER_DELAY_MS = 300;

type HoverDetail = { threadId: string; rect: DOMRect; threadIds: string[] };

/**
 * Reports a hover on a comment-thread highlight to the host, with the anchor's
 * viewport rect and every thread whose highlight overlaps the pointer. The host
 * draws the popover (it owns the thread data); this component only measures the
 * DOM and applies the 300 ms delay, so a quick pass over a highlight never
 * flashes a popover.
 *
 * Rendered as a no-UI sibling of the editor, like {@link CommentThreadClickHandler}.
 */
export function CommentThreadHoverPopover({
  editor,
  onCommentThreadHoverDetail,
}: {
  editor: import("@tiptap/core").Editor;
  onCommentThreadHoverDetail: NonNullable<TEditorSelectionActions["onCommentThreadHoverDetail"]>;
}) {
  const timerRef = useRef<number | null>(null);
  const detailRef = useRef<HoverDetail | null>(null);
  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);
  // The timer must survive an effect re-run: the page editor is re-created on
  // every provider re-render (a new editor object flips the effect's deps), so
  // clearing it on cleanup would cancel the delay before it ever fires. It is
  // only cancelled on leaf (pointerout) or true unmount.
  useEffect(() => () => clearTimer(), [clearTimer]);

  useEffect(() => {
    if (editor.isDestroyed) return;
    const dom = editor.view.dom;

    /** Every thread whose highlight contains the pointer, in document order. */
    const overlappingThreads = (x: number, y: number): string[] => {
      const ids: string[] = [];
      dom.querySelectorAll<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}]`).forEach((anchor) => {
        if (anchor.tagName !== "MARK" && anchor.tagName !== "COMMENT-SPOT") return;
        const rect = anchor.getBoundingClientRect();
        if (rect.width === 0 && rect.height === 0) return;
        if (x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom) {
          const id = anchor.getAttribute(COMMENT_MARK_ATTRIBUTE);
          if (id && !ids.includes(id)) ids.push(id);
        }
      });
      return ids;
    };

    const report = (detail: HoverDetail | null) => {
      detailRef.current = detail;
      onCommentThreadHoverDetail(detail);
    };

    const onPointerOver = (event: Event) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}]`);
      const threadId = anchor?.getAttribute(COMMENT_MARK_ATTRIBUTE);
      if (!anchor || !threadId) return;
      if (anchor.tagName !== "MARK" && anchor.tagName !== "COMMENT-SPOT") return;
      const pointer = event as MouseEvent;
      clearTimer();
      timerRef.current = window.setTimeout(() => {
        const rect = anchor.getBoundingClientRect();
        report({ threadId, rect, threadIds: overlappingThreads(pointer.clientX, pointer.clientY) });
      }, HOVER_DELAY_MS);
    };

    const onPointerOut = (event: Event) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}]`);
      if (!anchor) return;
      const related = (event as MouseEvent).relatedTarget as HTMLElement | null;
      if (related && anchor.contains(related)) return;
      clearTimer();
      report(null);
    };

    dom.addEventListener("mouseover", onPointerOver);
    dom.addEventListener("mouseout", onPointerOut);

    // Keyboard: with the caret inside a highlight, a shortcut opens the same
    // popover (anchored to the highlight under the caret).
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== ".") return;
      const { state } = editor;
      const { from } = state.selection;
      const markType = state.schema.marks.comment;
      const spotType = state.schema.nodes.commentSpot;
      let threadId: string | null = null;
      if (spotType) {
        for (const pos of [from, from - 1]) {
          const node = pos >= 0 ? state.doc.nodeAt(pos) : null;
          if (node && node.type === spotType) {
            threadId = (node.attrs.threadId as string) ?? null;
            break;
          }
        }
      }
      if (!threadId && markType) {
        state.doc.nodesBetween(from, from, (node) => {
          if (node.isText) {
            const mark = node.marks.find((candidate) => candidate.type === markType);
            if (mark) threadId = (mark.attrs.threadId as string) ?? null;
          }
          return undefined;
        });
      }
      if (!threadId) return;
      const anchor = dom.querySelector<HTMLElement>(
        `[${COMMENT_MARK_ATTRIBUTE}="${threadId.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"]`
      );
      if (!anchor) return;
      event.preventDefault();
      const rect = anchor.getBoundingClientRect();
      report({ threadId, rect, threadIds: [threadId] });
    };
    dom.addEventListener("keydown", onKeyDown);

    return () => {
      dom.removeEventListener("mouseover", onPointerOver);
      dom.removeEventListener("mouseout", onPointerOut);
      dom.removeEventListener("keydown", onKeyDown);
    };
  }, [editor, onCommentThreadHoverDetail, clearTimer]);

  return null;
}

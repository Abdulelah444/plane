/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The list of comment threads a document renders, one entry per thread, each
 * anchored to the position of its first rendered range or spot. Pure (doc in,
 * list out) so the gutter and its tests share one definition of where a
 * thread's card belongs.
 */

import type { Node as ProseMirrorNode } from "@tiptap/pm/model";

/** One thread's card in the gutter. */
export type TCommentGutterItem = {
  threadId: string;
  /** ProseMirror position of the thread's first anchor (mark start or spot node). */
  pos: number;
  /** Whether the thread is anchored by a zero-width spot or a quoted range mark. */
  kind: "range" | "spot";
  /** Whether the thread is resolved (its card is dimmed). */
  resolved: boolean;
};

/** One card's measured placement on the page, in viewport pixels. */
export type TCommentGutterBubble = TCommentGutterItem & {
  /** Top edge of the anchor's first line, before stacking (viewport pixels). */
  top: number;
  /** Stacked top edge of the card; equals `top` when nothing is in the way. */
  placedTop?: number;
  /** `card` (the right-margin card) or `marker` (the narrow-window fallback). */
  layout?: "card" | "marker";
  /** Number of open threads sharing a marker (always 1 for a card). */
  threadCount?: number;
  /** Thread ids stacked into this marker (the main thread is `threadId`). */
  threadIds?: string[];
  /** The marker sits left of the text when there is no margin on the right. */
  markerSide?: "left" | "right";
  /** Top/left of a narrow-layout marker inside the gutter (viewport pixels). */
  markerTop?: number;
  markerLeft?: number;
};

/** Vertical gap between two cards that would otherwise overlap. */
export const GUTTER_CARD_GAP = 8;

/**
 * Order cards by their line (top), keeping document order within a line so
 * two threads on the same line stack in reading order. Pure so the gutter's
 * re-sorting can be tested without a layout engine.
 */
export function sortGutterBubbles(bubbles: TCommentGutterBubble[]): TCommentGutterBubble[] {
  return bubbles.toSorted((a, b) => a.top - b.top || a.pos - b.pos);
}

/**
 * Stack cards so none overlap: every card stays at its line when there is room
 * and moves down below the previous card when its line is taken. The active
 * thread is placed first, so it holds its exact line and the others move down.
 * Pure: `heights` maps threadId to the rendered card height.
 */
export function placeGutterCards(
  bubbles: TCommentGutterBubble[],
  heights: Record<string, number>,
  activeThreadId: string | null = null,
  gap = GUTTER_CARD_GAP
): TCommentGutterBubble[] {
  const sorted = sortGutterBubbles(bubbles);
  const placedTop = new Map<string, number>();
  const placed: TCommentGutterBubble[] = [];
  const heightOf = (card: TCommentGutterBubble) => heights[card.threadId] ?? 0;
  const overlaps = (top: number, height: number, otherTop: number, otherHeight: number) =>
    top < otherTop + otherHeight + gap && (height > 0 ? top + height + gap > otherTop : top + gap > otherTop);

  // Active first: it must stay on its exact line. Others in document order.
  // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source.
  const order = [...sorted].sort((a, b) => {
    if (a.threadId === activeThreadId) return -1;
    if (b.threadId === activeThreadId) return 1;
    return 0;
  });
  for (const card of order) {
    const height = heightOf(card);
    let top = card.top;
    // Move down past every placed card the candidate overlaps.
    let moved = true;
    while (moved) {
      moved = false;
      for (const other of placed) {
        if (overlaps(top, height, placedTop.get(other.threadId) ?? other.top, heightOf(other))) {
          top = (placedTop.get(other.threadId) ?? other.top) + heightOf(other) + gap;
          moved = true;
        }
      }
    }
    placedTop.set(card.threadId, top);
    placed.push(card);
  }
  // oxlint-disable-next-line oxc/no-map-spread -- placement is derived per card.
  return sorted.map((card) => ({ ...card, placedTop: placedTop.get(card.threadId) ?? card.top }));
}

/**
 * Every comment thread in the document, in document order.
 *
 * A thread is listed once, at its first anchor: a spot node or a run of text
 * carrying its comment mark. A thread that spans several runs still gets one
 * card (at its first line), like a Word margin comment.
 */
export function collectCommentGutterItems(
  doc: ProseMirrorNode,
  options: { resolvedThreadIds?: Iterable<string>; markName?: string; spotName?: string } = {}
): TCommentGutterItem[] {
  const markName = options.markName ?? "comment";
  const spotName = options.spotName ?? "commentSpot";
  const resolved = new Set(options.resolvedThreadIds ?? []);
  const seen = new Set<string>();
  const items: TCommentGutterItem[] = [];

  doc.descendants((node, pos) => {
    if (node.type.name === spotName) {
      const threadId = node.attrs.threadId as string | null;
      if (threadId && !seen.has(threadId)) {
        seen.add(threadId);
        items.push({ threadId, pos, kind: "spot", resolved: resolved.has(threadId) });
      }
      return false;
    }
    if (!node.isText) return undefined;
    for (const mark of node.marks) {
      if (mark.type.name !== markName) continue;
      const threadId = (mark.attrs.threadId as string | null) ?? null;
      if (!threadId || seen.has(threadId)) continue;
      seen.add(threadId);
      items.push({ threadId, pos, kind: "range", resolved: resolved.has(threadId) });
    }
    return undefined;
  });

  return items;
}

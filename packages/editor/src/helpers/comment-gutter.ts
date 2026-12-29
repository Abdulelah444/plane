/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The list of comment threads a document renders, one entry per thread, each
 * anchored to the position of its first rendered range or spot. Pure (doc in,
 * list out) so the gutter and its tests share one definition of "where a
 * thread's bubble belongs".
 */

import type { Node as ProseMirrorNode } from "@tiptap/pm/model";

/** One thread's bubble in the gutter. */
export type TCommentGutterItem = {
  threadId: string;
  /** ProseMirror position of the thread's first anchor (mark start or spot node). */
  pos: number;
  /** Whether the thread is anchored by a zero-width spot or a quoted range mark. */
  kind: "range" | "spot";
  /** Whether the thread is resolved (its bubble is dimmed). */
  resolved: boolean;
};

/** One bubble's measured placement on the page, in viewport pixels. */
export type TCommentGutterBubble = TCommentGutterItem & {
  /** Top edge of the anchor's first line (viewport pixels). */
  top: number;
};

/**
 * Order bubbles by their line (top), keeping document order within a line so
 * two threads on the same line stack in reading order. Pure so the gutter's
 * re-sorting can be tested without a layout engine.
 */
export function sortGutterBubbles(bubbles: TCommentGutterBubble[]): TCommentGutterBubble[] {
  return bubbles.toSorted((a, b) => a.top - b.top || a.pos - b.pos);
}

/**
 * Every comment thread in the document, in document order.
 *
 * A thread is listed once, at its first anchor: a spot node or a run of text
 * carrying its comment mark. A thread that spans several runs still gets one
 * bubble (at its first line), like a Word margin indicator.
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

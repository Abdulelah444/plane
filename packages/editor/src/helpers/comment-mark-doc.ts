/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Placing comment marks on a ProseMirror document.
 *
 * This is the collaborative counterpart of the HTML placement in the API: a
 * page body is a Yjs document, so a mark has to be made as a ProseMirror
 * change and left to Yjs to converge. Everything here is pure — it returns a
 * new document and never touches an editor — so the live server runs it on the
 * document it owns and the same code is unit tested.
 */

import type { Mark, Node as ProseMirrorNode, Schema } from "@tiptap/pm/model";
import { EditorState, TextSelection } from "@tiptap/pm/state";
// plane imports
import { overlapsForTarget } from "@plane/utils";
import type { CommentMarkRun, CommentMarkTarget } from "@plane/utils";

export type TApplyCommentMarksResult = {
  /** The document with the marks placed (the same object when nothing moved). */
  doc: ProseMirrorNode;
  /** Thread ids that now carry a mark. */
  applied: string[];
  /** Thread ids whose quote could not be found. */
  unplaced: string[];
};

/**
 * Every text run of the document with its visible span, in one pass.
 *
 * Block boundaries contribute one space between them, so a quote never matches
 * across a boundary, while text split by inline markup (bold, a link) stays
 * joined. Text carrying a comment mark is marked anchored: it counts as visible
 * text but is never wrapped again.
 */
export function commentMarkRuns(doc: ProseMirrorNode, markName = "comment"): CommentMarkRun<{ pos: number }>[] {
  const runs: CommentMarkRun<{ pos: number }>[] = [];
  let offset = 0;

  doc.descendants((node, pos) => {
    if (node.isBlock) {
      if (offset > 0) offset += 1;
      return;
    }
    if (!node.isText) return;
    const text = node.text ?? "";
    if (text.length === 0) return;
    runs.push({
      source: { pos },
      start: offset,
      text,
      anchored: node.marks.some((mark) => mark.type.name === markName),
    });
    offset += text.length;
  });

  return runs;
}

/** Whether any text in the document carries the thread id. */
export function documentHasThread(doc: ProseMirrorNode, markName: string, threadId: string): boolean {
  let found = false;
  doc.descendants((node) => {
    if (found || !node.isText) return;
    found = node.marks.some((mark) => mark.type.name === markName && (mark.attrs.threadId as string) === threadId);
  });
  return found;
}

/** Whether the document already holds a `comment-spot` node for the thread id. */
export function documentHasSpot(doc: ProseMirrorNode, spotName: string, threadId: string): boolean {
  let found = false;
  doc.descendants((node) => {
    if (found) return false;
    if (node.type.name === spotName && (node.attrs.threadId as string) === threadId) found = true;
    return undefined;
  });
  return found;
}

/** Whether an inline `node` of this type can be inserted at `pos`. */
function canInsertAt(doc: ProseMirrorNode, pos: number, nodeType: Schema["nodes"][string]): boolean {
  if (pos < 0 || pos > doc.content.size) return false;
  const $pos = doc.resolve(pos);
  return $pos.parent.canReplaceWith($pos.index(), $pos.index(), nodeType);
}

/** Length of the common suffix of `a` and `b`. */
function commonSuffixLength(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  let index = 0;
  while (index < limit && a[a.length - 1 - index] === b[b.length - 1 - index]) index += 1;
  return index;
}

/** Length of the common prefix of `a` and `b`. */
function commonPrefixLength(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  let index = 0;
  while (index < limit && a[index] === b[index]) index += 1;
  return index;
}

/**
 * The best gap in `visible` where `prefix` ends and `suffix` begins, or null
 * when neither side of the context is present.
 *
 * Mirrors the HTML placement in the API: every occurrence of the prefix end or
 * the suffix start is a candidate, the one with the most matching context wins,
 * and ties pick the earlier gap.
 */
export function findSpotGap(visible: string, prefix = "", suffix = ""): number | null {
  const anchors: number[] = [];
  if (prefix) {
    let from = 0;
    while (from <= visible.length) {
      const at = visible.indexOf(prefix, from);
      if (at === -1) break;
      anchors.push(at + prefix.length);
      from = at + 1;
    }
  }
  if (suffix) {
    let from = 0;
    while (from <= visible.length) {
      const at = visible.indexOf(suffix, from);
      if (at === -1) break;
      anchors.push(at);
      from = at + 1;
    }
  }
  if (anchors.length === 0) return null;

  const unique = Array.from(new Set(anchors));
  const score = (position: number): number => {
    let total = 0;
    if (prefix) total += commonSuffixLength(visible.slice(0, position), prefix);
    if (suffix) total += commonPrefixLength(visible.slice(position), suffix);
    return total;
  };
  return unique.reduce((best, position) => (score(position) > score(best) ? position : best), unique[0]);
}

/** The text run a spot at `gap` sits in, with the offset inside that run. */
function locateSpotGap(runs: CommentMarkRun<{ pos: number }>[], gap: number): { pos: number; offset: number } | null {
  if (runs.length === 0) return null;
  // A gap at a run boundary belongs to the run whose end it is (the text before
  // the caret), matching where the caret sits in the editor.
  for (const run of runs) {
    if (run.start <= gap && gap < run.start + run.text.length) {
      return { pos: run.source.pos, offset: gap - run.start };
    }
  }
  const last = runs[runs.length - 1];
  if (gap === last.start + last.text.length) {
    return { pos: last.source.pos, offset: last.text.length };
  }
  return null;
}

/**
 * Where an inline spot with no matching context goes: the end of the last
 * textblock, so the node stays inline, or the end of the document when there
 * is no textblock at all.
 */
function endOfDocPos(doc: ProseMirrorNode): number {
  let endPos: number | null = null;
  doc.descendants((node, pos) => {
    if (node.isTextblock) {
      endPos = pos + node.nodeSize - 1;
      return false;
    }
    return undefined;
  });
  return endPos ?? doc.content.size;
}

/**
 * Place one zero-width `comment-spot` node at the gap between prefix and suffix
 * (or at the end of the document when neither side can be found), and report
 * whether anything was placed.
 *
 * Mirrors `applyCommentSpotTargets` and the API's HTML placement: the document
 * is left alone when the spot is already there (idempotent), and a spot request
 * whose context is gone still lands at the end rather than vanishing.
 */
export function applyCommentSpotTargets(
  doc: ProseMirrorNode,
  schema: Schema,
  targets: CommentMarkTarget[],
  spotName = "commentSpot"
): TApplyCommentMarksResult {
  // Use the document's own schema so the node type is the one its nodes compare
  // against (a structurally identical schema from `getSchema` is a different
  // set of type objects).
  const docSchema = doc.type.schema ?? schema;
  const spotType = docSchema.nodes[spotName];
  if (!spotType) {
    return { doc, applied: [], unplaced: targets.map((target) => target.threadId) };
  }

  // Work on a live transaction: positions are re-read for every spot from the
  // document as it is, so a spot placed earlier never shifts a later one.
  const state = EditorState.create({ doc, schema: docSchema, selection: TextSelection.atStart(doc) });
  const transaction = state.tr;
  const applied: string[] = [];
  const unplaced: string[] = [];

  for (const target of targets) {
    if (!target.threadId) {
      unplaced.push(target.threadId);
      continue;
    }
    if (documentHasSpot(transaction.doc, spotName, target.threadId)) {
      applied.push(target.threadId);
      continue;
    }
    // A spot needs at least one side of context, the same rule the API applies.
    if (!(target.prefix ?? "").trim() && !(target.suffix ?? "").trim()) {
      unplaced.push(target.threadId);
      continue;
    }

    const runs = commentMarkRuns(transaction.doc, "comment");
    const visible = runs.map((run) => run.text).join("");
    const gap = findSpotGap(visible, target.prefix, target.suffix);
    const positioned = gap === null ? null : locateSpotGap(runs, gap);
    const spot = spotType.create({ threadId: target.threadId });

    // Prefer the gap between prefix and suffix; when the context is gone (or
    // there is no text at all), fall back to the end of the document so the
    // thread stays visible instead of vanishing.
    const insertPos = positioned ? positioned.pos + positioned.offset : endOfDocPos(transaction.doc);
    if (!canInsertAt(transaction.doc, insertPos, spotType)) {
      unplaced.push(target.threadId);
      continue;
    }
    transaction.insert(insertPos, spot);
    applied.push(target.threadId);
  }

  if (applied.length === 0) return { doc, applied, unplaced };
  const next = transaction.doc;
  return { doc: next.eq(doc) ? doc : next, applied, unplaced };
}

/**
 * Apply every target the document can hold and report what happened.
 *
 * The returned document is the same object when nothing could be placed, so a
 * caller can skip persisting. A target that is already there counts as applied,
 * which makes repeating a request harmless.
 */
export function applyCommentMarkTargets(
  doc: ProseMirrorNode,
  schema: Schema,
  targets: CommentMarkTarget[],
  markName = "comment"
): TApplyCommentMarksResult {
  const markType = schema.marks[markName];
  if (!markType) {
    return { doc, applied: [], unplaced: targets.map((target) => target.threadId) };
  }

  // One transaction for the whole request: positions are read from the
  // document as it is, and `addMark` never changes text or structure, so a later
  // target's coordinates stay valid after an earlier one is applied.
  const state = EditorState.create({ doc, schema, selection: TextSelection.atStart(doc) });
  const transaction = state.tr;
  const applied: string[] = [];
  const unplaced: string[] = [];

  for (const target of targets) {
    if (documentHasThread(doc, markName, target.threadId)) {
      applied.push(target.threadId);
      continue;
    }
    const runs = commentMarkRuns(doc, markName);
    const overlaps = overlapsForTarget(runs, target);
    if (overlaps.length === 0) {
      unplaced.push(target.threadId);
      continue;
    }
    addMarkOnOverlaps(transaction, runs, overlaps, markType.create({ threadId: target.threadId }));
    applied.push(target.threadId);
  }

  if (applied.length === 0) return { doc, applied, unplaced };
  const next = transaction.doc;
  return { doc: next.eq(doc) ? doc : next, applied, unplaced };
}

/** Add `mark` over each overlap, one text range at a time. */
function addMarkOnOverlaps(
  transaction: EditorState["tr"],
  runs: CommentMarkRun<{ pos: number }>[],
  overlaps: { run: number; from: number; to: number }[],
  mark: Mark
): void {
  for (const overlap of overlaps) {
    const { pos } = runs[overlap.run].source;
    // `addMark` takes content positions: a text node's first character is at
    // the node's own position, so the run offset applies directly.
    transaction.addMark(pos + overlap.from, pos + overlap.to, mark);
  }
}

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

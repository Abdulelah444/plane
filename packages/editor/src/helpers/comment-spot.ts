/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/react";
import { TextSelection } from "@tiptap/pm/state";
// plane imports
import { CORE_EDITOR_META } from "@/constants/meta";
// local imports
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
import { getSelectionContext } from "./comment-thread";

/** What a caret "New comment" hands back to the host: the spot's thread id and context. */
export type TCommentSpotInsertResult = {
  threadId: string;
  prefix: string;
  suffix: string;
};

/** Generate a thread id on the client so the comment and its spot share one id. */
export function generateCommentThreadId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/** The spot thread at the caret, when the caret sits on one. */
export function getCommentSpotFromSelection(editor: Editor): string | null {
  const { state } = editor;
  const spotType = state.schema.nodes.commentSpot;
  if (!spotType) return null;
  const { from, to } = state.selection;
  if (from !== to) return null;
  const node = state.doc.nodeAt(from);
  if (node && node.type === spotType) return (node.attrs.threadId as string) ?? null;
  const before = state.doc.nodeAt(from - 1);
  if (before && before.type === spotType) return (before.attrs.threadId as string) ?? null;
  return null;
}

/**
 * Insert a zero-width comment spot at the caret (`comment-spot` with a fresh
 * thread id) and return its id plus the caret's prefix/suffix context.
 *
 * Returns null when there is a non-empty selection (a range comment is the
 * right anchor there) or no spot node type in the schema. The transaction is
 * tagged {@link CORE_EDITOR_META.SKIP_ON_CHANGE} so placing the marker does not
 * persist the body before the comment exists — the comment path commits it.
 */
export function insertCommentSpotAtSelection(
  editor: Editor,
  threadId: string = generateCommentThreadId()
): TCommentSpotInsertResult | null {
  const { state } = editor;
  const spotType = state.schema.nodes.commentSpot;
  if (!spotType) return null;
  const { from, empty } = state.selection;
  if (!empty) return null;
  const { prefix, suffix } = getSelectionContext(editor);
  const node = spotType.create({ threadId });
  const tr = state.tr.insert(from, node);
  // Put the caret after the marker so the reader keeps typing where they were.
  tr.setSelection(TextSelection.create(tr.doc, from + node.nodeSize));
  tr.setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true);
  editor.view.dispatch(tr);
  return { threadId, prefix, suffix };
}

/** Remove a spot marker (and any mark) for one thread from the whole document. */
export function removeCommentSpot(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const spotType = editor.state.schema.nodes.commentSpot;
  if (!spotType) return false;
  const positions: number[] = [];
  editor.state.doc.descendants((node, pos) => {
    if (node.type === spotType && node.attrs.threadId === threadId) positions.push(pos);
  });
  if (positions.length === 0) return false;
  const tr = editor.state.tr;
  for (let index = positions.length - 1; index >= 0; index -= 1) {
    const pos = positions[index];
    tr.delete(pos, pos + editor.state.doc.nodeAt(pos)!.nodeSize);
  }
  tr.setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true);
  editor.view.dispatch(tr);
  return true;
}

/** Whether the document holds a spot marker for the thread id (DOM or doc). */
export function hasCommentSpot(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const selector = `comment-spot[${COMMENT_MARK_ATTRIBUTE}="${threadId.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"]`;
  return Boolean(editor.view.dom.querySelector(selector));
}

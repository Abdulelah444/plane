/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/react";
// local imports
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";

/**
 * DOM attribute and class the comment-thread highlight relies on. The attribute
 * is written by the `CommentMark` extension itself; the flash class is only ever
 * added temporarily by {@link flashCommentThread}.
 */
export const COMMENT_THREAD_FLASH_CLASS = "comment-thread-flash";

/** Class applied to resolved threads so their highlight is dropped visually. */
export const COMMENT_THREAD_RESOLVED_CLASS = "comment-thread-resolved";

/** Selector for every rendered range belonging to a thread. */
export const commentThreadSelector = (threadId: string) => `mark[${COMMENT_MARK_ATTRIBUTE}="${cssEscape(threadId)}"]`;

/**
 * `querySelector` needs the value escaped when it contains quotes or backslashes
 * (thread ids are UUIDs in practice, but a custom id must not break the page).
 */
function cssEscape(value: string): string {
  return value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

/** The plain text of the current selection, or an empty string when nothing is selected. */
export function getSelectedPlainText(editor: Editor): string {
  const { state } = editor;
  const { from, to, empty } = state.selection;
  if (empty) return "";
  return state.doc.textBetween(from, to, "\n", "\n");
}

/**
 * The surrounding context around the current selection, used to disambiguate a
 * repeated quote when the description is read back without marks.
 */
export function getSelectionContext(editor: Editor, contextLength = 32): { prefix: string; suffix: string } {
  const { state } = editor;
  const { from, to, empty } = state.selection;
  if (empty) return { prefix: "", suffix: "" };
  const textBefore = state.doc.textBetween(Math.max(0, from - contextLength), from, "\n", "\n");
  const textAfter = state.doc.textBetween(to, Math.min(state.doc.content.size, to + contextLength), "\n", "\n");
  return {
    prefix: textBefore.slice(-contextLength),
    suffix: textAfter.slice(0, contextLength),
  };
}

/** The comment thread id of the range the selection currently sits in, if any. */
export function getCommentThreadAtSelection(editor: Editor): string | null {
  const { state } = editor;
  const markType = state.schema.marks.comment;
  if (!markType) return null;
  const { from, to } = state.selection;
  let threadId: string | null = null;
  state.doc.nodesBetween(from, to, (node) => {
    if (node.isText) {
      const mark = node.marks.find((candidate) => candidate.type === markType);
      if (mark) {
        threadId = (mark.attrs.threadId as string) ?? null;
        return false;
      }
    }
    return undefined;
  });
  return threadId;
}

/** Apply one thread's comment mark to the current selection. */
export function setCommentThreadOnSelection(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  return editor.chain().focus().setCommentMark(threadId).run();
}

/** Remove one thread's comment mark from the whole document. */
export function removeCommentThread(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const markType = editor.state.schema.marks.comment;
  if (!markType) return false;
  const mark = markType.create({ threadId });
  const tr = editor.state.tr.removeMark(0, editor.state.doc.content.size, mark);
  editor.view.dispatch(tr);
  return true;
}

/**
 * Smooth-scroll the first rendered range of a thread into view. Returns whether
 * the thread has any rendered range at all.
 */
export function scrollToCommentThread(editor: Editor, threadId: string, behavior: ScrollBehavior = "smooth"): boolean {
  if (!threadId) return false;
  const mark = editor.view.dom.querySelector<HTMLElement>(commentThreadSelector(threadId));
  if (!mark) return false;
  mark.scrollIntoView({ behavior, block: "center" });
  return true;
}

/**
 * Briefly flash every rendered range of a thread so the reader sees which text it
 * covers, then restore the original classes. Returns whether anything flashed.
 */
export function flashCommentThread(editor: Editor, threadId: string, duration = 1400): boolean {
  if (!threadId) return false;
  const marks = Array.from(editor.view.dom.querySelectorAll<HTMLElement>(commentThreadSelector(threadId)));
  if (marks.length === 0) return false;
  marks.forEach((element) => element.classList.add(COMMENT_THREAD_FLASH_CLASS));
  window.setTimeout(() => {
    marks.forEach((element) => element.classList.remove(COMMENT_THREAD_FLASH_CLASS));
  }, duration);
  return true;
}

/** Scroll to a thread and flash it in one call. */
export function revealCommentThread(editor: Editor, threadId: string, behavior: ScrollBehavior = "smooth"): boolean {
  const found = scrollToCommentThread(editor, threadId, behavior);
  if (found) flashCommentThread(editor, threadId);
  return found;
}

/**
 * Mark the given threads as resolved in the rendered document: their highlight is
 * dropped (the class is styled with a transparent background) but the mark stays,
 * so the quote remains clickable and locatable under the Resolved filter.
 * Returns the number of marks restyled.
 */
export function setResolvedCommentThreads(editor: Editor, threadIds: string[]): number {
  if (!editor) return 0;
  const resolved = new Set(threadIds);
  let restyled = 0;
  editor.view.dom.querySelectorAll<HTMLElement>("mark[data-comment-thread-id]").forEach((mark) => {
    const threadId = mark.getAttribute("data-comment-thread-id") ?? "";
    const shouldResolve = resolved.has(threadId);
    const currentlyResolved = mark.classList.contains(COMMENT_THREAD_RESOLVED_CLASS);
    if (shouldResolve && !currentlyResolved) {
      mark.classList.add(COMMENT_THREAD_RESOLVED_CLASS);
      restyled += 1;
    } else if (!shouldResolve && currentlyResolved) {
      mark.classList.remove(COMMENT_THREAD_RESOLVED_CLASS);
      restyled += 1;
    }
  });
  return restyled;
}

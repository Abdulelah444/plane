/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/react";
import type { TCommentAnchorTarget } from "@plane/types";
// local imports
import { CORE_EDITOR_META } from "@/constants/meta";
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
import { getDraftCommentThreads } from "@/plugins/draft-comment";

/**
 * DOM attribute and class the comment-thread highlight relies on. The attribute
 * is written by the `CommentMark` extension itself; the flash class is only ever
 * added temporarily by {@link flashCommentThread}.
 */
export const COMMENT_THREAD_FLASH_CLASS = "comment-thread-flash";

/** Class applied to resolved threads so their highlight is dropped visually. */
export const COMMENT_THREAD_RESOLVED_CLASS = "comment-thread-resolved";

/** Class applied to the thread under the pointer/focus, so designer and text sync. */
export const COMMENT_THREAD_ACTIVE_CLASS = "comment-thread-active";

/**
 * The editor's live view, or null when it is not (yet) mounted.
 * tiptap throws from `editor.view` when the editor is being recreated after an
 * `editable` flip (e.g. locking a page); a highlight helper must degrade, not
 * take the page down.
 */
function viewOf(editor: Editor | null | undefined): Editor["view"] | null {
  if (!editor) return null;
  try {
    // Touch `dom` too: tiptap's unmounted-view proxy stubs some props but
    // throws for `dom`, so this is what actually tells us the view exists.
    return editor.view?.dom ? editor.view : null;
  } catch {
    return null;
  }
}

/** The editor's rendered root, or null when the view is not (yet) mounted. */
function viewDomOf(editor: Editor | null | undefined): HTMLElement | null {
  return viewOf(editor)?.dom ?? null;
}

/** Selector for the zero-width spot marker belonging to a thread. */
export const commentSpotSelector = (threadId: string) =>
  `comment-spot[${COMMENT_MARK_ATTRIBUTE}="${cssEscape(threadId)}"]`;

/**
 * Selector for every rendered piece of a thread: the quoted range mark and/or
 * the zero-width spot marker, whichever the thread was anchored with.
 */
export const commentThreadSelector = (threadId: string) =>
  `mark[${COMMENT_MARK_ATTRIBUTE}="${cssEscape(threadId)}"], ${commentSpotSelector(threadId)}`;

/** Selector for every rendered comment anchor in the document (range or spot). */
export const COMMENT_THREAD_ANY_SELECTOR = `mark[${COMMENT_MARK_ATTRIBUTE}], comment-spot[${COMMENT_MARK_ATTRIBUTE}]`;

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
  const { from, to } = state.selection;
  // A collapsed caret (a spot comment) has the same context around its
  // position: the text before it and the text after it.
  const textBefore = state.doc.textBetween(Math.max(0, from - contextLength), from, "\n", "\n");
  const textAfter = state.doc.textBetween(to, Math.min(state.doc.content.size, to + contextLength), "\n", "\n");
  return {
    prefix: textBefore.slice(-contextLength),
    suffix: textAfter.slice(0, contextLength),
  };
}

/**
 * The card/row/field the current selection sits inside, or null when it is not
 * over a templated data block. Resolved from the rendered DOM's `data-card-id` /
 * `data-row-id` / `data-field-key` attributes, which the data-block node views
 * put on every card, row and field. A field resolves to its enclosing card's id
 * plus the field key, so `R3 — Refused when` is a stable, human-readable target.
 */
export function getCommentTargetAtSelection(editor: Editor): TCommentAnchorTarget | null {
  const { view, state } = editor;
  const { from } = state.selection;
  if (state.selection.empty) return null;

  // The rendered element under the selection start. Text selections span the
  // resolved DOM position; walking up finds the nearest card / row / field.
  const domPos = view.coordsAtPos(from);
  if (!domPos) return null;
  // coordsAtPos gives a point; resolve the element under it. The data-block node
  // views put `data-card-id`/`data-row-id`/`data-field-key` on every card, row
  // and field, so walking up from that element names the target.
  const target = document.elementFromPoint(domPos.left, domPos.top) as HTMLElement | null;

  if (target && view.dom.contains(target)) {
    const field = target.closest<HTMLElement>("[data-field-key]");
    const card = target.closest<HTMLElement>("[data-card-id]");
    const row = target.closest<HTMLElement>("[data-row-id]");

    // A field is the most specific: it belongs to a card and names its own key.
    if (field && card && field !== card && card.contains(field)) {
      const cardId = card.getAttribute("data-card-id");
      const fieldKey = field.getAttribute("data-field-key");
      if (cardId && fieldKey) return { kind: "field", id: cardId, fieldKey };
    }
    if (card) {
      const cardId = card.getAttribute("data-card-id");
      if (cardId) return { kind: "card", id: cardId };
    }
    if (row) {
      const rowId = row.getAttribute("data-row-id");
      if (rowId) return { kind: "row", id: rowId };
    }
  }
  return null;
}

/** The comment thread id of the range or spot the selection currently sits in, if any. */
export function getCommentThreadAtSelection(editor: Editor): string | null {
  const { state } = editor;
  const markType = state.schema.marks.comment;
  const spotType = state.schema.nodes.commentSpot;
  const { from, to, empty } = state.selection;
  if (empty && spotType) {
    // A caret right before or right after a spot belongs to that spot.
    for (const pos of [from, from - 1]) {
      const node = pos >= 0 ? state.doc.nodeAt(pos) : null;
      if (node && node.type === spotType) return (node.attrs.threadId as string) ?? null;
    }
  }
  let threadId: string | null = null;
  state.doc.nodesBetween(from, to, (node) => {
    if (node.type === spotType) {
      threadId = (node.attrs.threadId as string) ?? null;
      return false;
    }
    if (markType && node.isText) {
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

/** One comment thread's position in the document, for the per-section/block count. */
export type TCommentThreadLocation = {
  threadId: string;
  /** The `data-section-id` of the enclosing template section, when inside one. */
  sectionId?: string;
  /** The `data-block-id` of the enclosing data block, when inside one. */
  blockId?: string;
};

/**
 * Enumerate every rendered comment thread and the section/block that wraps it.
 * The DOM (not the doc JSON) is the source of truth here: data-block nodes are
 * atomic and their inner structure lives in the React view, so walking
 * `editor.view.dom` sees the rendered `data-section-id` / `data-block-id`
 * attributes directly. One entry per distinct thread id.
 */
export function getCommentThreadLocations(editor: Editor): TCommentThreadLocation[] {
  const root = viewDomOf(editor);
  if (!root) return [];
  const byThread = new Map<string, TCommentThreadLocation>();
  const anchors = root.querySelectorAll<HTMLElement>(COMMENT_THREAD_ANY_SELECTOR);
  anchors.forEach((anchor) => {
    const threadId = anchor.getAttribute(COMMENT_MARK_ATTRIBUTE);
    if (!threadId) return;
    const section = anchor.closest<HTMLElement>("[data-section-id]");
    const block = anchor.closest<HTMLElement>("[data-block-id]");
    const existing = byThread.get(threadId);
    if (!existing) {
      byThread.set(threadId, {
        threadId,
        sectionId: section?.getAttribute("data-section-id") ?? undefined,
        blockId: block?.getAttribute("data-block-id") ?? undefined,
      });
    } else {
      // A thread spanning multiple sections keeps its first location.
      existing.sectionId ||= section?.getAttribute("data-section-id") ?? undefined;
      existing.blockId ||= block?.getAttribute("data-block-id") ?? undefined;
    }
  });
  return Array.from(byThread.values());
}

/**
 * First ProseMirror position of every rendered thread (a spot node or the
 * first run of text carrying its mark), so the pane can order threads by
 * where they sit in the document. Uses the live doc, which holds the marks
 * even while the margin gutter is hidden.
 */
export function getCommentThreadPositions(editor: Editor): Record<string, number> {
  const positions: Record<string, number> = {};
  try {
    editor.state.doc.descendants((node, pos) => {
      const spotId = node.type.name === "commentSpot" ? (node.attrs.threadId as string | null) : null;
      if (spotId) {
        if (!(spotId in positions)) positions[spotId] = pos;
        return false;
      }
      if (!node.isText) return undefined;
      for (const mark of node.marks) {
        if (mark.type.name !== "comment") continue;
        const threadId = (mark.attrs.threadId as string | null) ?? null;
        if (threadId && !(threadId in positions)) positions[threadId] = pos;
      }
      return undefined;
    });
  } catch {
    // The view is briefly unmounted while an editor is recreated (Lock/Unlock).
  }
  return positions;
}

/**
 * Apply one thread's comment mark to the current selection.
 *
 * The transaction is tagged with {@link CORE_EDITOR_META.SKIP_ON_CHANGE} so
 * applying the highlight does not trigger the document's `onChange` (which would
 * persist the mark through the debounced body save before a comment exists). The
 * mark is committed by the comment path instead.
 */
export function setCommentThreadOnSelection(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  return editor.chain().setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true).focus().setCommentMark(threadId).run();
}

/** Context (prefix/suffix) around an arbitrary `[from, to]` range, for a fresh anchor. */
function getContextAround(editor: Editor, from: number, to: number): { prefix: string; suffix: string } {
  const { state } = editor;
  const size = state.doc.content.size;
  const textBefore = state.doc.textBetween(Math.max(0, from - 32), from, "\n", "\n");
  const textAfter = state.doc.textBetween(to, Math.min(size, to + 32), "\n", "\n");
  return { prefix: textBefore.slice(-32), suffix: textAfter.slice(0, 32) };
}

/** The anchor for one draft thread at its current (mapped) position, or null when gone. */
export type TCommentDraftAnchor = {
  threadId: string;
  kind: "range" | "spot";
  from: number;
  to: number;
  quotedText: string;
  prefix: string;
  suffix: string;
};

/** Read a draft's current range and derive its fresh quote/context from the document. */
export function getDraftCommentAnchor(editor: Editor, threadId: string): TCommentDraftAnchor | null {
  const draft = getDraftCommentThreads(editor).find((item) => item.threadId === threadId);
  if (!draft) return null;
  if (draft.kind === "spot") {
    const { prefix, suffix } = getContextAround(editor, draft.from, draft.from);
    return { threadId, kind: "spot", from: draft.from, to: draft.to, quotedText: "", prefix, suffix };
  }
  const quotedText = editor.state.doc.textBetween(draft.from, draft.to, "\n", "\n");
  const { prefix, suffix } = getContextAround(editor, draft.from, draft.to);
  return { threadId, kind: "range", from: draft.from, to: draft.to, quotedText, prefix, suffix };
}

/** Apply a comment mark over an explicit range (the range a draft sits on at post time). */
export function setCommentMarkOnRange(editor: Editor, threadId: string, from: number, to: number): boolean {
  if (!threadId || from >= to) return false;
  const markType = editor.state.schema.marks.comment;
  if (!markType) return false;
  const tr = editor.state.tr;
  tr.addMark(from, to, markType.create({ threadId }));
  tr.setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true);
  editor.view.dispatch(tr);
  return true;
}

/** Insert a zero-width comment spot node at an explicit position (posting a draft spot). */
export function insertCommentSpotAtPosition(editor: Editor, threadId: string, pos: number): boolean {
  if (!threadId) return false;
  const spotType = editor.state.schema.nodes.commentSpot;
  if (!spotType) return false;
  const tr = editor.state.tr;
  tr.insert(pos, spotType.create({ threadId }));
  tr.setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true);
  editor.view.dispatch(tr);
  return true;
}

/** Remove one thread's comment mark and spot marker from the whole document. */
export function removeCommentThread(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const view = viewOf(editor);
  if (!view) return false;
  const markType = editor.state.schema.marks.comment;
  const spotType = editor.state.schema.nodes.commentSpot;
  if (!markType && !spotType) return false;
  const tr = editor.state.tr;
  if (markType) tr.removeMark(0, editor.state.doc.content.size, markType.create({ threadId }));
  if (spotType) {
    const spots: number[] = [];
    editor.state.doc.descendants((node, pos) => {
      if (node.type === spotType && node.attrs.threadId === threadId) spots.push(pos);
    });
    // Delete from the end so earlier positions stay valid.
    for (let index = spots.length - 1; index >= 0; index -= 1) {
      const pos = spots[index];
      tr.delete(pos, pos + editor.state.doc.nodeAt(pos)!.nodeSize);
    }
  }
  tr.setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true);
  view.dispatch(tr);
  return true;
}

/**
 * Smooth-scroll the first rendered range of a thread into view. Returns whether
 * the thread has any rendered range at all.
 */
export function scrollToCommentThread(editor: Editor, threadId: string, behavior: ScrollBehavior = "smooth"): boolean {
  if (!threadId) return false;
  const mark = viewDomOf(editor)?.querySelector<HTMLElement>(commentThreadSelector(threadId));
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
  const marks = Array.from(viewDomOf(editor)?.querySelectorAll<HTMLElement>(commentThreadSelector(threadId)) ?? []);
  if (marks.length === 0) return false;
  marks.forEach((element) => element.classList.add(COMMENT_THREAD_FLASH_CLASS));
  window.setTimeout(() => {
    marks.forEach((element) => element.classList.remove(COMMENT_THREAD_FLASH_CLASS));
  }, duration);
  return true;
}

/**
 * Keep one thread marked active in the rendered document (the range and/or
 * spot highlighting while its bubble or pane row is hovered/focused).
 */
export function setActiveCommentThread(editor: Editor, threadId: string | null): void {
  viewDomOf(editor)
    ?.querySelectorAll<HTMLElement>(COMMENT_THREAD_ANY_SELECTOR)
    .forEach((anchor) => {
      const active = Boolean(threadId) && anchor.getAttribute(COMMENT_MARK_ATTRIBUTE) === threadId;
      anchor.classList.toggle(COMMENT_THREAD_ACTIVE_CLASS, active);
    });
}

/** Give rendered anchors the thread's accessible name (the host owns the author lookup). */
export function setCommentThreadAriaLabels(editor: Editor, labels: Record<string, string>): void {
  viewDomOf(editor)
    ?.querySelectorAll<HTMLElement>(COMMENT_THREAD_ANY_SELECTOR)
    .forEach((anchor) => {
      const threadId = anchor.getAttribute(COMMENT_MARK_ATTRIBUTE) ?? "";
      const label = labels[threadId];
      if (!label) return;
      anchor.setAttribute("aria-label", label);
    });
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
  // The classes live on DOM nodes, not in the document. While the margin
  // gutter is hidden there is no DOM to find them by, so the doc (whose marks
  // map positions to anchors) is walked and each anchor located by its position.
  try {
    const dom = viewDomOf(editor);
    if (!dom) return 0;
    const resolved = new Set(threadIds);
    const anchorsByThread = new Map<string, HTMLElement[]>();
    dom.querySelectorAll<HTMLElement>(COMMENT_THREAD_ANY_SELECTOR).forEach((anchor) => {
      const threadId = anchor.getAttribute(COMMENT_MARK_ATTRIBUTE) ?? "";
      if (!threadId) return;
      const list = anchorsByThread.get(threadId) ?? [];
      list.push(anchor);
      anchorsByThread.set(threadId, list);
    });
    const seen = new Set<string>();
    let restyled = 0;
    const restyle = (anchor: HTMLElement, threadId: string) => {
      seen.add(threadId);
      const shouldResolve = resolved.has(threadId);
      const currentlyResolved = anchor.classList.contains(COMMENT_THREAD_RESOLVED_CLASS);
      if (shouldResolve && !currentlyResolved) {
        anchor.classList.add(COMMENT_THREAD_RESOLVED_CLASS);
        restyled += 1;
      } else if (!shouldResolve && currentlyResolved) {
        anchor.classList.remove(COMMENT_THREAD_RESOLVED_CLASS);
        restyled += 1;
      }
    };
    editor.state.doc.descendants((node, pos) => {
      const spotId = node.type.name === "commentSpot" ? (node.attrs.threadId as string | null) : null;
      if (spotId) {
        try {
          const domNode = editor.view.nodeDOM(pos);
          if (domNode instanceof HTMLElement && domNode.getAttribute(COMMENT_MARK_ATTRIBUTE) === spotId) {
            restyle(domNode, spotId);
          }
        } catch {
          // nodeDOM throws for positions outside the rendered view.
        }
        return false;
      }
      if (!node.isText) return undefined;
      for (const mark of node.marks) {
        if (mark.type.name !== "comment") continue;
        const threadId = (mark.attrs.threadId as string | null) ?? null;
        if (!threadId) continue;
        try {
          const domNode = editor.view.nodeDOM(pos);
          if (domNode instanceof HTMLElement && domNode.getAttribute(COMMENT_MARK_ATTRIBUTE) === threadId) {
            restyle(domNode, threadId);
          }
        } catch {
          // nodeDOM throws for positions outside the rendered view.
        }
      }
      return undefined;
    });
    // Anchors the doc walk did not reach (a node view rendering the mark
    // outside the text positions) fall back to the selector lookup.
    anchorsByThread.forEach((anchors, threadId) => {
      if (seen.has(threadId)) return;
      const shouldResolve = resolved.has(threadId);
      anchors.forEach((anchor) => {
        const currentlyResolved = anchor.classList.contains(COMMENT_THREAD_RESOLVED_CLASS);
        if (shouldResolve && !currentlyResolved) {
          anchor.classList.add(COMMENT_THREAD_RESOLVED_CLASS);
          restyled += 1;
        } else if (!shouldResolve && currentlyResolved) {
          anchor.classList.remove(COMMENT_THREAD_RESOLVED_CLASS);
          restyled += 1;
        }
      });
    });
    if (restyled > 0) {
      // A no-op transaction tells listeners (the comment gutter) that the
      // resolved styling changed. It changes no content, so `onChange`/`onUpdate`
      // stay silent.
      const tr = editor.state.tr.setMeta(CORE_EDITOR_META.SKIP_ON_CHANGE, true);
      tr.setMeta(CORE_EDITOR_META.COMMENT_RESOLVED, true);
      editor.view.dispatch(tr);
    }
    return restyled;
  } catch {
    return 0;
  }
}

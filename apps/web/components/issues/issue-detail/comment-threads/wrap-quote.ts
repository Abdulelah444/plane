/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Comment-mark helpers for the description HTML.
 *
 * A comment highlight is a `<mark data-comment-thread-id="...">` wrapper around
 * a quoted range. {@link wrapQuotedRange} adds that wrapper without changing the
 * document's text (only inserting the mark tags), so the server-side
 * comment-marks endpoint accepts the result.
 */

import type { TCommentAnchorTarget } from "@plane/types";

export const COMMENT_MARK_TAG = "mark";
export const COMMENT_MARK_ATTR = "data-comment-thread-id";

const decodeEntity = (entity: string): string | null => {
  switch (entity) {
    case "&amp;":
      return "&";
    case "&lt;":
      return "<";
    case "&gt;":
      return ">";
    case "&quot;":
      return '"';
    case "&#39;":
    case "&apos;":
      return "'";
    case "&nbsp;":
      return " ";
    default:
      return null;
  }
};

type TRun = { start: number; end: number; textStart: number; text: string };

/**
 * Split the HTML into visible text runs (the characters between tags). Each run
 * records where its text begins in the source and in the concatenated visible
 * text, so a visible-text match can be mapped back to source offsets.
 */
function splitRuns(html: string): { runs: TRun[]; visibleText: string } {
  const runs: TRun[] = [];
  let visibleText = "";
  let i = 0;
  while (i < html.length) {
    if (html[i] === "<") {
      const close = html.indexOf(">", i);
      i = close === -1 ? html.length : close + 1;
      continue;
    }
    const runStart = i;
    const textStart = visibleText.length;
    let text = "";
    while (i < html.length && html[i] !== "<") {
      if (html[i] === "&") {
        const semi = html.indexOf(";", i);
        if (semi !== -1 && semi - i <= 10) {
          const decoded = decodeEntity(html.slice(i, semi + 1));
          if (decoded !== null) {
            text += decoded;
            i = semi + 1;
            continue;
          }
        }
      }
      text += html[i];
      i += 1;
    }
    runs.push({ start: runStart, end: i, textStart, text });
    visibleText += text;
  }
  return { runs, visibleText };
}

const commonPrefixLength = (a: string, b: string) => {
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i += 1;
  return i;
};
const commonSuffixLength = (a: string, b: string) => {
  let i = 0;
  while (i < a.length && i < b.length && a[a.length - 1 - i] === b[b.length - 1 - i]) i += 1;
  return i;
};

/** Pick the occurrence of the quote whose neighbours best match prefix/suffix. */
function findBestMatch(visibleText: string, quotedText: string, prefix: string, suffix: string): number {
  const candidates: number[] = [];
  let from = 0;
  while (from <= visibleText.length) {
    const found = visibleText.indexOf(quotedText, from);
    if (found === -1) break;
    candidates.push(found);
    from = found + 1;
  }
  if (candidates.length === 0) return -1;
  const score = (pos: number) => {
    const before = visibleText.slice(0, pos);
    const after = visibleText.slice(pos + quotedText.length);
    let total = 0;
    if (prefix) total += before.endsWith(prefix) ? prefix.length : commonSuffixLength(before, prefix);
    if (suffix) total += after.startsWith(suffix) ? suffix.length : commonPrefixLength(after, suffix);
    return total;
  };
  return candidates.reduce((top, pos) => (score(pos) > score(top) ? pos : top), candidates[0]);
}

/**
 * Wrap every visible text run that overlaps the quote in its own `<mark>`, so the
 * result stays valid even when the quote spans inline formatting or paragraphs.
 * Returns the original HTML when the quote cannot be located.
 *
 * When a structural {@link target} is given, the quote is located by that id
 * (`data-card-id` / `data-row-id` / `data-field-key`) instead of by text, and
 * every text node inside the matching element is wrapped. This is what lets the
 * anchor survive a regeneration that keeps the id — and go missing cleanly when
 * the id disappears.
 */
export function wrapQuotedRange(
  html: string,
  quotedText: string,
  threadId: string,
  prefix = "",
  suffix = "",
  target?: TCommentAnchorTarget
): string {
  if (!html || !quotedText || !threadId) return html;
  if (target) return wrapById(html, threadId, target);

  const { runs, visibleText } = splitRuns(html);
  const matchStart = findBestMatch(visibleText, quotedText, prefix, suffix);
  if (matchStart === -1) return html;
  const matchEnd = matchStart + quotedText.length;

  const open = `<${COMMENT_MARK_TAG} ${COMMENT_MARK_ATTR}="${threadId}">`;
  const close = `</${COMMENT_MARK_TAG}>`;

  // Build insertions at source offsets, then apply them right-to-left so earlier
  // offsets stay valid.
  const insertions: Array<{ at: number; text: string }> = [];
  for (const run of runs) {
    const runTextStart = run.textStart;
    const runTextEnd = run.textStart + run.text.length;
    const overlapStart = Math.max(matchStart, runTextStart);
    const overlapEnd = Math.min(matchEnd, runTextEnd);
    if (overlapStart >= overlapEnd) continue;
    // Translate the overlap back into source indices within this run. Runs are
    // pure text (entities decoded), so the offset is one-to-one except for
    // entities; walk the source counting visible characters to the boundary.
    const localStart = overlapStart - runTextStart;
    const localEnd = overlapEnd - runTextStart;
    const sourceStart = run.start + visibleOffsetInRun(html, run, localStart);
    const sourceEnd = run.start + visibleOffsetInRun(html, run, localEnd);
    insertions.push({ at: sourceStart, text: open });
    insertions.push({ at: sourceEnd, text: close });
  }
  if (insertions.length === 0) return html;

  insertions.sort((a, b) => b.at - a.at);
  let result = html;
  for (const { at, text } of insertions) {
    result = result.slice(0, at) + text + result.slice(at);
  }
  return result;
}

const escapeRe = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * The index just past the opening tag a structural target names, or -1. Our
 * renderer emits one of these attributes per card / row / field, deterministically,
 * so a plain string scan finds it without a DOM.
 */
function targetOpeningTag(target: TCommentAnchorTarget, html: string): number {
  let pattern: RegExp;
  if (target.kind === "card") {
    pattern = new RegExp(`<h3\\b[^>]*data-card-id="${escapeRe(target.id)}"[^>]*>`);
  } else if (target.kind === "row") {
    pattern = new RegExp(`<tr\\b[^>]*data-row-id="${escapeRe(target.id)}"[^>]*>`);
  } else {
    pattern = new RegExp(`<tr\\b[^>]*data-field-key="${escapeRe(target.fieldKey)}"[^>]*>`);
  }
  const match = pattern.exec(html);
  return match ? match.index + match[0].length : -1;
}

/** The index of the closing tag matching the element opened at `opening`, or -1. */
function targetClosingTag(target: TCommentAnchorTarget, html: string, opening: number): number {
  if (opening < 0) return -1;
  const closeTag = target.kind === "card" ? "</h3>" : "</tr>";
  return html.indexOf(closeTag, opening);
}

/**
 * Wrap all text inside the element a target names, by id. Pure string handling
 * (no DOM round-trip, so nothing but the inserted marks changes): the element
 * boundary is found by its opening/closing tags, then the same run-splitting
 * used for text quotes wraps each visible run inside it. A target whose id is
 * gone returns the original HTML, and text already inside a mark is not wrapped
 * again.
 */
function wrapById(html: string, threadId: string, target: TCommentAnchorTarget): string {
  const opening = targetOpeningTag(target, html);
  const closing = targetClosingTag(target, html, opening);
  if (opening < 0 || closing < 0) return html;

  const inner = html.slice(opening, closing);
  const open = `<${COMMENT_MARK_TAG} ${COMMENT_MARK_ATTR}="${threadId}">`;
  const close = `</${COMMENT_MARK_TAG}>`;

  const { runs } = splitRuns(inner);
  const insertions: Array<{ at: number; text: string }> = [];
  for (const run of runs) {
    if (!run.text.trim()) continue;
    // A run that already lies inside a comment mark is left alone: it is the
    // same thread or a nested anchor that must not be wrapped twice.
    const prefixBeforeRun = inner.slice(0, run.start);
    const openMarks = (prefixBeforeRun.match(new RegExp(COMMENT_MARK_TAG, "g")) || []).length;
    const closeMarks = (prefixBeforeRun.match(new RegExp(`/${COMMENT_MARK_TAG}`, "g")) || []).length;
    if (openMarks > closeMarks) continue;
    insertions.push({ at: run.start, text: open });
    insertions.push({ at: run.end, text: close });
  }
  if (insertions.length === 0) return html;
  insertions.sort((a, b) => b.at - a.at);
  let wrapped = inner;
  for (const { at, text } of insertions) {
    wrapped = wrapped.slice(0, at) + text + wrapped.slice(at);
  }
  return html.slice(0, opening) + wrapped + html.slice(closing);
}

/**
 * Whether the quoted text is still present in the description's visible text.
 * Used to decide orphan status: a thread whose quoted text can no longer be found
 * (the mark and the text were changed/deleted) is orphaned, while a thread whose
 * mark was lost but text still matches is not.
 */
export function quotedTextPresent(html: string, quotedText: string): boolean {
  if (!html || !quotedText) return false;
  const { visibleText } = splitRuns(html);
  return visibleText.includes(quotedText);
}

/**
 * Whether the element a structural target names is still in the document. For an
 * id-anchored thread, orphan status is decided by the id's presence, not the
 * text: a regeneration that keeps the id keeps the anchor, one that drops it
 * orphans the thread.
 */
export function targetPresent(html: string, target: TCommentAnchorTarget): boolean {
  if (!html || !target) return false;
  const opening = targetOpeningTag(target, html);
  return opening >= 0 && targetClosingTag(target, html, opening) >= 0;
}

/**
 * Re-apply id-anchored comment marks into freshly regenerated HTML.
 *
 * The regeneration flow replaces a section's body wholesale, which drops every
 * mark. For each `<mark data-comment-thread-id>` in the *old* body whose element
 * carries a card/row/field id that still exists in the *new* body (the id
 * survived regeneration), the mark is re-applied at that id. Ids the model
 * dropped are left unmapped — the thread orphan path reports them. Returns the
 * new body with the surviving anchors re-applied.
 */
export function reapplyTargetMarks(oldHtml: string, newHtml: string): string {
  let result = newHtml;
  // Walk the old body's marks; each carries a thread id, and the surrounding
  // element carries the stable target id when the anchor was made on a block.
  const markPattern = /<mark data-comment-thread-id="([^"]+)">([\s\S]*?)<\/mark>/g;
  let match: RegExpExecArray | null;
  while ((match = markPattern.exec(oldHtml)) !== null) {
    const threadId = match[1];
    const target = targetFromMarkedHtml(oldHtml, match.index);
    if (!target) continue;
    // The id survived regeneration: re-anchor the new body to it.
    if (targetPresent(result, target)) {
      result = wrapById(result, threadId, target);
    }
  }
  return result;
}

/** Infer the structural target a mark sits inside, from its position in old HTML. */
function targetFromMarkedHtml(html: string, markIndex: number): TCommentAnchorTarget | null {
  const before = html.slice(0, markIndex);
  // The nearest card, row, or field attribute before the mark names the target.
  const card = lastIndexOfAttr(before, "data-card-id");
  const row = lastIndexOfAttr(before, "data-row-id");
  const field = lastIndexOfAttr(before, "data-field-key");
  const candidates = [card, row, field].filter((c) => c !== null) as Array<{
    index: number;
    value: string;
    kind: string;
  }>;
  if (candidates.length === 0) return null;
  candidates.sort((a, b) => b.index - a.index);
  const nearest = candidates[0];
  if (nearest.kind === "card") return { kind: "card", id: nearest.value };
  if (nearest.kind === "row") return { kind: "row", id: nearest.value };
  // A field: its own key plus the nearest enclosing card id.
  const cardForField = lastIndexOfAttr(before, "data-card-id");
  if (cardForField) return { kind: "field", id: cardForField.value, fieldKey: nearest.value };
  return { kind: "field", id: "", fieldKey: nearest.value };
}

function lastIndexOfAttr(html: string, attr: string): { index: number; value: string; kind: string } | null {
  const pattern = new RegExp(`${attr}="([^"]*)"`, "g");
  let found: RegExpExecArray | null;
  let last: { index: number; value: string; kind: string } | null = null;
  while ((found = pattern.exec(html)) !== null) {
    if (attr === "data-card-id") last = { index: found.index, value: found[1], kind: "card" };
    else if (attr === "data-row-id") last = { index: found.index, value: found[1], kind: "row" };
    else last = { index: found.index, value: found[1], kind: "field" };
  }
  return last;
}

/** Map a visible-character offset within a run to its source offset. */
function visibleOffsetInRun(html: string, run: TRun, visibleOffset: number): number {
  if (visibleOffset <= 0) return 0;
  if (visibleOffset >= run.text.length) return run.end - run.start;
  let seen = 0;
  let i = run.start;
  while (i < run.end && seen < visibleOffset) {
    if (html[i] === "&") {
      const semi = html.indexOf(";", i);
      if (semi !== -1 && semi < run.end && semi - i <= 10) {
        const decoded = decodeEntity(html.slice(i, semi + 1));
        if (decoded !== null) {
          const advance = Math.min(decoded.length, visibleOffset - seen);
          seen += advance;
          i = semi + 1;
          continue;
        }
      }
    }
    seen += 1;
    i += 1;
  }
  return i - run.start;
}

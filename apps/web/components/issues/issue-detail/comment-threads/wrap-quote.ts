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
 */
export function wrapQuotedRange(html: string, quotedText: string, threadId: string, prefix = "", suffix = ""): string {
  if (!html || !quotedText || !threadId) return html;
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

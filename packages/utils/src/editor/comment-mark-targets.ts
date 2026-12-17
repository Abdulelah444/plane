/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The range rules for comment marks, shared by every surface.
 *
 * A comment mark is a `<mark data-comment-thread-id>` (or the equivalent
 * ProseMirror mark) wrapped around a quoted range. Which range gets wrapped is
 * decided here, once, for both the HTML documents the API stores and the
 * collaborative page bodies the live server owns:
 *
 * * the quote is found in the visible text, and
 * * text that already sits inside a mark is never wrapped again.
 *
 * Those two rules are what make "repeat the request" harmless and "quote no
 * longer there" a reportable fact rather than a guess.
 */

/** A range to anchor: the thread id, the quote, and a little context. */
export type CommentMarkTarget = {
  threadId: string;
  quotedText: string;
  prefix?: string;
  suffix?: string;
};

/** One stretch of visible text, with where it starts in the whole document. */
export type CommentMarkRun<T> = {
  /** The caller's own object (a text node, an index, …). */
  source: T;
  /** Offset of `text` inside the document's visible text. */
  start: number;
  /** Text of the run. */
  text: string;
  /** True when the run is already inside a mark and must not be wrapped. */
  anchored: boolean;
};

/**
 * Where `quotedText` sits in `visible`, preferring the occurrence whose
 * neighbours match the stored prefix/suffix. `null` when it is not there.
 */
export function findQuotedRange(visible: string, quotedText: string, prefix = "", suffix = ""): number | null {
  const candidates: number[] = [];
  let from = 0;
  while (from <= visible.length) {
    const found = visible.indexOf(quotedText, from);
    if (found === -1) break;
    candidates.push(found);
    from = found + 1;
  }
  if (candidates.length === 0) return null;
  if (candidates.length === 1) return candidates[0];

  const score = (position: number) => {
    const before = visible.slice(0, position);
    const after = visible.slice(position + quotedText.length);
    let total = 0;
    if (prefix) total += commonSuffixLength(before, prefix);
    if (suffix) total += commonPrefixLength(after, suffix);
    return total;
  };
  return candidates.reduce((best, position) => (score(position) > score(best) ? position : best), candidates[0]);
}

/**
 * The runs one target's quote overlaps, as offsets relative to each run.
 *
 * Runs that are already anchored are skipped, so a target can never wrap text
 * twice; a target whose quote is missing (or sits only inside existing marks)
 * returns no overlaps.
 */
export function overlapsForTarget<T>(
  runs: CommentMarkRun<T>[],
  target: CommentMarkTarget
): { run: number; from: number; to: number }[] {
  const visible = runs.map((run) => run.text).join("");
  const start = findQuotedRange(visible, target.quotedText, target.prefix, target.suffix);
  if (start === null) return [];
  const end = start + target.quotedText.length;

  const overlaps: { run: number; from: number; to: number }[] = [];
  runs.forEach((run, index) => {
    if (run.anchored) return;
    const from = Math.max(start, run.start);
    const to = Math.min(end, run.start + run.text.length);
    if (from < to) overlaps.push({ run: index, from: from - run.start, to: to - run.start });
  });
  return overlaps;
}

function commonPrefixLength(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  let index = 0;
  while (index < limit && a[index] === b[index]) index += 1;
  return index;
}

function commonSuffixLength(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  let index = 0;
  while (index < limit && a[a.length - 1 - index] === b[b.length - 1 - index]) index += 1;
  return index;
}

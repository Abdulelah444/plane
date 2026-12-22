/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Caret-aware trigger detection for the Copilot composer.
 *
 * A trigger is a ``@`` or ``/`` immediately before the caret, followed by zero
 * or more non-whitespace characters (the query). Detecting from the caret — not
 * the whole value — means a ``@`` or ``/`` typed mid-message opens the right
 * picker, while one typed earlier in a finished sentence does not.
 */

export type TComposerTrigger = {
  /** The sigil that opened the picker. */
  sigil: "@" | "/";
  /** The text between the sigil and the caret, never containing whitespace. */
  query: string;
  /** Index of the sigil in the full value (start of the range to replace). */
  start: number;
  /** The caret index (end of the range to replace). */
  end: number;
};

/** The ``@``/``/`` token ending exactly at the caret, or ``null`` when none. */
export function matchTrigger(value: string, caret: number): TComposerTrigger | null {
  if (caret < 0 || caret > value.length) return null;
  const before = value.slice(0, caret);
  // A trigger must sit at a word boundary: start of string or after whitespace.
  const match = /(?:^|\s)([@/])([^\s@/]*)$/.exec(before);
  if (!match) return null;
  const sigil = match[1] as "@" | "/";
  const query = match[2];
  const start = caret - query.length - 1;
  return { sigil, query, start, end: caret };
}

/**
 * Replace the ``@query`` / ``/query`` token at ``trigger`` with ``replacement``
 * and return the new value. The caret should land at ``trigger.start +
 * replacement.length``.
 */
export function replaceTrigger(value: string, trigger: TComposerTrigger, replacement: string): string {
  return value.slice(0, trigger.start) + replacement + value.slice(trigger.end);
}

/**
 * The text a mention contributes inside the message, e.g. ``OWNIT-12``. Uses the
 * short identifier when one exists, otherwise the title. The ``@`` prefix is left
 * to the chip icon and the context layer — a bare token keeps a freshly-inserted
 * mention from being re-read as a new ``@`` trigger by the caret detection.
 */
export function mentionToken(mention: { label?: string; title: string }): string {
  return mention.label ?? mention.title;
}

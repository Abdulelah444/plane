/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * A document outline and first page for the Copilot's screen context.
 *
 * Mirrors the backend outline (``copilot_text.outline_of``): every Markdown
 * heading gets a stable ``id`` (``h1``, ``h2``… in document order), its level,
 * its character size and an ``empty`` flag. This is what a vault file's context
 * layer carries so the model knows the document's shape — and can page any
 * heading with ``vault_read_file`` — without shipping the whole body.
 */
export type TDocumentOutlineEntry = {
  /** Stable id (``h1``, ``h2``…), what ``vault_read_file`` accepts as ``section``. */
  id: string;
  /** The heading's own text, trimmed of Markdown emphasis markers. */
  heading: string;
  /** Heading level 1–6. */
  level: number;
  /** Approximate characters under this heading (until the next same/higher heading). */
  size: number;
  /** True when the heading has no content beyond its own line. */
  empty: boolean;
};

const HEADING_LINE_RE = /^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$/;
const FENCE_RE = /^[ \t]*(```|~~~)/;

const collapseSpace = (value: string): string =>
  value
    .replace(/[ \t\r\n\f\v]+/g, " ")
    .replace(/\u00a0/g, " ")
    .trim();

const headingName = (raw: string): string => collapseSpace(raw.replace(/[*_`~]+/g, ""));

/** The first ``maxChars`` characters of a document's text. */
export const firstPageOf = (text: string | null | undefined, maxChars: number): string => {
  if (!text) return "";
  return text.slice(0, maxChars);
};

/**
 * Every Markdown heading with its id, level, size and emptiness — matching the
 * backend's ``outline_of`` so a ``section`` id lines up exactly with what
 * ``vault_read_file`` will return.
 */
export const documentOutline = (text: string | null | undefined): TDocumentOutlineEntry[] => {
  if (!text) return [];
  const normalized = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const lines = normalized.split("\n");
  const headings: { heading: string; level: number; start: number; lineEnd: number }[] = [];
  let offset = 0;
  let inFence = false;
  for (const line of lines) {
    const trimmed = line.replace(/\s+$/, "");
    // ``` or ~~~ toggles a fenced block; headings inside code are not headings.
    if (FENCE_RE.test(trimmed)) {
      inFence = !inFence;
      offset += line.length + 1;
      continue;
    }
    if (!inFence) {
      const match = HEADING_LINE_RE.exec(trimmed);
      if (match) {
        const name = headingName(match[2]);
        if (name) {
          headings.push({ heading: name, level: match[1].length, start: offset, lineEnd: offset + line.length });
        }
      }
    }
    offset += line.length + 1;
  }

  return headings.map((heading, index) => {
    let end = normalized.length;
    for (const following of headings.slice(index + 1)) {
      if (following.level <= heading.level) {
        end = following.start;
        break;
      }
    }
    const size = Math.max(0, end - heading.start);
    const body = normalized.slice(heading.lineEnd, end);
    return {
      id: `h${index + 1}`,
      heading: heading.heading,
      level: heading.level,
      size,
      empty: !body.trim(),
    };
  });
};

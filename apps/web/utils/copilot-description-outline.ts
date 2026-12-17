/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TDescriptionOutlineEntry = {
  /** Heading level 1–6. */
  level: number;
  /** The heading's own text, trimmed. */
  heading: string;
  /** Rough size in characters of the text under this heading (until the next heading). */
  size: number;
};

/**
 * A compact outline of an HTML description's headings with their approximate
 * sizes — enough for the Copilot's screen context to know the shape of a work
 * item's body without shipping the body itself. Mirrors the backend outline
 * (``copilot_text.outline_of``), but client-side and summary-only.
 */
export const descriptionOutline = (html: string | undefined | null): TDescriptionOutlineEntry[] => {
  if (!html || typeof DOMParser === "undefined") return [];
  const doc = new DOMParser().parseFromString(html, "text/html");
  const sections: TDescriptionOutlineEntry[] = [];
  let current: TDescriptionOutlineEntry | null = null;

  const walk = (node: Node): void => {
    for (const child of Array.from(node.childNodes)) {
      if (child.nodeType === Node.ELEMENT_NODE) {
        const tag = (child as Element).tagName.toLowerCase();
        if (/^h[1-6]$/.test(tag)) {
          if (current) sections.push(current);
          current = {
            level: Number(tag.charAt(1)),
            heading: (child.textContent ?? "").trim(),
            size: 0,
          };
        } else {
          walk(child);
        }
      } else if (child.nodeType === Node.TEXT_NODE && current) {
        current.size += (child.textContent ?? "").trim().length;
      }
    }
  };
  walk(doc.body);
  if (current) sections.push(current);
  return sections.filter((section) => section.heading.length > 0);
};

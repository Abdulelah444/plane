/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TProjectTemplateSection } from "@plane/types";

export const escapeHtml = (text: string): string =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const escapeAttr = (text: string): string => escapeHtml(text).replace(/"/g, "&quot;");

/**
 * Injects the section prompt back onto the first paragraph of generated body
 * HTML so a filled section can still be regenerated per-section later (the hint
 * is what the regenerate control reads as the prompt).
 */
export function injectSectionHint(html: string, hint: string): string {
  const trimmed = hint.trim();
  if (!trimmed) return html;
  const attr = ` data-hint="${escapeAttr(trimmed)}"`;
  return html.replace(/<p\b/, (match) => `${match}${attr}`);
}

/**
 * Render template sections as plain headings with an empty body, plus a
 * `data-hint` on the body paragraph. The hint is a greyed placeholder shown
 * only while the body is empty — it is not saved as content, so an untouched
 * section saves as a heading plus an empty paragraph.
 */
export function templateSectionsToHtml(sections: TProjectTemplateSection[]): string {
  return sections
    .map((section) => {
      const heading = section.heading.trim();
      const hint = section.prompt.trim();
      const hintAttr = hint ? ` data-hint="${escapeAttr(hint)}"` : "";
      return `<h2>${escapeHtml(heading)}</h2><p${hintAttr}></p>`;
    })
    .join("");
}

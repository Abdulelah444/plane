/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TProjectTemplate } from "@plane/types";

export const escapeHtml = (text: string): string =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export const escapeAttr = (text: string): string => escapeHtml(text).replace(/"/g, "&quot;");
/**
 * Render a template as ``templateSection`` nodes: each section is a
 * ``<section>`` carrying only the template id + section id + status, wrapping an
 * ``<h2>`` (the heading) and an empty body. No prompt, rules or hint text is ever
 * written into the document — the prompt lives in the template DB row.
 */
export function templateSectionsToHtml(template: TProjectTemplate): string {
  return template.sections
    .map((section) => {
      const heading = (section.heading || "").trim();
      const sectionId = section.key || section.id || `${section.order ?? 0}`;
      return (
        `<section data-template-section="true" data-template-id="${escapeAttr(template.id)}" ` +
        `data-section-id="${escapeAttr(String(sectionId))}" data-status="empty">` +
        `<h2>${escapeHtml(heading)}</h2><p></p></section>`
      );
    })
    .join("");
}

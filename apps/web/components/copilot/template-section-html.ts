/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TProjectTemplateSection } from "@plane/types";

export const escapeHtml = (text: string): string =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/**
 * Render template sections as plain headings with a hint paragraph under each —
 * the structure the user fills in, with no custom bordered blocks.
 */
export function templateSectionsToHtml(sections: TProjectTemplateSection[]): string {
  return sections
    .map((section) => {
      const heading = section.heading.trim();
      const hint = section.prompt.trim();
      // The hint doubles as the placeholder: the user replaces it with the
      // real content, or it is overwritten by "fill from document".
      const body = hint ? `<p>${escapeHtml(hint)}</p>` : "<p></p>";
      return `<h2>${escapeHtml(heading)}</h2>${body}`;
    })
    .join("");
}

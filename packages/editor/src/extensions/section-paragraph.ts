/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Paragraph } from "@tiptap/extension-paragraph";

/**
 * The paragraph, extended to carry an optional ``hint`` attribute (serialized
 * as ``data-hint``). A template section body uses it to show a greyed
 * placeholder while the paragraph is empty — without the hint becoming body
 * text, so an untouched section saves as a heading plus an empty paragraph.
 */
export const SectionHintParagraph = Paragraph.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      hint: {
        default: null,
        parseHTML: (element: HTMLElement) => element.getAttribute("data-hint") || null,
        renderHTML: (attributes: { hint?: string | null }) =>
          attributes.hint ? { "data-hint": attributes.hint } : null,
      },
    };
  },
});

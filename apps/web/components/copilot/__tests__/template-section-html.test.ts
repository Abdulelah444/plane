/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { templateSectionsToHtml } from "../template-section-html";

describe("templateSectionsToHtml", () => {
  it("never leaks prompt text and emits exactly N section nodes with N headings", () => {
    const template = {
      id: 'tpl"<x>',
      name: "T",
      icon: "",
      kind: "task" as const,
      is_default: false,
      sort_order: 0,
      created_at: "",
      updated_at: "",
      sections: [
        {
          key: "what",
          heading: "What & Why",
          prompt: 'RULES "- [ ]" <tag> \n| table | row |',
          order: 0,
        },
        { key: "tests", heading: "Tests", prompt: "bad - [ ] stuff --- |", order: 1 },
      ],
    };

    const html = templateSectionsToHtml(template);

    // No prompt text, no markdown table, no checklist fragments.
    expect(html).not.toContain("RULES");
    expect(html).not.toContain("[ ]");
    expect(html).not.toContain("| table |");
    expect(html).not.toContain("<tag>");

    // Exactly N section nodes, each with an h2.
    expect((html.match(/data-template-section="true"/g) || []).length).toBe(2);
    expect((html.match(/<h2>/g) || []).length).toBe(2);

    // Hostile attribute values are escaped, not broken out.
    expect(html).toContain('data-template-id="tpl&quot;&lt;x&gt;"');
    expect(html).toContain('data-section-id="what"');
    expect(html).toContain("<h2>What &amp; Why</h2>");
    expect(html).toContain('data-status="empty"');
  });
});

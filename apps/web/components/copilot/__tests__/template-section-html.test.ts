/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { mergeGeneratedSections, templateSectionsToHtml } from "../template-section-html";
import type { TGenerationRun } from "@plane/services";

const section = (over: Record<string, unknown>) => ({
  key: "what",
  heading: "What & Why",
  order: 0,
  status: "done",
  html: "<p>generated body</p>",
  markdown: "",
  error: "",
  attempts: 1,
  elapsed_ms: 1,
  ...over,
});

const run = (sections: ReturnType<typeof section>[]): TGenerationRun =>
  ({
    id: "r",
    status: "done",
    provider: "",
    model: "",
    source_name: "",
    source_chars: 0,
    source_truncated: false,
    source_limit: 0,
    error: "",
    sections,
  }) as TGenerationRun;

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

describe("mergeGeneratedSections", () => {
  it("keeps free text at the top and a typed section's body unless replaced", () => {
    const current =
      "<p>My intro</p>" +
      '<section data-template-section="true" data-template-id="t" data-section-id="what" data-status="empty">' +
      "<h2>What &amp; Why</h2><p>my typed text</p></section>";
    const merged = mergeGeneratedSections(current, run([section({})]), "t", {}, {});
    expect(merged.indexOf("<p>My intro</p>")).toBeLessThan(merged.indexOf("<section"));
    expect(merged).toContain("<p>my typed text</p>");
    expect(merged).not.toContain("generated body");
  });

  it("replaces a typed section's body when useGenerated is set", () => {
    const current =
      '<section data-template-section="true" data-template-id="t" data-section-id="what" data-status="empty">' +
      "<h2>What &amp; Why</h2><p>my typed text</p></section>";
    const merged = mergeGeneratedSections(current, run([section({})]), "t", { what: true }, {});
    expect(merged).toContain("generated body");
    expect(merged).not.toContain("my typed text");
  });

  it("keeps a discarded section as an empty section with its placeholder", () => {
    const merged = mergeGeneratedSections("", run([section({})]), "t", {}, { what: true });
    expect(merged).toContain('data-status="empty"');
    expect(merged).toContain("<h2>What &amp; Why</h2><p></p>");
    expect(merged).not.toContain("generated body");
  });

  it("keeps a failed section as an empty section marked failed", () => {
    const merged = mergeGeneratedSections("", run([section({ status: "failed", error: "boom" })]), "t", {}, {});
    expect(merged).toContain('data-status="failed"');
    expect(merged).toContain("<p></p>");
    expect(merged).not.toContain("boom");
  });

  it("takes the generated draft for an empty section the user did not type in", () => {
    const current =
      '<section data-template-section="true" data-template-id="t" data-section-id="what" data-status="empty">' +
      '<h2 class="editor-heading-block" data-id="x">What &amp; Why</h2><p class="editor-paragraph-block" data-id="y"></p></section>';
    const merged = mergeGeneratedSections(current, run([section({})]), "t", {}, {});
    expect(merged).toContain("generated body");
  });
});

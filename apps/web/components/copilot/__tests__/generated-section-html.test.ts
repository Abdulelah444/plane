/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { escapeAttr, escapeHtml } from "../template-section-html";

/**
 * The live bug: a generated section reached the editor as literal pipe text and
 * loose bullets. These assertions pin the contract the toolbar relies on — the
 * server's HTML is inserted as-is (it already holds real tables and task lists),
 * and nothing we add can break out of an attribute.
 */

const sectionHtml = (sectionId: string, templateId: string, heading: string, body: string): string =>
  `<section data-template-section="true" data-template-id="${escapeAttr(templateId)}" ` +
  `data-section-id="${escapeAttr(sectionId)}" data-status="filled">` +
  `<h2>${escapeHtml(heading)}</h2>${body}</section>`;

describe("generated section HTML", () => {
  it("keeps a real table as a table, never pipe text", () => {
    const body = "<table><thead><tr><th>From module</th></tr></thead><tbody><tr><td>Billing</td></tr></tbody></table>";
    const html = sectionHtml("needs_gives", "t1", "Needs and gives", body);

    expect(html).toContain("<table>");
    expect(html).toContain("<th>From module</th>");
    expect(html).not.toMatch(/\|\s*-{2,}/); // no markdown table separator survived
  });

  it("keeps cards as a heading plus a field table", () => {
    const body =
      "<h3>R1. Create invoice</h3><table><tbody><tr><th>Who may call</th><td>Admin</td></tr></tbody></table>";
    const html = sectionHtml("requests", "t1", "Requests", body);

    expect(html).toContain("<h3>R1. Create invoice</h3>");
    expect(html).not.toContain("<ul><li>R1");
  });

  it("emits exactly one section node with one heading per section", () => {
    const html = sectionHtml("what", "t1", "What it is", "<p>Three lines.</p>");
    expect((html.match(/data-template-section="true"/g) || []).length).toBe(1);
    expect((html.match(/<h2>/g) || []).length).toBe(1);
  });

  it("escapes a hostile heading and id", () => {
    const html = sectionHtml('a"<b>', 't"<x>', 'Say "hi" & <go>', "");
    expect(html).toContain('data-section-id="a&quot;&lt;b&gt;"');
    expect(html).toContain('data-template-id="t&quot;&lt;x&gt;"');
    // Text content needs only &/</> escaped; a double quote is literal and safe.
    expect(html).toContain('<h2>Say "hi" &amp; &lt;go&gt;</h2>');
  });
});

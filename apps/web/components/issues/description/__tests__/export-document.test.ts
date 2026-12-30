/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { stripCommentMarks } from "@plane/utils";
// local imports
import { documentToMarkdown, documentToStandaloneHtml, downloadText, exportFileName } from "../export-document";

describe("export file names", () => {
  it("turns a title into a safe stem", () => {
    expect(exportFileName("Tenancy test 4", "md")).toBe("tenancy-test-4.md");
    expect(exportFileName("Module: design / doc", "html")).toBe("module-design-doc.html");
  });

  it("falls back when the title is empty", () => {
    expect(exportFileName("", "md")).toBe("document.md");
    expect(exportFileName("!!!", "md")).toBe("document.md");
  });
});

describe("standalone HTML", () => {
  const html =
    "<h2>What it is</h2><table><thead><tr><th>From</th></tr></thead><tbody><tr><td>Billing</td></tr></tbody></table>";

  it("wraps the document with a doctype, title and stylesheet", () => {
    const out = documentToStandaloneHtml({ title: "Tenancy", html });
    expect(out.startsWith("<!doctype html>")).toBe(true);
    expect(out).toContain("<title>Tenancy</title>");
    expect(out).toContain("<style>");
    // The content is inlined, so the file stands alone.
    expect(out).toContain("<table>");
    expect(out).toContain("<td>Billing</td>");
  });

  it("styles task lists and tables so they survive on their own", () => {
    const out = documentToStandaloneHtml({ title: "T", html: "" });
    expect(out).toContain('ul[data-type="taskList"]');
    expect(out).toContain("thead th");
  });

  it("escapes the title", () => {
    const out = documentToStandaloneHtml({ title: "<script>x</script>", html: "" });
    expect(out).not.toContain("<script>");
    expect(out).toContain("&lt;script&gt;");
  });

  it("never adds a script tag", () => {
    const withSource = documentToStandaloneHtml({
      title: "T",
      html: "<pre><code>&lt;script&gt;alert(1)&lt;/script&gt;</code></pre>",
    });
    expect(withSource).not.toMatch(/<script[\s>]/i);
  });

  it("handles an empty document", () => {
    expect(documentToStandaloneHtml({ title: "T", html: "" })).toContain("<p></p>");
  });

  it("strips comment marks from the exported HTML", () => {
    const out = documentToStandaloneHtml({
      title: "T",
      html: '<p>Hello <mark data-comment-thread-id="thread-1">world</mark></p>',
    });
    expect(out).toContain("<p>Hello world</p>");
    expect(out).not.toContain("comment-thread-id");
    expect(out).not.toContain("<mark");
  });
});

describe("Markdown export", () => {
  it("converts headings, tables and checkboxes", () => {
    const html =
      "<h2>Tests</h2><table><thead><tr><th>Request</th></tr></thead><tbody><tr><td>R1</td></tr></tbody></table>" +
      '<ul data-type="taskList"><li data-type="taskItem" data-checked="false"><label><input type="checkbox"><span></span></label><div><p>Do a thing</p></div></li></ul>';

    const markdown = documentToMarkdown(html);

    expect(markdown).toContain("## Tests");
    expect(markdown).toContain("| Request |");
    // remark-stringify writes a GFM checkbox, with the label on the next line.
    expect(markdown).toMatch(/^[*-] \[ \]$/m);
    expect(markdown).toContain("Do a thing");
  });

  it("uses the injected converter so the app has one Markdown implementation", () => {
    let called = 0;
    documentToMarkdown("<p>x</p>", () => {
      called += 1;
      return "x";
    });
    expect(called).toBe(1);
  });

  it("strips comment marks from Markdown export but keeps the text and other marks", () => {
    const markdown = documentToMarkdown(
      '<p>Hello <mark data-comment-thread-id="thread-1">world</mark> <strong>again</strong></p>'
    );
    expect(markdown).toContain("Hello world");
    expect(markdown).toContain("**again**");
    expect(markdown).not.toContain("thread-1");
    expect(markdown).not.toContain("data-comment-thread-id");
  });
});

describe("stripCommentMarks", () => {
  it("unwraps nested comment marks and keeps plain mark tags", () => {
    const html =
      '<p><mark><span>a</span></mark> <mark data-comment-thread-id="a">b<mark data-comment-thread-id="b">c</mark></mark></p>';
    const stripped = stripCommentMarks(html);
    expect(stripped).not.toContain("data-comment-thread-id");
    expect(stripped).toContain("<mark><span>a</span></mark>");
    expect(stripped).toContain("bc");
  });

  it("drops comment-spot nodes too, keeping the text around them", () => {
    const html =
      '<p>Before <comment-spot data-comment-thread-id="s-1"></comment-spot>after <mark data-comment-thread-id="t">word</mark></p>';
    const stripped = stripCommentMarks(html);
    expect(stripped).toBe("<p>Before after word</p>");
  });
});

/** @vitest-environment jsdom */
describe("downloading", () => {
  it("creates and revokes a blob URL", () => {
    const created: string[] = [];
    const revoked: string[] = [];
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = () => {
      created.push("blob:x");
      return "blob:x";
    };
    URL.revokeObjectURL = (url: string) => {
      revoked.push(url);
    };
    try {
      downloadText({ filename: "a.md", text: "# hi", mime: "text/markdown" });
      expect(created.length).toBe(1);
      // The URL is released, so a big export does not leak.
      expect(revoked).toEqual(["blob:x"]);
    } finally {
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import type { TAICopilotToolResult } from "@plane/types";
import {
  answerDocument,
  answerHtml,
  answerProseMirror,
  answerTitle,
  parseAnswerMarkdown,
} from "../copilot-answer-document";

const results: TAICopilotToolResult[] = [
  {
    id: "r1",
    tool: "search_work_items",
    result: {
      work_items: [{ id: "i1", identifier: "OWNIT-12", name: "Rename the plan", state_name: "Todo" }],
    },
    arguments: { project_id: "p1" },
  },
];

const resolve = (ref?: string) => (ref === "p1" || ref === undefined ? "p1" : undefined);

const document = () =>
  answerDocument({
    workspaceSlug: "acme",
    content:
      "# Billing rename\n\nTwo items **are open**:\n\n- OWNIT-12\n- one more\n\n| A | B |\n| --- | --- |\n| 1 | 2 |",
    results,
    resolveProjectId: resolve,
    fallbackTitle: "Copilot answer",
    includeSources: true,
  });

describe("parseAnswerMarkdown", () => {
  it("reads headings, paragraphs, lists and tables", () => {
    const parsed = parseAnswerMarkdown(
      "# Title\n\nA **bold** line\n\n- one\n- two\n\n1. first\n\n```\ncode here\n```\n\n| H1 | H2 |\n| --- | --- |\n| a | b |"
    );
    expect(parsed.map((block) => block.type)).toEqual(["heading", "paragraph", "bullet", "ordered", "code", "table"]);
    const paragraph = parsed[1];
    expect(paragraph.type === "paragraph" && paragraph.inline).toEqual([
      { text: "A " },
      { text: "bold", bold: true },
      { text: " line" },
    ]);
  });
});

describe("answerTitle", () => {
  it("uses the first non-empty line and trims a long one", () => {
    expect(answerTitle("\n# Billing rename\nmore", "Fallback")).toBe("Billing rename");
    expect(answerTitle("", "Fallback")).toBe("Fallback");
    expect(answerTitle("x".repeat(120), "Fallback")).toHaveLength(78);
  });
});

describe("answerDocument", () => {
  it("puts the answer's work items and sources into the document", () => {
    const doc = document();
    expect(doc.title).toBe("Billing rename");
    expect(doc.blocks.some((block) => block.type === "work-items")).toBe(true);
    expect(doc.sources).toEqual(["OWNIT-12"]);
  });
});

describe("answerHtml (a work item's description)", () => {
  it("is an HTML fragment carrying every block, the work items and Sources", () => {
    const html = answerHtml(document());
    expect(html.startsWith("<h2>Billing rename</h2>")).toBe(true);
    expect(html).toContain("<strong>are open</strong>");
    expect(html).toContain("<table>");
    expect(html).toContain('<a href="/acme/projects/p1/issues/i1">OWNIT-12 Rename the plan</a>');
    expect(html).toContain("<h3>Sources</h3>");
  });

  it("escapes answer text so an answer can never inject markup", () => {
    const html = answerHtml(
      answerDocument({
        workspaceSlug: "acme",
        content: 'Careful <img src=x onerror="alert(1)">',
        results: [],
        resolveProjectId: resolve,
        fallbackTitle: "t",
        includeSources: false,
      })
    );
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;img");
  });
});

describe("answerProseMirror (a page's description_json)", () => {
  it("is a doc of ProseMirror nodes, never HTML", () => {
    const doc = answerProseMirror(document()) as {
      type: string;
      content: { type: string; content?: { type: string }[] }[];
    };
    expect(doc.type).toBe("doc");
    expect(doc.content[0].type).toBe("heading");
    expect(doc.content.map((node) => node.type)).toContain("bulletList");
    expect(doc.content.map((node) => node.type)).toContain("table");
    // No node carries a raw HTML string.
    expect(JSON.stringify(doc)).not.toContain("<h2>");
  });

  it("links a work item with a link mark instead of an anchor tag", () => {
    const doc = answerProseMirror(document());
    const text = JSON.stringify(doc);
    expect(text).toContain('"type":"link"');
    expect(text).toContain("/acme/projects/p1/issues/i1");
    expect(text).not.toContain("<a ");
  });
});

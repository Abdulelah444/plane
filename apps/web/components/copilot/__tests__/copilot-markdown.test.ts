/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { CopilotMarkdown, linkifyWorkItemIdentifiers, workItemHref } from "../copilot-markdown";

/** Render the component the way the panel does (inside a router) and return HTML
 * without a DOM, which the node test environment needs. */
function render(content: string, projectIdentifiers: readonly string[] = ["PROJ"]): string {
  return renderToStaticMarkup(
    createElement(
      MemoryRouter,
      { initialEntries: ["/acme"] },
      createElement(CopilotMarkdown, { content, workspaceSlug: "acme", projectIdentifiers })
    )
  );
}

describe("linkifyWorkItemIdentifiers", () => {
  it("links a bare identifier to the browse work-item route", () => {
    expect(linkifyWorkItemIdentifiers("See PROJ-12 for details.", "acme", ["PROJ"])).toBe(
      "See [PROJ-12](/acme/browse/PROJ-12) for details."
    );
  });

  it("leaves identifiers outside this workspace untouched", () => {
    expect(linkifyWorkItemIdentifiers("See FOO-12 for details.", "acme", ["PROJ"])).toBe("See FOO-12 for details.");
  });

  it("does not linkify inside fenced or inline code", () => {
    expect(linkifyWorkItemIdentifiers("```\nPROJ-12\n```", "acme", ["PROJ"])).toBe("```\nPROJ-12\n```");
    expect(linkifyWorkItemIdentifiers("call `PROJ-12` here", "acme", ["PROJ"])).toBe("call `PROJ-12` here");
  });

  it("leaves other numbers alone and sanitises unknown identifiers", () => {
    expect(linkifyWorkItemIdentifiers("2026 and 2-3", "acme", ["p-roj", "PROJ"])).toBe("2026 and 2-3");
  });
});

describe("workItemHref", () => {
  it("builds the canonical browse URL", () => {
    expect(workItemHref("acme", "PROJ-12")).toBe("/acme/browse/PROJ-12");
  });
});

describe("CopilotMarkdown", () => {
  it("renders a GFM table inside a scroll container", () => {
    const html = render("| A | B |\n| --- | --- |\n| 1 | 2 |");
    expect(html).toContain("<table");
    expect(html).toContain("<th>A</th>");
    expect(html).toContain("<td>2</td>");
    expect(html).toContain('class="overflow-x-auto"');
  });

  it("renders a PROJ-12 mention as a router link", () => {
    const html = render("See PROJ-12 for details.");
    expect(html).toContain('href="/acme/browse/PROJ-12"');
    expect(html).toContain("PROJ-12");
    expect(html).toContain("<a");
  });

  it("does not link a mention whose project is not in this workspace", () => {
    const html = render("See FOO-12 for details.", ["PROJ"]);
    expect(html).not.toContain('href="/acme/browse/FOO-12"');
    expect(html).toContain("FOO-12");
  });

  it("renders a code block with a copy button", () => {
    const html = render("```\nconst x = 1;\n```");
    expect(html).toContain("<pre");
    expect(html).toContain("<code");
    expect(html).toContain(">Copy<");
  });

  it("routes internal markdown links through the app router and external ones as plain anchors", () => {
    const html = render("[docs](/acme/projects/abc) and [elsewhere](https://example.com/x)");
    expect(html).toContain('href="/acme/projects/abc"');
    expect(html).toContain('href="https://example.com/x"');
    expect(html).toContain('rel="noopener noreferrer"');
  });

  it("renders strikethrough and task-list checkboxes", () => {
    const html = render("~~gone~~\n\n- [x] done");
    expect(html).toContain("<del>gone</del>");
    expect(html).toContain('type="checkbox"');
    expect(html).toContain("checked");
  });
});

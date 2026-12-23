/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
// local imports
import { visualBlocksIn } from "../section-visuals";
import { VisualBlockPreview } from "../visual-block-preview";

// The editor package is built output; the sandbox contract it exports is what
// the viewer uses, so it is pinned here rather than rebuilt for a unit test.
vi.mock("@plane/editor", () => ({
  HTML_BLOCK_SANDBOX: "allow-scripts allow-forms allow-popups",
  HTML_BLOCK_MESSAGE_KEY: "__planeHtmlBlock",
  buildSrcDoc: (html: string) => `<html>${html}</html>`,
  // The diagram renderer is the editor's own; the real one loads Mermaid, which
  // is exercised by the editor package's tests. Here its presence is what matters.
  MermaidDiagramView: ({ diagram }: { diagram: string }): ReactNode => <div data-mermaid-source={diagram} />,
  readAppTheme: () => "light",
}));

const escapeAttribute = (value: string) =>
  value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const block = (attributes: Record<string, unknown>, data: Record<string, unknown>, fallback = "") => {
  const attrs = Object.entries(attributes)
    .map(([key, value]) => `${key}="${String(value)}"`)
    .join(" ");
  return `<div data-block="true" ${attrs} data-block-data="${escapeAttribute(JSON.stringify(data))}">${fallback}</div>`;
};

describe("visualBlocksIn", () => {
  it("finds a mermaid block and keeps the data source out of the rest", () => {
    const html = block(
      { "data-block-kind": "mermaid", "data-block-id": "blk-1", "data-block-min-height": "320" },
      { kind: "mermaid", diagram: "flowchart TD\n  a --> b", caption: "The flow" },
      "<table><tbody><tr><td>A Mermaid diagram</td></tr></tbody></table>"
    );
    const { visuals, rest } = visualBlocksIn(`<p>Intro</p>${html}<p>After</p>`);
    expect(visuals).toEqual([
      { id: "blk-1", visual: { kind: "mermaid", caption: "The flow", diagram: "flowchart TD\n  a --> b" } },
    ]);
    expect(rest).toBe("<p>Intro</p><p>After</p>");
  });

  it("reads an interactive document with its frame height", () => {
    const html = block(
      { "data-block-kind": "htmlBlock", "data-block-min-height": "520" },
      { kind: "htmlBlock", kindOf: "html", html: "<!doctype html><p>dashboard</p>", caption: "A dashboard" }
    );
    const { visuals } = visualBlocksIn(html);
    expect(visuals).toHaveLength(1);
    expect(visuals[0].visual.kind).toBe("html");
    expect(visuals[0].visual.html).toContain("dashboard");
    expect(visuals[0].visual.minHeight).toBe(520);
  });

  it("leaves an ordinary section untouched", () => {
    const html = "<table><tbody><tr><td>x</td></tr></tbody></table>";
    expect(visualBlocksIn(html)).toEqual({ visuals: [], rest: html });
  });

  it("treats a block it cannot read as ordinary HTML", () => {
    const html = '<div data-block="true" data-block-kind="cards" data-block-data="{">x</div>';
    expect(visualBlocksIn(html).visuals).toEqual([]);
  });
});

describe("VisualBlockPreview", () => {
  it("renders a mermaid block with the editor's own diagram renderer, not raw HTML", () => {
    const { container } = render(
      <VisualBlockPreview block={{ kind: "mermaid", caption: "The flow", diagram: "flowchart TD\n  a --> b" }} />
    );
    // The same host-document renderer the editor's Mermaid node view uses: no
    // frame, and the source is never dumped as markup.
    expect(screen.getByTestId("visual-preview-mermaid")).toBeTruthy();
    expect(container.querySelector("iframe")).toBeNull();
    expect(screen.queryByText(/flowchart TD/)).toBeNull();
    expect(screen.getByText("The flow")).toBeTruthy();
  });

  it("renders an interactive document in the same sandboxed frame", () => {
    const { container } = render(
      <VisualBlockPreview
        block={{ kind: "html", caption: "Dashboard", html: "<!doctype html><p>hi</p>", minHeight: 480 }}
      />
    );
    const frame = container.querySelector("iframe");
    expect(frame?.getAttribute("sandbox")).not.toContain("allow-same-origin");
    expect(frame?.getAttribute("srcdoc")).toContain("<p>hi</p>");
    expect(frame?.style.height).toBe("480px");
  });

  it("shows a chart's caption when the surface has no chart renderer", () => {
    render(<VisualBlockPreview block={{ kind: "chart", caption: "By state" }} />);
    expect(screen.getByText("By state")).toBeTruthy();
  });

  it("draws a chart through the surface's own renderer when it has one", () => {
    render(
      <VisualBlockPreview
        block={{ kind: "chart", caption: "By state" }}
        renderChart={(visual) => <div data-testid="chart">{visual.caption}</div>}
      />
    );
    expect(screen.getByTestId("chart").textContent).toBe("By state");
  });
});

vi.mock("mermaid", () => ({ default: { initialize: vi.fn(), render: vi.fn(async () => ({ svg: "<svg />" })) } }));

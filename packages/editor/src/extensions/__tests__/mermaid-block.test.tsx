/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import type { ReactElement } from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { DataBlockExtension } from "../data-block/extension";
import {
  EMPTY_MERMAID_DIAGRAM,
  dataBlockToHtml,
  dataBlockTitle,
  emptyBlockData,
  visualKindOf,
  type TChartBlockData,
  type TMermaidBlockData,
} from "../data-block/types";

const MERMAID: TMermaidBlockData = {
  kind: "mermaid",
  diagram: "flowchart TD\n  start[Start] --> next[Next step]",
  caption: "The happy path",
};

const CHART: TChartBlockData = {
  kind: "chart",
  spec: {
    kind: "bar",
    title: "Work items by state",
    metricLabel: "Work items",
    points: [
      { key: "todo", name: "Todo", value: 4 },
      { key: "doing", name: "In progress", value: 2 },
    ],
  },
  caption: "This cycle",
};

let editor: Editor | undefined;
let container: HTMLDivElement | undefined;
let root: Root | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, DataBlockExtension()],
  });
  return editor;
};

const mount = (element: ReactElement) => {
  container = document.createElement("div");
  document.body.appendChild(container);
  const mounted = createRoot(container);
  root = mounted;
  act(() => mounted.render(element));
  return container;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
  const mounted = root;
  if (mounted) act(() => mounted.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

describe("mermaid block: data round-trip through stored HTML", () => {
  it("keeps the definition intact across insert -> stored HTML -> reload", () => {
    const instance = createEditor();
    instance.commands.insertDataBlock({ kind: "mermaid", data: MERMAID, blockId: "blk-mermaid" });
    const stored = instance.getHTML();

    // The node is self-describing and carries its JSON, not its rendered SVG.
    expect(stored).toContain('data-block-kind="mermaid"');
    expect(stored).toContain("data-block-data=");
    expect(stored).not.toContain("<svg");

    const reloaded = createEditor(stored);
    const node = reloaded.state.doc.content.content.find((child) => child.type.name === "dataBlock");
    expect(node?.attrs.kind).toBe("mermaid");
    expect(node?.attrs.data).toEqual(MERMAID);
    // Serialising again gives the same document: nothing is lost or reordered.
    expect(reloaded.getHTML()).toBe(stored);
  });

  it("loads a block saved before mermaid existed unchanged", () => {
    // A stored htmlBlock with no kindOf is an HTML document, not a diagram.
    const stored = dataBlockToHtml({ kind: "htmlBlock", html: "<p>x</p>", caption: "An old block" });
    expect(stored).toBe("<p>An old block</p>");
    expect(visualKindOf({ kind: "htmlBlock", html: "<p>x</p>" })).toBe("html");
    expect(visualKindOf({ kind: "htmlBlock", outcome: "nothing" } as never)).toBe("html");
    expect(visualKindOf(undefined)).toBe("html");
    expect(visualKindOf({ kind: "htmlBlock", html: "", kindOf: "chart" })).toBe("chart");
    expect(visualKindOf({ kind: "htmlBlock", html: "", kindOf: "mermaid" })).toBe("mermaid");
  });

  it("re-reading survives the sanitizer's attribute encoding", () => {
    // The server's sanitizer (nh3) re-serialises `data-block-data` with spaces
    // after ':' and '&gt;' for a '>', and keeps a literal "\n". The payload must
    // still parse back to exactly the same object — which is why no allowlist
    // change was needed for the new kinds.
    const payloads = [MERMAID, CHART, { kind: "htmlBlock", html: "<p>x</p>", caption: "doc" }];
    for (const data of payloads) {
      const encoded = JSON.stringify(data)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
      const holder = document.createElement("div");
      holder.innerHTML = `<div data-block="true" data-block-kind="x" data-block-data="${encoded}"></div>`;
      const raw = holder.querySelector("[data-block-data]")?.getAttribute("data-block-data") ?? "";
      expect(JSON.parse(raw)).toEqual(data);
    }
  });

  it("gives a freshly inserted diagram valid, non-empty source", () => {
    const data = emptyBlockData("mermaid");
    expect(data).toEqual({ kind: "mermaid", diagram: EMPTY_MERMAID_DIAGRAM });
    expect(EMPTY_MERMAID_DIAGRAM.trim().length).toBeGreaterThan(0);
    expect(dataBlockTitle(data)).toBe("Mermaid diagram");
    expect(() => dataBlockToHtml(data)).not.toThrow();
  });
});

describe("mermaid block: fallback summary", () => {
  it("emits a small readable table, never the definition", () => {
    const html = dataBlockToHtml(MERMAID);
    expect(html).toContain("<table>");
    expect(html).toContain("A Mermaid diagram");
    expect(html).toContain("The happy path");
    expect(html).not.toContain("flowchart");
    expect(html).not.toContain("-->");
  });

  it("falls back to the title when there is no caption", () => {
    const html = dataBlockToHtml({ kind: "mermaid", diagram: "graph TD; a-->b", title: "Onboarding" });
    expect(html).toContain("Onboarding");
    expect(html).not.toContain("graph TD");
  });

  it("escapes a hostile caption", () => {
    const html = dataBlockToHtml({
      kind: "mermaid",
      diagram: "graph TD; a-->b",
      caption: "<img src=x onerror=alert(1)>",
    });
    expect(html).not.toContain("<img");
    const holder = document.createElement("div");
    holder.innerHTML = html;
    expect(holder.querySelector("img")).toBeNull();
  });

  it("summarises a chart from its caption or its spec, never its points", () => {
    const html = dataBlockToHtml(CHART);
    expect(html).toContain("A chart");
    expect(html).toContain("This cycle");
    expect(html).not.toContain("In progress");

    const untitled = dataBlockToHtml({ kind: "chart", spec: { ...CHART.spec, title: "" } });
    expect(untitled).toContain("Work items");

    const titled = dataBlockToHtml({ kind: "chart", spec: { ...CHART.spec, title: "Velocity" } });
    expect(titled).toContain("Velocity (Work items)");
  });
});

describe("chart block", () => {
  it("uses the host's chart renderer when the app supplies one", async () => {
    const { ChartBlock, setChartRenderer } = await import("../data-block/chart");
    setChartRenderer(({ chart }) => <div data-testid="host-chart">{`host:${chart.kind}`}</div>);
    try {
      const element = mount(<ChartBlock data={CHART} editable={false} onDelete={() => {}} />);
      expect(element.querySelector("[data-testid='host-chart']")?.textContent).toBe("host:bar");
      expect(element.textContent).not.toContain("In progress");
    } finally {
      setChartRenderer(null);
    }
  });

  it("falls back to a readable table when no renderer is supplied", async () => {
    const { ChartBlock, setChartRenderer, getChartRenderer } = await import("../data-block/chart");
    setChartRenderer(null);
    expect(getChartRenderer()).toBeNull();
    const element = mount(<ChartBlock data={CHART} editable={false} onDelete={() => {}} />);
    expect(element.querySelector("[data-testid='host-chart']")).toBeNull();
    // Every point is still visible, so a chart is never an empty box.
    expect(element.textContent).toContain("Work items by state");
    expect(element.textContent).toContain("In progress");
    expect(element.textContent).toContain("2");
  });
});

describe("mermaid block: parse error", () => {
  it("turns a parser rejection into a message instead of throwing", async () => {
    const { parseMermaid } = await import("../data-block/mermaid-diagram");
    const result = await parseMermaid("flowchart TD\n  -->", () => Promise.reject(new Error("Parse error on line 2")));
    expect(result).toEqual({ ok: false, error: "Parse error on line 2" });
  });

  it("reports a non-Error throw as a readable message", async () => {
    const { parseMermaid } = await import("../data-block/mermaid-diagram");
    expect(await parseMermaid("bad", () => Promise.reject(undefined))).toEqual({
      ok: false,
      error: "The diagram could not be parsed",
    });
    expect(await parseMermaid("bad", () => Promise.reject("   "))).toEqual({
      ok: false,
      error: "The diagram could not be parsed",
    });
  });

  it("rejects a broken definition with the real Mermaid parser", async () => {
    // Real parser, not a stub: a definition Mermaid cannot read must come back
    // as a message, and a valid one must not.
    const { parseMermaid } = await import("../data-block/mermaid-diagram");
    const mermaid = (await import("mermaid")).default;
    mermaid.initialize({ startOnLoad: false, theme: "base", securityLevel: "strict" });
    const parse = (text: string) => mermaid.parse(text);

    expect(await parseMermaid(EMPTY_MERMAID_DIAGRAM, parse)).toEqual({ ok: true });
    const broken = await parseMermaid("flowchart TD\n  -->", parse);
    expect(broken.ok).toBe(false);
    if (!broken.ok) expect(broken.error).toMatch(/Parse error/i);
  }, 30000);

  it("treats an empty definition as nothing to draw, not an error", async () => {
    const { parseMermaid, hasDiagramSource } = await import("../data-block/mermaid-diagram");
    expect(hasDiagramSource("   ")).toBe(false);
    expect(hasDiagramSource(EMPTY_MERMAID_DIAGRAM)).toBe(true);
    expect(await parseMermaid("", () => Promise.reject(new Error("should not be called")))).toEqual({ ok: true });
  });

  it("shows the source and the error in the mounted block, never a blank box", async () => {
    // happy-dom has no layout engine, so Mermaid cannot produce SVG here — which
    // is exactly the failure path this test needs: whatever goes wrong, the block
    // keeps the source it was given on screen.
    const { MermaidDiagram } = await import("../data-block/mermaid");
    const broken: TMermaidBlockData = { kind: "mermaid", diagram: "flowchart TD\n  -->" };
    const element = mount(<MermaidDiagram data={broken} editable onChange={() => {}} onDelete={() => {}} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 100));
    });
    expect(element.querySelector(".data-block-mermaid")).not.toBeNull();
    expect(element.querySelector("pre")?.textContent).toContain("flowchart TD");
    expect(element.textContent).toContain("could not be drawn");
  });

  it("maps the app theme into Mermaid's variables so dark mode does not clash", async () => {
    const { MERMAID_THEME_VARIABLES, mermaidConfigFor } = await import("../data-block/mermaid-diagram");
    const light = mermaidConfigFor("light");
    expect(light.theme).toBe("base");
    expect(light.themeVariables).toBe(MERMAID_THEME_VARIABLES.light);
    expect(mermaidConfigFor("dark").themeVariables).toBe(MERMAID_THEME_VARIABLES.dark);
    expect(MERMAID_THEME_VARIABLES.dark.background).not.toBe(MERMAID_THEME_VARIABLES.light.background);
    expect(MERMAID_THEME_VARIABLES.dark.textColor).not.toBe(MERMAID_THEME_VARIABLES.light.textColor);
    expect(light.securityLevel).toBe("strict");
  });
});

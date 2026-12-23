/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { buildSrcDoc, HTML_BLOCK_SANDBOX, withShellMeta } from "../data-block/html-block";
import { HTML_BLOCK_SANDBOX as SHARED_SANDBOX } from "../data-block/sandbox";
import { dataBlockToHtml } from "../data-block/types";

describe("html block: sandbox", () => {
  it("runs scripts but never grants the app's origin", () => {
    expect(HTML_BLOCK_SANDBOX).toContain("allow-scripts");
    // allow-same-origin plus allow-scripts would let the frame reach the app.
    expect(HTML_BLOCK_SANDBOX).not.toContain("allow-same-origin");
  });

  it("matches the vault preview's contract", () => {
    expect(HTML_BLOCK_SANDBOX).toBe("allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox");
  });

  it("is the one shared sandbox, not a second copy", () => {
    expect(HTML_BLOCK_SANDBOX).toBe(SHARED_SANDBOX);
  });
});

describe("html block: shell", () => {
  it("adds a charset and a base target when missing", () => {
    const out = withShellMeta("<p>hi</p>");
    expect(out).toContain('charset="utf-8"');
    expect(out).toContain('target="_blank"');
    expect(out).toContain("<p>hi</p>");
  });

  it("keeps the doctype first so the document stays valid", () => {
    const out = withShellMeta("<!doctype html><html><body><p>x</p></body></html>");
    expect(out.startsWith("<!doctype html>")).toBe(true);
  });

  it("does not duplicate a charset or base the document already has", () => {
    const out = withShellMeta('<html><head><meta charset="utf-8" /><base href="/" /></head></html>');
    expect(out.match(/charset/g)?.length).toBe(1);
    expect(out.match(/<base/g)?.length).toBe(1);
  });

  it("appends the height reporter inside the body when there is one", () => {
    const out = buildSrcDoc("<html><body><p>x</p></body></html>");
    expect(out).toContain("__planeHtmlBlock");
    expect(out.indexOf("__planeHtmlBlock")).toBeLessThan(out.lastIndexOf("</body>"));
  });

  it("appends the height reporter when there is no body tag", () => {
    const out = buildSrcDoc("<p>fragment</p>");
    expect(out).toContain("__planeHtmlBlock");
  });

  it("handles empty html without throwing", () => {
    expect(() => buildSrcDoc("")).not.toThrow();
  });
});

describe("html block: plain fallback carries meaning, not source", () => {
  const source = '<div class="chart"><button onclick="go()">Next</button></div>';

  it("shows the caption instead of the source", () => {
    const html = dataBlockToHtml({ kind: "htmlBlock", html: source, caption: "Signup flow, three steps" });
    const holder = document.createElement("div");
    holder.innerHTML = html;
    expect(holder.textContent).toBe("Signup flow, three steps");
    expect(holder.querySelector("pre")).toBeNull();
  });

  it("falls back to the title when there is no caption", () => {
    const html = dataBlockToHtml({ kind: "htmlBlock", html: source, title: "Login diagram" });
    expect(html).toContain("Login diagram");
    expect(html).not.toContain("chart");
  });

  it("emits nothing at all without a caption, rather than a dump of markup", () => {
    expect(dataBlockToHtml({ kind: "htmlBlock", html: source })).toBe("");
    expect(dataBlockToHtml({ kind: "htmlBlock", html: source, caption: "   " })).toBe("");
  });

  it("never puts the source in the fallback, escaped or otherwise", () => {
    const html = dataBlockToHtml({ kind: "htmlBlock", html: source, caption: "a chart" });
    expect(html).not.toContain("class=");
    expect(html).not.toContain("onclick");
    expect(html).not.toContain("&lt;div");
    expect(html).not.toContain('chart"><button');
  });

  it("escapes a hostile caption", () => {
    const html = dataBlockToHtml({ kind: "htmlBlock", html: source, caption: "<img src=x onerror=alert(1)>" });
    const holder = document.createElement("div");
    holder.innerHTML = html;
    expect(holder.querySelector("img")).toBeNull();
    expect(holder.textContent).toBe("<img src=x onerror=alert(1)>");
  });
});

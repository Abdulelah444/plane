/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import {
  HTML_BLOCK_MESSAGE_KEY,
  HTML_BLOCK_SHELL_SCRIPT,
  HTML_BLOCK_STORAGE_SHIM,
  HTML_BLOCK_THEME_COLORS,
  buildSrcDoc,
  withInitialTheme,
} from "../data-block/sandbox";

/** Pull every top-level statement count of an injected script, ignoring whitespace. */
const scriptCount = (html: string) => html.match(/<script>/g)?.length ?? 0;

describe("sandbox: one contract", () => {
  it("installs the storage shim through defineProperty, never a plain assignment", () => {
    expect(HTML_BLOCK_STORAGE_SHIM).toContain("Object.defineProperty(window, name");
    expect(HTML_BLOCK_STORAGE_SHIM).toContain('install("localStorage")');
    expect(HTML_BLOCK_STORAGE_SHIM).toContain('install("sessionStorage")');
    // A plain assignment silently fails in a sandboxed frame.
    expect(HTML_BLOCK_STORAGE_SHIM).not.toMatch(/window\.localStorage\s*=/);
  });

  it("keeps the shim ahead of the document's own first script", () => {
    const out = buildSrcDoc("<html><head><script>window.ready = true;</script></head><body></body></html>");
    const shimAt = out.indexOf('install("localStorage")');
    const ownAt = out.indexOf("window.ready");
    expect(shimAt).toBeGreaterThan(-1);
    expect(shimAt).toBeLessThan(ownAt);
  });

  it("installs the shell exactly once", () => {
    const out = buildSrcDoc("<html><head></head><body><p>x</p></body></html>");
    expect(scriptCount(out)).toBe(1);
  });

  it("reports errors over the shared message key", () => {
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain("window.onerror");
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain("unhandledrejection");
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain(`${HTML_BLOCK_MESSAGE_KEY}: true, error:`);
  });

  it("accepts a theme message and only paints what the document left blank", () => {
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain("applyTheme");
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain(`data.${HTML_BLOCK_MESSAGE_KEY} !== true`);
    // The guard that keeps the document's own design.
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain("ownColors[property]");
  });

  it("writes colours under the same keys it reads them from", () => {
    // `palette[property]` must be defined for both properties it assigns.
    for (const theme of Object.values(HTML_BLOCK_THEME_COLORS)) {
      expect(Object.keys(theme).toSorted()).toEqual(["backgroundColor", "color"]);
    }
    expect(HTML_BLOCK_SHELL_SCRIPT).toContain(`var THEMES = {"light":${JSON.stringify(HTML_BLOCK_THEME_COLORS.light)}`);
  });
});

describe("sandbox: starting theme", () => {
  it("tags the document's html element before it loads", () => {
    const out = withInitialTheme('<!doctype html><html lang="en"><body></body></html>', "dark");
    expect(out).toContain('data-plane-theme="dark"');
    expect(out.startsWith("<!doctype html>")).toBe(true);
  });

  it("replaces a stale attribute rather than adding a second one", () => {
    const out = withInitialTheme('<html data-plane-theme="light"><body></body></html>', "dark");
    expect(out.match(/data-plane-theme/g)?.length).toBe(1);
    expect(out).toContain('data-plane-theme="dark"');
  });

  it("wraps a fragment so the attribute has somewhere to live", () => {
    const out = withInitialTheme("<p>fragment</p>", "light");
    expect(out).toContain('data-plane-theme="light"');
    expect(out).toContain("<p>fragment</p>");
  });

  it("wraps a bare fragment once, not once per step", () => {
    // A document with <html> but no <head>: the meta and the script must not
    // each open their own <html>. The shell script is inert text here.
    const out = buildSrcDoc("<html><body><p>x</p></body></html>", "dark");
    const document = out.replace(/<script>[\s\S]*?<\/script>/g, "");
    expect(document.match(/<html\b/g)?.length).toBe(1);
    expect(document.indexOf("<meta")).toBeGreaterThan(document.indexOf("<html"));
  });

  it("carries the theme into the built srcdoc", () => {
    expect(buildSrcDoc("<p>x</p>", "dark")).toContain('data-plane-theme="dark"');
  });
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { describe, expect, it } from "vitest";
// local imports
import { prepareHtml } from "../html-preview";

const fixture = () =>
  readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures", "single-file-app.html"), "utf8");

describe("prepareHtml", () => {
  it("never injects a <base> (which would rewrite #links against the parent)", () => {
    const out = prepareHtml(fixture());
    expect(out).not.toMatch(/<base\b/i);
  });

  it("keeps the document's own anchors, script and form untouched", () => {
    const out = prepareHtml(fixture());
    expect(out).toContain('href="#m-notifications"');
    expect(out).toContain('href="#m-settings"');
    expect(out).toContain('id="note-form"');
    expect(out).toContain('addEventListener("hashchange"');
  });

  it("adds a charset when the document lacks one, after the doctype", () => {
    const html = "<!doctype html>\n<html><head></head><body>x</body></html>";
    const out = prepareHtml(html);
    expect(out).toContain("<!doctype html>");
    expect(out).toContain('<meta charset="utf-8" />');
    // The charset lands before the rest of the original markup.
    expect(out.indexOf("<meta charset")).toBeLessThan(out.indexOf("<html>"));
  });

  it("does not duplicate an existing charset", () => {
    const html = '<!doctype html>\n<html><head><meta charset="utf-8"></head><body>x</body></html>';
    const out = prepareHtml(html);
    // Still exactly one charset.
    expect((out.match(/charset=/g) ?? []).length).toBe(1);
  });

  it("the fixture has an external link that stays a separate link", () => {
    expect(fixture()).toContain('href="https://example.com/"');
  });
});

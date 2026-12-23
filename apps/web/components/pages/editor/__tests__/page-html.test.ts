/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { isRenderablePageHtml } from "@/hooks/use-page-fallback";

describe("isRenderablePageHtml", () => {
  it("accepts an ordinary page body", () => {
    expect(isRenderablePageHtml("<p>Hello</p>")).toBe(true);
    expect(isRenderablePageHtml("<h1>Title</h1><table><tr><td>x</td></tr></table>")).toBe(true);
    expect(isRenderablePageHtml("")).toBe(true);
    expect(isRenderablePageHtml(null)).toBe(true);
  });

  it("accepts an editor document that was stored as JSON text", () => {
    expect(isRenderablePageHtml('{"type":"doc","content":[]}')).toBe(true);
  });

  it("refuses a serialized payload that is not a document", () => {
    // What a failed load used to hand the editor, which drew it as a paragraph of source
    // text — and an edit to that text saved it back over the page.
    const payload = '{"type":"doc","content":[{"type":"heading","attrs":{"id":"9dfbcfca"';
    expect(isRenderablePageHtml(payload)).toBe(false);
    expect(isRenderablePageHtml("{not json")).toBe(false);
    expect(isRenderablePageHtml('{"error":"invalid payload"}')).toBe(false);
  });
});

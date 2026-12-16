/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { quotedTextPresent, wrapQuotedRange } from "./wrap-quote";

describe("wrapQuotedRange", () => {
  it("wraps a single occurrence with a comment-thread mark", () => {
    const html = "<p>Before quote After</p>";
    const out = wrapQuotedRange(html, "quote", "thread-1", "Before ", " After");
    expect(out).toBe('<p>Before <mark data-comment-thread-id="thread-1">quote</mark> After</p>');
  });

  it("returns the original HTML when the quote is not found", () => {
    const html = "<p>Hello world</p>";
    expect(wrapQuotedRange(html, "missing", "thread-1")).toBe(html);
  });

  it("returns the original HTML for empty inputs", () => {
    expect(wrapQuotedRange("", "quote", "thread-1")).toBe("");
    expect(wrapQuotedRange("<p>quote</p>", "", "thread-1")).toBe("<p>quote</p>");
    expect(wrapQuotedRange("<p>quote</p>", "quote", "")).toBe("<p>quote</p>");
  });

  it("wraps across inline formatting without breaking tags", () => {
    const html = "<p>a <strong>qu</strong>ote b</p>";
    const out = wrapQuotedRange(html, "quote", "t", "", "");
    // Both text runs that make up "quote" must be wrapped.
    expect(out).toContain('data-comment-thread-id="t"');
    // No stray nested/misplaced tags: parse and re-serialize equality.
    expect(out).toBe(
      '<p>a <strong><mark data-comment-thread-id="t">qu</mark></strong><mark data-comment-thread-id="t">ote</mark> b</p>'
    );
  });

  it("uses prefix/suffix to pick the right occurrence", () => {
    const html = "<p>quote one ... quote two</p>";
    const out = wrapQuotedRange(html, "quote", "t", "one ... ", " two");
    expect(out).toBe('<p>quote one ... <mark data-comment-thread-id="t">quote</mark> two</p>');
  });

  it("wraps only the visible text, preserving entities", () => {
    const html = "<p>He said &quot;hi&quot;</p>";
    const out = wrapQuotedRange(html, "hi", "t", "", "");
    expect(out).toBe('<p>He said &quot;<mark data-comment-thread-id="t">hi</mark>&quot;</p>');
  });
});

describe("quotedTextPresent", () => {
  it("finds the quote inside marks and formatting", () => {
    expect(quotedTextPresent('<p>Hello <mark data-comment-thread-id="t">world</mark></p>', "world")).toBe(true);
    expect(quotedTextPresent("<p>a <strong>qu</strong>ote</p>", "quote")).toBe(true);
  });

  it("decodes entities when matching", () => {
    expect(quotedTextPresent("<p>He said &quot;hi&quot;</p>", '"hi"')).toBe(true);
  });

  it("is false when the quoted text was changed or deleted", () => {
    expect(quotedTextPresent("<p>Hello there</p>", "world")).toBe(false);
    expect(quotedTextPresent("<p></p>", "world")).toBe(false);
    expect(quotedTextPresent("", "world")).toBe(false);
  });
});

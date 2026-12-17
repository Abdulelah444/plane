/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { quotedTextPresent, reapplyTargetMarks, targetPresent, wrapQuotedRange } from "./wrap-quote";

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

describe("wrapQuotedRange by id target", () => {
  const CARD =
    '<h3 data-card-id="R3">R3. Open the gate</h3><table><tbody><tr data-field-key="refused_when"><th>Refused when</th><td>before noon</td></tr></tbody></table>';

  it("wraps a card's heading by its id, ignoring the text", () => {
    const out = wrapQuotedRange(CARD, "anything", "t", "", "", { kind: "card", id: "R3" });
    expect(out).toContain('<mark data-comment-thread-id="t">R3. Open the gate</mark>');
    expect(out).toContain('data-card-id="R3"');
  });

  it("wraps a field's value within its card", () => {
    const out = wrapQuotedRange(CARD, "before noon", "t", "", "", {
      kind: "field",
      id: "R3",
      fieldKey: "refused_when",
    });
    expect(out).toContain('<mark data-comment-thread-id="t">before noon</mark>');
    expect(out).toContain('<mark data-comment-thread-id="t">Refused when</mark>');
  });

  it("returns the original HTML when the id is gone", () => {
    expect(wrapQuotedRange(CARD, "x", "t", "", "", { kind: "card", id: "R9" })).toBe(CARD);
  });

  it("does not wrap text that is already inside a mark", () => {
    const already = wrapQuotedRange(CARD, "x", "t", "", "", { kind: "card", id: "R3" });
    expect(wrapQuotedRange(already, "x", "t", "", "", { kind: "card", id: "R3" })).toBe(already);
  });
});

describe("targetPresent", () => {
  const HTML =
    '<h3 data-card-id="R3">R3. Title</h3><table><tbody><tr data-row-id="T2"><td>T2</td></tr></tbody></table>';

  it("is true while the id is still in the document", () => {
    expect(targetPresent(HTML, { kind: "card", id: "R3" })).toBe(true);
    expect(targetPresent(HTML, { kind: "row", id: "T2" })).toBe(true);
  });

  it("is false once the id disappears (regenerated away)", () => {
    expect(targetPresent(HTML, { kind: "card", id: "R9" })).toBe(false);
    expect(targetPresent(HTML, { kind: "row", id: "T9" })).toBe(false);
  });

  it("is false for an empty document", () => {
    expect(targetPresent("", { kind: "card", id: "R1" })).toBe(false);
  });
});

describe("reapplyTargetMarks (regenerate survival)", () => {
  const OLD = '<h3 data-card-id="R3">R3. Open the gate</h3>';

  it("keeps the anchor when the id survives regeneration", () => {
    // The regenerate produced the same card (id kept) with a changed title.
    const marked = wrapQuotedRange(OLD, "R3. Open the gate", "t-1", "", "", { kind: "card", id: "R3" });
    const regenerated = '<h3 data-card-id="R3">R3. Open the gate promptly</h3>';
    const out = reapplyTargetMarks(marked, regenerated);

    expect(out).toContain('data-comment-thread-id="t-1"');
    expect(out).toContain('<mark data-comment-thread-id="t-1">R3. Open the gate promptly</mark>');
  });

  it("drops the anchor (orphans) when the id disappears", () => {
    const marked = wrapQuotedRange(OLD, "R3. Open the gate", "t-1", "", "", { kind: "card", id: "R3" });
    // R3 was removed or reordered to R4 in the regenerate.
    const regenerated = '<h3 data-card-id="R4">R4. Something else</h3>';
    const out = reapplyTargetMarks(marked, regenerated);

    expect(out).not.toContain('data-comment-thread-id="t-1"');
    // The id is gone: targetPresent reports the anchor can no longer be placed.
    expect(targetPresent(regenerated, { kind: "card", id: "R3" })).toBe(false);
  });

  it("re-anchors a row and a field by id after regeneration", () => {
    const table = '<tr data-row-id="T2"><td>T2</td><td>File a ticket</td></tr>';
    const rowMarked = wrapQuotedRange(table, "T2", "t-r", "", "", { kind: "row", id: "T2" });
    const regeneratedRow = '<tr data-row-id="T2"><td>T2</td><td>File the ticket today</td></tr>';
    const out = reapplyTargetMarks(rowMarked, regeneratedRow);
    expect(out).toContain('data-comment-thread-id="t-r"');
    expect(out).toContain("File the ticket today</mark>");
  });
});

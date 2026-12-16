/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { collectOpenItems, collectOpenMarkers, flagsSummary, runChecks } from "../data-block/questions-checks";

describe("open markers: collection", () => {
  it("finds an explicit {question} marker", () => {
    expect(collectOpenMarkers({ a: { question: "who decides?" } })).toEqual(["who decides?"]);
  });

  it("finds loose OPEN: text a weak model writes instead", () => {
    expect(collectOpenMarkers({ a: "the answer is OPEN: needs review" })).toEqual(["needs review"]);
  });

  it("walks lists of rows and cards", () => {
    const data = {
      "0": { cards: [{ title: "R1", out: { question: "which status?" }, notes: "OPEN: who approves?" }] },
    };
    expect(collectOpenMarkers(data)).toEqual(["which status?", "who approves?"]);
  });

  it("returns nothing for a clean document", () => {
    expect(collectOpenMarkers({ a: "all settled" })).toEqual([]);
    expect(collectOpenMarkers(null)).toEqual([]);
    expect(collectOpenMarkers({})).toEqual([]);
  });

  it("de-duplicates across sections and keeps first-seen order", () => {
    const items = collectOpenItems([
      { label: "Requests", data: { a: { question: "who decides?" }, b: { question: "second?" } } },
      { label: "Records", data: { a: { question: "who decides?" } } },
    ]);
    expect(items.map((item) => item.question)).toEqual(["who decides?", "second?"]);
    expect(items[0].section).toBe("Requests");
  });

  it("counts exactly the markers present, no more", () => {
    const items = collectOpenItems([
      { label: "A", data: { x: { question: "one?" } } },
      { label: "B", data: { y: "OPEN: two?" } },
    ]);
    expect(items.length).toBe(2);
  });
});

/** Build check inputs from partial blocks, filling the required fields. */
const blocks = (
  overrides: Partial<{ kind: string; data: unknown; blockId: string; label: string }>[] = []
): { blockId: string; kind: string; label: string; data: unknown }[] =>
  overrides.map((entry, index) => ({
    blockId: entry.blockId ?? `blk-${index}`,
    kind: entry.kind ?? "cards",
    label: entry.label ?? "Section",
    data: entry.data ?? {},
  }));

describe("checks", () => {
  it("reports open questions that are still open", () => {
    const problems = runChecks({
      blocks: blocks([
        { kind: "openQuestions", data: { kind: "openQuestions", items: [{ question: "a?" }, { question: "b?" }] } },
      ]),
    });
    expect(problems.length).toBe(1);
    expect(problems[0].message).toContain("2 open questions");
  });

  it("passes when there are no open questions", () => {
    const problems = runChecks({
      blocks: blocks([{ kind: "openQuestions", data: { kind: "openQuestions", items: [] } }]),
    });
    expect(problems).toEqual([]);
    // Never the language of a test result.
    expect(flagsSummary(problems)).toBe("No flags");
  });

  it("reports duplicate row ids in a table", () => {
    const problems = runChecks({
      blocks: blocks([
        {
          kind: "dataTable",
          label: "Tests",
          data: { rowIdPrefix: "T", rows: [{ id: "T1" }, { id: "T1" }, { id: "T2" }] },
        },
      ]),
    });
    expect(problems.length).toBe(1);
    expect(problems[0].message).toContain("T1");
    expect(problems[0].section).toBe("Tests");
  });

  it("ignores tables without row ids", () => {
    const problems = runChecks({ blocks: blocks([{ kind: "dataTable", data: { rows: [{ cells: ["a"] }] } }]) });
    expect(problems).toEqual([]);
  });

  it("names the block each problem came from", () => {
    const problems = runChecks({
      blocks: blocks([{ kind: "openQuestions", blockId: "blk-open", data: { items: [{ question: "x?" }] } }]),
    });
    expect(problems[0].blockId).toBe("blk-open");
  });

  it("summarises the count", () => {
    expect(flagsSummary([{ message: "a" }, { message: "b" }])).toBe("2 flags");
    expect(flagsSummary([{ message: "a" }])).toBe("1 flag");
    for (const word of ["pass", "fail", "valid", "error"]) {
      expect(flagsSummary([{ message: "a" }]).toLowerCase()).not.toContain(word);
    }
  });

  it("never throws on malformed data", () => {
    expect(() => runChecks({ blocks: blocks([{ kind: "openQuestions", data: null }]) })).not.toThrow();
    expect(() =>
      runChecks({ blocks: blocks([{ kind: "dataTable", data: { rowIdPrefix: "T", rows: "nope" } }]) })
    ).not.toThrow();
  });
});

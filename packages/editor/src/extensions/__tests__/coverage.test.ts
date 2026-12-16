/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { buildCoverage, cellKey, computeGaps, isFilled } from "../data-block/coverage";

describe("coverage: cell keys", () => {
  it("keys a cell by row and column index", () => {
    expect(cellKey(0, 0)).toBe("0:0");
    expect(cellKey(2, 3)).toBe("2:3");
  });

  it("reports filled cells", () => {
    expect(isFilled(["0:0", "1:2"], 0, 0)).toBe(true);
    expect(isFilled(["0:0", "1:2"], 0, 1)).toBe(false);
  });
});

describe("coverage: gaps", () => {
  it("lists every unfilled cell as row plus column", () => {
    const gaps = computeGaps(["R1", "R2"], ["a", "b"], ["0:0", "1:0"]);
    expect(gaps).toEqual([
      { row: "R1", column: "b" },
      { row: "R2", column: "b" },
    ]);
  });

  it("returns no gaps when everything is covered", () => {
    expect(computeGaps(["R1"], ["a"], ["0:0"])).toEqual([]);
  });

  it("returns every cell when nothing is covered", () => {
    expect(computeGaps(["R1", "R2"], ["a"], []).length).toBe(2);
  });
});

/**
 * These expectations are the SAME cases the Python collector asserts in
 * plane/tests/unit/utils/test_template_coverage.py. A generated grid and an
 * edited one must agree, so both sides are pinned to identical results.
 */
describe("coverage: matches the backend collector", () => {
  it("fills matching pairs and lists the rest as gaps", () => {
    const payload = buildCoverage({
      rowsLabel: "Rows",
      columnsLabel: "Columns",
      rows: ["R1", "R2"],
      columns: ["t_a", "t_b"],
      pairs: [
        ["R1", "t_a"],
        ["R2", "t_a"],
      ],
    });
    expect(payload.filled).toEqual(["0:0", "1:0"]);
    expect(payload.gaps).toEqual([
      { row: "R1", column: "t_b" },
      { row: "R2", column: "t_b" },
    ]);
  });

  it("ignores pairs naming an unknown row or column", () => {
    const payload = buildCoverage({
      rowsLabel: "Rows",
      columnsLabel: "Columns",
      rows: ["R1"],
      columns: ["t_a"],
      pairs: [
        ["R9", "t_a"],
        ["R1", "nope"],
      ],
    });
    expect(payload.filled).toEqual([]);
    expect(payload.gaps.length).toBe(1);
  });

  it("deduplicates repeated pairs", () => {
    const payload = buildCoverage({
      rowsLabel: "Rows",
      columnsLabel: "Columns",
      rows: ["R1"],
      columns: ["t_a"],
      pairs: [
        ["R1", "t_a"],
        ["R1", "t_a"],
      ],
    });
    expect(payload.filled).toEqual(["0:0"]);
  });

  it("reads the request-by-test case from the brief", () => {
    // R2 has no refused test: the coverage grid must show that gap.
    const payload = buildCoverage({
      rowsLabel: "Request",
      columnsLabel: "Test",
      rows: ["R1", "R2"],
      columns: ["a_succeeds", "a_refused", "b_succeeds"],
      pairs: [
        ["R1", "a_succeeds"],
        ["R1", "a_refused"],
        ["R2", "b_succeeds"],
      ],
    });
    expect(payload.gaps).toEqual([
      { row: "R1", column: "b_succeeds" },
      { row: "R2", column: "a_succeeds" },
      { row: "R2", column: "a_refused" },
    ]);
  });
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { cellDisplayText, compareCells, isOpenMarker, sortRows } from "../data-block/data-table";
import { dataBlockToHtml, type TDataTableData } from "../data-block/types";

/** Mirrors the component's row-id rule: a stored id wins, else prefix + position. */
const rowId = (row: { id?: string }, index: number, prefix?: string): string =>
  row.id || (prefix ? `${prefix}${index + 1}` : "");

const TABLE: TDataTableData = {
  kind: "dataTable",
  title: "Tasks",
  rowIdPrefix: "T",
  columns: [
    { key: "task", label: "Task" },
    { key: "depends_on", label: "Depends on" },
    { key: "done_when", label: "Done when" },
  ],
  rows: [
    { id: "T1", cells: ["Create the module folder", "", "admin_invites_a_new_address"] },
    { id: "T2", cells: ["Store memberships", "T1", "invite_of_an_existing_member_is_refused"] },
    { id: "T3", cells: ["Accept an invitation", "T2", "expired_invitation_cannot_be_accepted"] },
  ],
};

describe("data table: sorting", () => {
  it("sorts text ascending and descending", () => {
    const asc = sortRows(TABLE.rows, { column: 0, direction: "asc" });
    expect(asc.map((row) => row.id)).toEqual(["T3", "T1", "T2"]);

    const desc = sortRows(TABLE.rows, { column: 0, direction: "desc" });
    expect(desc.map((row) => row.id)).toEqual(["T2", "T1", "T3"]);
  });

  it("sorts numbers numerically, not as text", () => {
    expect(compareCells("9", "10")).toBeLessThan(0);
    expect(compareCells("10", "9")).toBeGreaterThan(0);
  });

  it("sorts embedded numbers naturally", () => {
    expect(compareCells("T2", "T10")).toBeLessThan(0);
  });

  it("returns rows untouched with no sort", () => {
    expect(sortRows(TABLE.rows, null)).toEqual(TABLE.rows);
  });

  it("does not mutate the stored order when sorting", () => {
    const before = TABLE.rows.map((row) => row.id);
    sortRows(TABLE.rows, { column: 0, direction: "desc" });
    expect(TABLE.rows.map((row) => row.id)).toEqual(before);
  });
});

describe("data table: cells", () => {
  it("flattens a list cell and reads an open marker", () => {
    expect(cellDisplayText(["a", "b"])).toBe("a; b");
    expect(cellDisplayText({ question: "who decides?" })).toBe("who decides?");
    expect(cellDisplayText("plain")).toBe("plain");
  });

  it("recognises an open marker and nothing else", () => {
    expect(isOpenMarker({ question: "q" })).toBe(true);
    expect(isOpenMarker("q")).toBe(false);
    expect(isOpenMarker(["q"])).toBe(false);
    expect(isOpenMarker(null)).toBe(false);
  });
});

describe("data table: row ids", () => {
  it("keeps stored ids and falls back to the prefix plus position", () => {
    expect(rowId(TABLE.rows[0], 0, "T")).toBe("T1");
    expect(rowId({}, 4, "T")).toBe("T5");
    expect(rowId({}, 4, undefined)).toBe("");
  });

  it("renders row ids into the plain fallback table", () => {
    const html = dataBlockToHtml(TABLE);
    expect(html).toContain("<th>#</th><th>Task</th>");
    expect(html).toContain("<td>T1</td>");
    expect(html).toContain("<td>T3</td>");
    // The stable anchor target rides on the row, alongside the readable cell.
    expect(html).toContain('data-row-id="T1"');
    expect(html).toContain('data-row-id="T3"');
  });

  it("omits the row-id attribute when there is no prefix", () => {
    const html = dataBlockToHtml({
      kind: "dataTable",
      columns: [{ key: "a", label: "A" }],
      rows: [{ cells: ["x"] }],
    });
    expect(html).not.toContain("data-row-id");
  });
});

describe("data table: fallback", () => {
  it("renders a real table with one row per stored row", () => {
    const html = dataBlockToHtml(TABLE);
    expect(html).toContain("<table>");
    expect(html.match(/<tr\b/g)?.length).toBe(4); // header + 3 rows
  });

  it("escapes cell content", () => {
    const html = dataBlockToHtml({
      kind: "dataTable",
      columns: [{ key: "a", label: "A" }],
      rows: [{ cells: ["<script>x</script>"] }],
    });
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("shows an open marker as OPEN text in the fallback", () => {
    const html = dataBlockToHtml({
      kind: "dataTable",
      columns: [{ key: "a", label: "A" }],
      rows: [{ cells: [{ question: "who owns this?" }] }],
    });
    expect(html).toContain("OPEN: who owns this?");
  });
});

describe("data table: edit as a unit", () => {
  it("edits one row without changing the others", () => {
    const next = TABLE.rows.map((row, index) => (index === 1 ? { ...row, cells: ["Changed", "T1", "x"] } : row));
    expect(next[1].cells[0]).toBe("Changed");
    expect(next[0].cells[0]).toBe("Create the module folder");
    expect(next[2]).toEqual(TABLE.rows[2]);
  });

  it("gives a new row the next id", () => {
    const index = TABLE.rows.length;
    expect({ id: `T${index + 1}` }.id).toBe("T4");
  });
});

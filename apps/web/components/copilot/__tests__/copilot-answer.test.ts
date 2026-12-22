/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import type { TAICopilotToolResult } from "@plane/types";
import { answerCharts, answerSources, answerWorkItems, chartFromResult, resultKeyValues } from "../copilot-answer";

const result = (overrides: Partial<TAICopilotToolResult>): TAICopilotToolResult => ({
  id: "r1",
  tool: "search_work_items",
  result: {},
  arguments: {},
  ...overrides,
});

describe("answerWorkItems", () => {
  it("reads work items out of a search result with their state and assignees", () => {
    const items = answerWorkItems([
      result({
        result: {
          work_items: [
            {
              id: "i1",
              identifier: "OWNIT-1",
              name: "First",
              state_id: "s1",
              state_name: "Todo",
              priority: "high",
              assignees: [{ id: "u1", display_name: "Aarti" }],
            },
          ],
        },
        arguments: { project_id: "p1" },
      }),
    ]);

    expect(items).toEqual([
      {
        id: "i1",
        identifier: "OWNIT-1",
        name: "First",
        stateId: "s1",
        stateName: "Todo",
        stateGroup: undefined,
        stateColor: undefined,
        assigneeIds: ["u1"],
        assigneeNames: ["Aarti"],
        priority: "high",
        projectId: "p1",
        targetDate: undefined,
      },
    ]);
  });

  it("de-duplicates the same item read twice and skips failed results", () => {
    const items = answerWorkItems([
      result({ id: "a", result: { work_items: [{ id: "i1", identifier: "OWNIT-1", name: "First" }] } }),
      result({ id: "b", result: { work_items: [{ id: "i1", identifier: "OWNIT-1", name: "First" }] } }),
      result({ id: "c", tool: "search_work_items", result: { error: "denied" } }),
    ]);
    expect(items).toHaveLength(1);
  });
});

describe("chartFromResult", () => {
  it("draws a pie for a few categories", () => {
    const chart = chartFromResult(
      result({
        tool: "aggregate_work_items",
        result: {
          group_by: "state_group",
          metric: "count",
          groups: [
            { key: "started", name: "started", count: 3 },
            { key: "completed", name: "completed", count: 5 },
          ],
        },
      })
    );
    expect(chart?.kind).toBe("pie");
    expect(chart?.points).toEqual([
      { key: "completed", name: "completed", value: 5 },
      { key: "started", name: "started", value: 3 },
    ]);
  });

  it("draws velocity across cycles as a line", () => {
    const groups = Array.from({ length: 9 }, (_, index) => ({
      key: `c${index}`,
      name: `Cycle ${index}`,
      count: index,
    }));
    const chart = chartFromResult(result({ tool: "work_item_velocity", result: { cycles: groups } }));
    expect(chart?.kind).toBe("line");
    expect(chart?.points).toHaveLength(9);
  });

  it("draws a bar for a long list of groups", () => {
    const groups = Array.from({ length: 9 }, (_, index) => ({
      key: `m${index}`,
      name: `Module ${index}`,
      count: index,
    }));
    const chart = chartFromResult(
      result({ tool: "aggregate_work_items", result: { group_by: "module", metric: "count", groups } })
    );
    expect(chart?.kind).toBe("bar");
    expect(chart?.points).toHaveLength(9);
  });

  it("turns a burndown into remaining work with an ideal line", () => {
    const chart = chartFromResult(
      result({
        tool: "cycle_burndown",
        result: {
          cycle: "Sprint 4",
          start_date: "2026-01-01",
          total: 8,
          completed: 6,
          remaining: 2,
          points: [{ key: "2026-01-01", name: "2026-01-01", count: 6 }],
        },
      })
    );
    expect(chart?.kind).toBe("burndown");
    expect(chart?.title).toContain("Sprint 4");
    expect(chart?.summary).toEqual({ total: 8, completed: 6, remaining: 2 });
    expect(chart?.points[0]).toMatchObject({ value: 2, ideal: 8 });
  });

  it("refuses a result with no numbers", () => {
    expect(chartFromResult(result({ tool: "aggregate_work_items", result: { groups: [] } }))).toBeUndefined();
  });

  it("collects one chart per aggregate tool", () => {
    const charts = answerCharts([
      result({ id: "a", tool: "assignee_workload", result: { assignees: [{ key: "u1", name: "Aarti", count: 2 }] } }),
      result({ id: "b", tool: "search_work_items", result: { work_items: [] } }),
    ]);
    expect(charts).toHaveLength(1);
    expect(charts[0].title).toBe("Open work by assignee");
  });
});

const resolveProject = (ref?: string) => (ref === "p1" || ref === undefined ? "p1" : undefined);

describe("answerSources", () => {
  it("lists work items, pages and files once each, in read order", () => {
    const sources = answerSources(
      "acme",
      [
        result({
          id: "a",
          result: {
            work_items: [
              { id: "i1", identifier: "OWNIT-1" },
              { id: "i2", name: "Second" },
            ],
          },
          arguments: { project_id: "p1" },
        }),
        result({
          id: "b",
          tool: "search_pages",
          result: { pages: [{ id: "pg1", name: "Spec" }] },
          arguments: { project_id: "p1" },
        }),
        result({
          id: "c",
          tool: "vault_read_file",
          result: { name: "decisions.md" },
          arguments: { path: "docs/decisions.md" },
        }),
        result({ id: "d", tool: "search_work_items", result: { work_items: [{ id: "i1", identifier: "OWNIT-1" }] } }),
      ],
      resolveProject
    );
    expect(sources.map((source) => `${source.kind}:${source.label}`)).toEqual([
      "issue:OWNIT-1",
      "issue:Second",
      "page:Spec",
      "file:decisions.md",
    ]);
    expect(sources[0].href).toBe("/acme/projects/p1/issues/i1");
    expect(sources[2].href).toBe("/acme/projects/p1/pages/pg1");
    // A file has no route of its own.
    expect(sources[3].href).toBeUndefined();
  });
});

describe("resultKeyValues", () => {
  it("renders an unknown shape as readable rows instead of raw JSON", () => {
    const rows = resultKeyValues({ count: 3, restored: true, label: "OWNIT-1", items: [1, 2], nested: { a: 1, b: 2 } });
    expect(rows).toEqual([
      { key: "Count", value: "3" },
      { key: "Restored", value: "true" },
      { key: "Label", value: "OWNIT-1" },
      { key: "Items", value: "1, 2" },
      { key: "Nested", value: "2 fields" },
    ]);
  });

  it("never renders a wall of braces for a nested list", () => {
    const rows = resultKeyValues({ created: [{ id: "a" }, { id: "b" }] });
    expect(rows).toEqual([{ key: "Created", value: "2 items" }]);
  });
});

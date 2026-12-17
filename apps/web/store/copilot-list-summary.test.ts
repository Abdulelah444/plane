/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import {
  buildGroupedCounts,
  flattenIssueFilters,
  flattenScreenOrderIds,
  groupLabelFor,
  priorityLabel,
} from "../utils/copilot-list-summary";

const lookups = {
  getStateById: (id: string | null | undefined) => (id === "state-1" ? { name: "Backlog" } : undefined),
  getUserDetails: (id: string) => (id === "u-1" ? { display_name: "Alice" } : undefined),
  getCycleById: (id: string) => (id === "c-1" ? { name: "Sprint 4" } : null),
  getModuleById: (id: string) => (id === "m-1" ? { name: "Onboarding" } : null),
  getProjectById: (id: string) => (id === "p-1" ? { name: "Ownit", identifier: "OWNIT" } : undefined),
  getLabelById: (id: string) => (id === "l-1" ? { name: "backend" } : null),
};

describe("flattenIssueFilters", () => {
  it("flattens a group of conditions into the plain form", () => {
    const filters = flattenIssueFilters({ and: [{ priority__in: "high,medium" }, { state_id__in: "state-1" }] });
    expect(filters?.priority).toEqual(["high", "medium"]);
    expect(filters?.state).toEqual(["state-1"]);
  });

  it("flattens a single condition", () => {
    const filters = flattenIssueFilters({ assignee_id__in: "u-1,u-2" });
    expect(filters?.assignees).toEqual(["u-1", "u-2"]);
  });

  it("is null for empty input", () => {
    expect(flattenIssueFilters(undefined)).toBeNull();
    expect(flattenIssueFilters(null)).toBeNull();
  });
});

describe("groupLabelFor", () => {
  it("maps state, priority and assignee keys to labels", () => {
    expect(groupLabelFor("state", "state-1", lookups)).toBe("Backlog");
    expect(groupLabelFor("priority", "high", lookups)).toBe("High");
    expect(groupLabelFor("assignees", "u-1", lookups)).toBe("Alice");
    expect(groupLabelFor("cycle", "c-1", lookups)).toBe("Sprint 4");
    expect(groupLabelFor("project", "p-1", lookups)).toBe("OWNIT");
  });

  it("keeps the key when no label is known", () => {
    expect(groupLabelFor("state", "unknown", lookups)).toBe("unknown");
  });
});

describe("buildGroupedCounts", () => {
  it("labels counts by group and skips the total", () => {
    const counts = buildGroupedCounts({ "All Issues": 27, backlog: 25, started: 2 }, "state_detail.group", lookups);
    expect(counts).toEqual({ Backlog: 25, Started: 2 });
  });
});

describe("flattenScreenOrderIds", () => {
  it("returns the ungrouped all-issues list", () => {
    expect(flattenScreenOrderIds({ "All Issues": ["a", "b", "c"] })).toEqual(["a", "b", "c"]);
  });

  it("concatenates groups in key order", () => {
    expect(flattenScreenOrderIds({ g1: ["a", "b"], g2: ["c"] })).toEqual(["a", "b", "c"]);
  });

  it("concatenates sub-grouped rows in key order", () => {
    expect(flattenScreenOrderIds({ g1: { s1: ["a"], s2: ["b"] }, g2: { s1: ["c"] } })).toEqual(["a", "b", "c"]);
  });
});

describe("priorityLabel", () => {
  it("capitalizes priorities and falls back", () => {
    expect(priorityLabel("none")).toBe("None");
    expect(priorityLabel("custom")).toBe("custom");
  });
});

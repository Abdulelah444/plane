/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { ALL_ISSUES, ISSUE_PRIORITIES } from "@plane/constants";
import type { TWorkItemFilterExpression } from "@plane/types";

/**
 * Pure helpers that build the Copilot's "list" screen-context summary — a
 * compact, JSON-safe description of a collection the user is looking at: what
 * it is, how it is laid out and ordered, its per-group counts, and the first
 * rows in screen order. Kept free of React and MobX so it unit-tests cleanly.
 */

export type TCopilotListRow = {
  id: string;
  identifier: string;
  name: string;
  state: string | null;
  priority: string | null;
  assignees: string[];
  due_date: string | null;
};

/** The active filters, in the flat form the Copilot's ``list`` tool accepts. */
export type TCopilotListFilters = {
  state_group: string[] | null;
  state: string[] | null;
  priority: string[] | null;
  assignees: string[] | null;
  labels: string[] | null;
  created_by: string[] | null;
  cycle: string[] | null;
  module: string[] | null;
  target_date: string[] | null;
};

export type TCopilotListSummary = {
  /** What kind of collection this is, e.g. "work_items", "pages". */
  kind: string;
  /** A human phrase: "work items of project Ownit". */
  label: string;
  layout: string | null;
  group_by: string | null;
  sub_group_by: string | null;
  order_by: string | null;
  filters: TCopilotListFilters | null;
  /** Total items in the collection. */
  count: number;
  /** Count per group, keyed by a human group label (Backlog, Todo, …). */
  counts: Record<string, number>;
  /** How many rows ``items`` actually carries (≤ count). */
  shown: number;
  /** The first rows in screen order. */
  items: TCopilotListRow[];
};

export type TCopilotListLookups = {
  getStateById: (id: string | null | undefined) => { name?: string } | null | undefined;
  getUserDetails: (id: string) => { display_name?: string } | null | undefined;
  getCycleById: (id: string) => { name?: string } | null;
  getModuleById: (id: string) => { name?: string } | null;
  getProjectById: (id: string) => { name?: string; identifier?: string } | null | undefined;
  getLabelById: (id: string) => { name?: string } | null;
};

export const priorityLabel = (key: string | null | undefined): string =>
  ISSUE_PRIORITIES.find((priority) => priority.key === key)?.title ?? key ?? "None";

const CAPITALIZE = /^[a-z]/;
const smartCase = (value: string): string =>
  CAPITALIZE.test(value) ? value.charAt(0).toUpperCase() + value.slice(1) : value;

/** The rich-filter property keys (``state_id__in``) to the plain ``filters`` keys. */
const FILTER_PROPERTY_MAP: Record<string, keyof TCopilotListFilters> = {
  state_group: "state_group",
  state_id: "state",
  priority: "priority",
  assignee_id: "assignees",
  label_id: "labels",
  created_by_id: "created_by",
  cycle_id: "cycle",
  module_id: "module",
  target_date: "target_date",
  start_date: "target_date",
};

/**
 * Flatten the work-item rich-filter expression into the plain ``filters`` shape
 * the Copilot's list tool accepts. Group nodes (``{and: [...]}``) are walked,
 * ``__in`` values are comma-separated lists, single values are kept as one.
 */
export const flattenIssueFilters = (rich: TWorkItemFilterExpression | undefined | null): TCopilotListFilters | null => {
  const out: TCopilotListFilters = {
    state_group: null,
    state: null,
    priority: null,
    assignees: null,
    labels: null,
    created_by: null,
    cycle: null,
    module: null,
    target_date: null,
  };
  if (!rich || typeof rich !== "object") return null;

  const assign = (key: keyof TCopilotListFilters, value: unknown): void => {
    if (value === null || value === undefined || value === "") return;
    if (key === "target_date") {
      out.target_date = Array.isArray(out.target_date) ? out.target_date : [];
      if (!out.target_date.includes(String(value))) out.target_date.push(String(value));
      return;
    }
    const values = String(value)
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
    if (!values.length) return;
    out[key] = Array.from(new Set([...(out[key] ?? []), ...values]));
  };

  const walk = (node: unknown): void => {
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (!node || typeof node !== "object") return;
    const record = node as Record<string, unknown>;
    if (Array.isArray(record.and)) {
      record.and.forEach(walk);
      return;
    }
    for (const [rawKey, value] of Object.entries(record)) {
      const property = rawKey.split("__")[0];
      const target = FILTER_PROPERTY_MAP[property];
      if (!target) continue;
      assign(target, value);
    }
  };

  walk(rich);
  return out;
};

/** A human label for a grouping key, per the group-by option. */
export const groupLabelFor = (
  groupBy: string | null | undefined,
  key: string,
  lookups: TCopilotListLookups
): string => {
  // Skip over the empty "none" marker the server uses.
  if (!key || key === "None" || key === "NONE" || key === "null") return "None";
  switch (groupBy) {
    case "state":
      return lookups.getStateById(key)?.name ?? key;
    case "state_detail.group":
      return smartCase(key);
    case "priority":
      return priorityLabel(key);
    case "assignees":
    case "created_by":
      return lookups.getUserDetails(key)?.display_name ?? "None";
    case "labels":
      return lookups.getLabelById(key)?.name ?? key;
    case "cycle":
      return lookups.getCycleById(key)?.name ?? key;
    case "module":
      return lookups.getModuleById(key)?.name ?? key;
    case "project":
    case "team_project":
      return lookups.getProjectById(key)?.identifier ?? lookups.getProjectById(key)?.name ?? key;
    case "target_date":
      return smartCase(key);
    default:
      return key;
  }
};

/** Build a per-group count map with human labels, from ``groupedIssueCount``. */
export const buildGroupedCounts = (
  groupedIssueCount: Record<string, number> | undefined,
  groupBy: string | null | undefined,
  lookups: TCopilotListLookups
): Record<string, number> => {
  const counts: Record<string, number> = {};
  if (!groupedIssueCount) return counts;
  for (const [rawKey, count] of Object.entries(groupedIssueCount)) {
    if (rawKey === ALL_ISSUES) continue;
    // Sub-group keys are joined with "_" (getGroupKey); label by the group part.
    const groupKey = groupBy && rawKey.includes("_") ? rawKey.split("_")[0] : rawKey;
    const label = groupLabelFor(groupBy, groupKey, lookups);
    counts[label] = (counts[label] ?? 0) + count;
  }
  return counts;
};

export type TTissueIds = string[] | undefined | null;

/** A single flat list of issue ids in screen order, across any grouping. */
export const flattenScreenOrderIds = (groupedIssueIds: unknown): string[] => {
  if (!groupedIssueIds || typeof groupedIssueIds !== "object") return [];
  const groups = groupedIssueIds as Record<string, unknown>;
  if (Array.isArray(groups[ALL_ISSUES])) return groups[ALL_ISSUES] as string[];
  const ordered: string[] = [];
  for (const value of Object.values(groups)) {
    if (Array.isArray(value)) ordered.push(...(value as string[]));
    else if (value && typeof value === "object") {
      for (const inner of Object.values(value as Record<string, unknown>)) {
        if (Array.isArray(inner)) ordered.push(...(inner as string[]));
      }
    }
  }
  return ordered;
};

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TAICopilotToolResult } from "@plane/types";
import { chipHref, type CopilotEntityRef } from "./copilot-result-utils";

/**
 * Turns the tool results behind one answer into the shapes the chat renders:
 * work items for app-native cards, a chart spec from aggregate data, and the
 * Sources list every answer shows. Pure functions only, so the panel, the
 * "Save as page" and the "Insert into page" paths all share one reading.
 */

/** The aggregate tools that already return chart-shaped data. */
const AGGREGATE_TOOLS = new Set([
  "aggregate_work_items",
  "work_item_velocity",
  "cycle_burndown",
  "assignee_workload",
  "overdue_work_items",
  "work_item_trend",
]);

/** The read tools that return work items the card can show. */
const ITEM_LIST_TOOLS = new Set([
  "search_work_items",
  "list_work_items",
  "get_work_item",
  "read_work_item",
  "list_unassigned_work_items",
]);

const asString = (value: unknown): string => (typeof value === "string" ? value : "");
const asNumber = (value: unknown): number | undefined =>
  typeof value === "number" && Number.isFinite(value) ? value : undefined;
const asRecord = (value: unknown): Record<string, unknown> | undefined =>
  value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : undefined;

/** A work item as a chat card shows it. */
export type TCopilotAnswerWorkItem = {
  id: string;
  identifier: string;
  name: string;
  /** The state UUID, when the tool result carried it. */
  stateId?: string;
  /** The state name as the tool returned it (a fallback before the store resolves). */
  stateName?: string;
  stateGroup?: string;
  /** A colour from the tool result, when it carries one. */
  stateColor?: string;
  /** The assignee ids, when the tool result carried them. */
  assigneeIds: string[];
  /** The assignee display names the tool returned, as a fallback label. */
  assigneeNames: string[];
  priority?: string;
  projectId?: string;
  targetDate?: string;
};

/** Read one work item record defensively (tool results are loosely typed). */
function readWorkItem(record: Record<string, unknown>, fallbackProjectId?: string): TCopilotAnswerWorkItem | undefined {
  const id = asString(record.id);
  if (!id) return undefined;
  const state = asRecord(record.state);
  const assignees = Array.isArray(record.assignees) ? record.assignees : [];
  const assigneeIds = [
    ...new Set(
      assignees
        .map((assignee) => asString(assignee) || asString(asRecord(assignee)?.id))
        .filter((value) => value.length > 0)
    ),
  ];
  const assigneeNames = assignees
    .map((assignee) => {
      const entry = asRecord(assignee);
      return entry ? asString(entry.display_name) || asString(entry.name) || asString(entry.email) : "";
    })
    .filter((value) => value.length > 0);
  return {
    id,
    identifier: asString(record.identifier),
    name: asString(record.name) || asString(record.title) || "Work item",
    stateId: asString(record.state_id) || asString(state?.id) || undefined,
    stateName: asString(record.state_name) || asString(state?.name) || asString(record.state) || undefined,
    stateGroup: asString(record.state_group) || asString(state?.group) || undefined,
    stateColor: asString(state?.color) || asString(record.state_color) || undefined,
    assigneeIds,
    assigneeNames,
    priority: asString(record.priority) || undefined,
    projectId: asString(record.project_id) || fallbackProjectId,
    targetDate: asString(record.target_date) || undefined,
  };
}

/** Every work item an answer looked at, de-duplicated, in read order. */
export function answerWorkItems(results: TAICopilotToolResult[]): TCopilotAnswerWorkItem[] {
  const items: TCopilotAnswerWorkItem[] = [];
  const seen = new Set<string>();
  const push = (record: Record<string, unknown>, fallbackProjectId?: string) => {
    const item = readWorkItem(record, fallbackProjectId);
    if (!item || seen.has(item.id)) return;
    seen.add(item.id);
    items.push(item);
  };

  for (const result of results) {
    if (result.result?.error) continue;
    if (!ITEM_LIST_TOOLS.has(result.tool) && !result.tool.startsWith("get_") && !result.tool.startsWith("list_")) {
      continue;
    }
    const projectRef = asString(result.arguments?.project_id) || undefined;
    if (ITEM_LIST_TOOLS.has(result.tool) && (result.tool === "get_work_item" || result.tool === "read_work_item")) {
      if (result.result.id) push(result.result, projectRef);
      continue;
    }
    for (const key of ["work_items", "issues", "items", "results"]) {
      const list = result.result[key];
      if (!Array.isArray(list)) continue;
      for (const entry of list) {
        const record = asRecord(entry);
        if (record) push(record, projectRef);
      }
    }
  }
  return items;
}

export type TCopilotChartKind = "bar" | "line" | "pie" | "burndown";

/** One point of a chart spec. */
export type TCopilotChartPoint = {
  key: string;
  name: string;
  value: number;
  /** For burndown: the ideal straight line at this point. */
  ideal?: number;
};

/** A chart the answer can render with the app's own chart components. */
export type TCopilotChart = {
  kind: TCopilotChartKind;
  title: string;
  /** The metric the numbers represent, e.g. "Work items". */
  metricLabel: string;
  points: TCopilotChartPoint[];
  /** A second series to draw on a line chart (created vs completed). */
  comparison?: { label: string; points: TCopilotChartPoint[] };
  /** Shown under a burndown: total, completed and remaining. */
  summary?: { total: number; completed: number; remaining: number };
};

/** A short label for one aggregate tool, used as the chart title. */
function aggregateTitle(tool: string, groupBy?: string): string {
  switch (tool) {
    case "aggregate_work_items":
      return groupBy ? `Work items by ${groupBy.replace(/_/g, " ")}` : "Work items";
    case "work_item_velocity":
      return "Velocity";
    case "assignee_workload":
      return "Open work by assignee";
    case "overdue_work_items":
      return groupBy ? `Overdue by ${groupBy.replace(/_/g, " ")}` : "Overdue work items";
    case "work_item_trend":
      return "Created vs completed";
    default:
      return "Chart";
  }
}

/** Read one chart off a tool result, or undefined when it holds no numbers. */
export function chartFromResult(result: TAICopilotToolResult): TCopilotChart | undefined {
  const { tool } = result;
  const data = result.result ?? {};
  if (data.error || !AGGREGATE_TOOLS.has(tool)) return undefined;
  const groupBy = asString(data.group_by) || undefined;

  if (tool === "cycle_burndown") {
    const total = asNumber(data.total) ?? 0;
    const completed = asNumber(data.completed) ?? 0;
    const remaining = asNumber(data.remaining) ?? Math.max(0, total - completed);
    const daily = Array.isArray(data.points) ? data.points : [];
    // Cumulative completion: each day's count adds to what is already done.
    let done = Math.max(0, total - remaining);
    const points: TCopilotChartPoint[] = [];
    const start = asString(data.start_date);
    if (start) points.push({ key: start, name: start, value: done, ideal: total });
    for (const entry of daily) {
      const row = asRecord(entry);
      if (!row) continue;
      done += asNumber(row.count) ?? 0;
      const key = asString(row.key) || asString(row.name);
      points.push({ key, name: asString(row.name) || key, value: done });
    }
    // Remaining per point, with the ideal straight line from total to zero.
    const last = points.length - 1;
    const remainingPoints = points.map((point, index) => ({
      key: point.key,
      name: point.name,
      value: Math.max(0, total - point.value),
      ideal: total - (total * index) / (last === 0 ? 1 : last),
    }));
    return {
      kind: "burndown",
      title: asString(data.cycle) ? `Burndown · ${asString(data.cycle)}` : "Burndown",
      metricLabel: "Remaining",
      points: remainingPoints,
      summary: { total, completed, remaining },
    };
  }

  if (tool === "work_item_trend") {
    const rows = Array.isArray(data.points) ? data.points : [];
    const buckets = rows.flatMap((entry) => {
      const row = asRecord(entry);
      if (!row) return [];
      const label = asString(row.key) || asString(row.name);
      return [{ label, created: asNumber(row.created) ?? 0, completed: asNumber(row.completed) ?? 0 }];
    });
    if (buckets.length === 0) return undefined;
    return {
      kind: "line",
      title: aggregateTitle(tool),
      metricLabel: "Created",
      points: buckets.map((bucket) => ({ key: bucket.label, name: bucket.label, value: bucket.created })),
      comparison: {
        label: "Completed",
        points: buckets.map((bucket) => ({ key: bucket.label, name: bucket.label, value: bucket.completed })),
      },
    };
  }

  if (tool === "work_item_velocity") {
    const rows = Array.isArray(data.points) ? data.points : Array.isArray(data.cycles) ? data.cycles : [];
    const points = rows.flatMap((entry) => {
      const row = asRecord(entry);
      if (!row) return [];
      const key = asString(row.key) || asString(row.name);
      return [{ key, name: asString(row.name) || key, value: asNumber(row.count) ?? 0 }];
    });
    if (points.length === 0) return undefined;
    return {
      kind: points.length === 1 ? "bar" : "line",
      title: aggregateTitle(tool),
      metricLabel: "Completed",
      points,
    };
  }

  const rows = Array.isArray(data.groups) ? data.groups : Array.isArray(data.assignees) ? data.assignees : [];
  const points = rows.flatMap((entry) => {
    const row = asRecord(entry);
    if (!row) return [];
    const key = asString(row.key) || asString(row.name);
    return [{ key, name: asString(row.name) || key, value: asNumber(row.count) ?? 0 }];
  });
  if (points.length === 0) return undefined;
  // Distinct categories read best as a pie; long lists read as a bar.
  const kind: TCopilotChartKind =
    groupBy && ["state", "state_group", "assignee", "priority", "created_by"].includes(groupBy) && points.length <= 6
      ? "pie"
      : "bar";
  return {
    kind,
    title: aggregateTitle(tool, groupBy),
    // An assignee workload is measured in estimate points as well as counts,
    // so the note says which one the bar shows.
    metricLabel: asString(data.metric) === "estimate_sum" ? "Estimate points" : "Work items",
    // Newest/lowest first would hide the biggest bar; sort largest first.
    // oxlint-disable-next-line eslint-plugin-unicorn/no-array-sort
    points: [...points].sort((a, b) => b.value - a.value),
  };
}

/** Every chart an answer can draw, at most one per aggregate tool. */
export function answerCharts(results: TAICopilotToolResult[]): TCopilotChart[] {
  const charts: TCopilotChart[] = [];
  for (const result of results) {
    const chart = chartFromResult(result);
    if (chart) charts.push(chart);
  }
  return charts;
}

/** A source entry: an entity the answer used, with a deep link when we have one. */
export type TCopilotAnswerSource = CopilotEntityRef & { href?: string };

/** An entity kind a source can be (the chip kinds plus files and cycles). */
type TSourceKind = CopilotEntityRef["kind"] | "file" | "cycle";

/** The chip tools that name the entities they read. */
const SOURCE_TOOLS = new Set([
  "get_work_item",
  "read_work_item",
  "search_work_items",
  "get_module",
  "get_page",
  "read_page",
  "search_pages",
  "get_cycle",
  "get_view",
  "get_project_context",
]);

/**
 * Every entity an answer used, read from its read-tool results: work items,
 * modules and pages, de-duplicated across paged reads. Missing ``id`` fields
 * fall back to a path so a file read still shows up as a source.
 */
export function answerSources(
  workspaceSlug: string,
  results: TAICopilotToolResult[],
  resolveProjectId: (ref?: string) => string | undefined
): TCopilotAnswerSource[] {
  const sources: TCopilotAnswerSource[] = [];
  const seen = new Set<string>();
  const push = (kind: TSourceKind, id: string, label: string, projectRef?: string) => {
    const key = `${kind}-${id}`;
    if (seen.has(key)) return;
    seen.add(key);
    // Files and cycles have no route of their own, so they stay plain labels.
    let href: string | undefined;
    if (kind === "issue" || kind === "module" || kind === "page" || kind === "view") {
      href = chipHref(workspaceSlug, resolveProjectId(projectRef), {
        kind: kind as CopilotEntityRef["kind"],
        id,
        label,
      });
    }
    const source = { kind, id, label } as TCopilotAnswerSource;
    if (href) source.href = href;
    sources.push(source);
  };

  for (const result of results) {
    if (result.result?.error) continue;
    const projectRef = asString(result.arguments?.project_id) || undefined;
    const tool = result.tool;
    if (SOURCE_TOOLS.has(tool)) {
      if (tool === "get_work_item" || tool === "read_work_item") {
        const id = asString(result.result.id);
        if (id) push("issue", id, asString(result.result.identifier) || "Work item", projectRef);
      }
      const lists: [string, CopilotEntityRef["kind"]][] = [
        ["work_items", "issue"],
        ["issues", "issue"],
        ["pages", "page"],
      ];
      for (const [key, kind] of lists) {
        const list = result.result[key];
        if (!Array.isArray(list)) continue;
        for (const entry of list) {
          const record = asRecord(entry);
          const id = record ? asString(record.id) : "";
          if (!record || !id) continue;
          const label =
            asString(record.identifier) || asString(record.name) || asString(record.title) || asString(record.slug);
          push(kind, id, label || (kind === "issue" ? "Work item" : kind), projectRef);
        }
      }
      const singles: [string, TSourceKind][] = [
        ["module", "module"],
        ["page", "page"],
        ["cycle", "cycle"],
      ];
      for (const [field, kind] of singles) {
        const single = asRecord(result.result[field]);
        const id = single ? asString(single.id) : "";
        if (single && id) push(kind, id, asString(single.name) || kind, projectRef);
      }
      continue;
    }
    // A file read (an attachment or a vault file) still names its source.
    const name = asString(result.result.name) || asString(result.arguments?.path);
    if ((tool === "read_attachment" || tool === "vault_read_file") && name) push("file", name, name);
  }
  return sources;
}

/** A flat key/value row for a result shape the answer does not recognise. */
export type TCopilotKeyValue = { key: string; value: string };

/** A readable one-line rendering of a nested value. */
function renderValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value || "—";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return "None";
    if (value.every((entry) => typeof entry !== "object" || entry === null)) {
      return value.map((entry) => String(entry)).join(", ");
    }
    return `${value.length} item${value.length === 1 ? "" : "s"}`;
  }
  const record = asRecord(value);
  if (!record) return String(value);
  const name = asString(record.name) || asString(record.identifier) || asString(record.title);
  if (name) return name;
  const count = Object.keys(record).length;
  return `${count} field${count === 1 ? "" : "s"}`;
}

/**
 * The key/value view for a result shape nothing else renders: one readable row
 * per top-level field, instead of raw JSON. Nested values are summarised so the
 * panel never shows a wall of braces.
 */
export function resultKeyValues(result: Record<string, unknown>): TCopilotKeyValue[] {
  return Object.entries(result)
    .filter(([key]) => key !== "error")
    .map(([key, value]) => ({
      key: key.replace(/_/g, " ").replace(/^\w/, (letter) => letter.toUpperCase()),
      value: renderValue(value),
    }))
    .slice(0, 12);
}

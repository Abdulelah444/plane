/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * The chart spec the Copilot produces and the app draws.
 *
 * It lives here, in the shared types package, because three surfaces read it:
 * the chat answer (`apps/web/components/copilot`), the editor's chart data block
 * (which may not import from `apps/web`) and any future exporter. Pure types
 * only — nothing in this file depends on React or a chart library.
 */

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

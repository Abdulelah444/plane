/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ICycle } from "@plane/types";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";

/**
 * The Copilot context item for an open cycle: its dates, status, description and
 * progress (items per state group and a done percentage). Its items are carried
 * by the list layer, so this stays summary-only.
 */
export const useCycleScreenContext = (cycle: ICycle | null | undefined): TCopilotContextInput | null => {
  if (!cycle) return null;

  const total = cycle.total_issues ?? 0;
  const completed = cycle.completed_issues ?? 0;
  const donePercent = total > 0 ? Math.round((completed / total) * 100) : 0;

  return {
    type: "cycle",
    id: cycle.id,
    title: cycle.name,
    name: cycle.name,
    status: cycle.status ?? null,
    start_date: cycle.start_date ?? null,
    target_date: cycle.end_date ?? null,
    description_outline: cycle.description ?? null,
    progress: {
      total,
      completed,
      done_percent: donePercent,
      backlog: cycle.backlog_issues ?? 0,
      started: cycle.started_issues ?? 0,
      unstarted: cycle.unstarted_issues ?? 0,
      cancelled: cycle.cancelled_issues ?? 0,
    },
    total_issues: total,
  };
};

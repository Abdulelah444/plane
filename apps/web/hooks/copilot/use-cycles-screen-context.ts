/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ICycle } from "@plane/types";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// hooks
import { useCycle } from "@/hooks/store/use-cycle";

/** The statuses the cycles list treats as "active", current before upcoming. */
const ACTIVE_STATUSES = ["current", "upcoming"] as const;

const cycleSummary = (cycle: ICycle) => ({
  id: cycle.id,
  name: cycle.name,
  status: cycle.status,
  start_date: cycle.start_date ?? null,
  target_date: cycle.end_date ?? null,
  total: cycle.total_issues ?? 0,
  completed: cycle.completed_issues ?? 0,
});

/**
 * The Copilot context item for the cycles list: the project's active (current
 * and upcoming) cycles with their dates, status and item counts, so "what cycles
 * are open here" and "which cycle is current" answer from context. A single open
 * cycle is a separate, more-specific ``cycle`` layer.
 */
export const useCyclesScreenContext = (projectId?: string | null): TCopilotContextInput | null => {
  const { getProjectCycleIds, getCycleById } = useCycle();
  if (!projectId) return null;
  const cycleIds = getProjectCycleIds(projectId);
  if (!cycleIds || cycleIds.length === 0) return null;

  // Current before upcoming, screen order preserved within each status; built
  // with flatMap so the store's cycle list is never mutated in place.
  const active = ACTIVE_STATUSES.flatMap((status) =>
    cycleIds
      .map((id) => getCycleById(id))
      .filter((cycle): cycle is ICycle => cycle !== null && cycle.status?.toLowerCase() === status)
      .map(cycleSummary)
  ).slice(0, 12);

  if (active.length === 0) return null;

  return {
    type: "cycles",
    id: projectId,
    title: "Active cycles",
    count: active.length,
    cycles: active,
  };
};

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotContextInput } from "@/store/copilot-context.store";
// hooks
import { useAnalytics } from "@/hooks/store/use-analytics";

/**
 * The Copilot context item for the analytics screen: the active tab and the
 * current filters (projects, duration, cycle, module), so "what is this chart
 * showing" and "hmm, break that down by project" resolve against the right
 * scope without a re-ask.
 */
export const useAnalyticsScreenContext = (tab?: string): TCopilotContextInput => {
  const { currentTab, selectedProjects, selectedDuration, selectedCycle, selectedModule } = useAnalytics();

  return {
    type: "analytics",
    id: "analytics",
    title: "Analytics",
    tab: tab ?? currentTab,
    duration: selectedDuration,
    filters: {
      projects: selectedProjects,
      cycle: selectedCycle,
      module: selectedModule,
    },
  };
};

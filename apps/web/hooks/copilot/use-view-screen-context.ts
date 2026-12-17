/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { EIssuesStoreType, type IIssueFilters } from "@plane/types";
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// hooks
import { useIssues } from "@/hooks/store/use-issues";

type TViewLike = { id: string; name: string } | null | undefined;

/** A compact, JSON-safe summary of a view's active filters and grouping. */
const summarizeFilters = (filters: IIssueFilters | undefined): Record<string, unknown> => {
  const display = filters?.displayFilters;
  const rich = filters?.richFilters;
  return {
    group_by: display?.group_by ?? null,
    sub_group_by: display?.sub_group_by ?? null,
    layout: display?.layout ?? null,
    order_by: display?.order_by ?? null,
    show_empty_groups: display?.show_empty_groups ?? false,
    filters: rich ? JSON.stringify(rich).slice(0, 400) : null,
  };
};

/**
 * The Copilot context item for an open saved view, carrying its active filters
 * and grouping so "these results" or "what is this view filtering" resolve to
 * the view the user is looking at.
 */
export const useViewScreenContext = ({
  view,
  viewId,
  storeType,
}: {
  view: TViewLike;
  viewId: string | undefined;
  storeType: EIssuesStoreType.PROJECT_VIEW | EIssuesStoreType.GLOBAL;
}): TCopilotContextInput | null => {
  const { issuesFilter } = useIssues(storeType);
  if (!view || !view.id) return null;
  const filters = viewId ? issuesFilter?.getIssueFilters(viewId) : undefined;

  return {
    type: "view",
    id: view.id,
    title: view.name,
    name: view.name,
    ...summarizeFilters(filters),
  };
};

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { EIssuesStoreType, type IIssueFilters } from "@plane/types";
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// hooks
import { useIssues } from "@/hooks/store/use-issues";
import { useMember } from "@/hooks/store/use-member";
// utils
import { flattenIssueFilters } from "@/utils/copilot-list-summary";

type TViewLike =
  | {
      id?: string;
      name: string;
      owned_by?: string | null;
      access?: unknown;
      description?: string;
    }
  | null
  | undefined;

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
    filters: flattenIssueFilters(rich),
  };
};

/**
 * The Copilot context item for an open saved view: owner, its active filters
 * (plain, plus grouping/ordering) and how many items it currently matches, so
 * "what is this view filtering" and "how many are here" answer from context.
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
  const { issues, issuesFilter } = useIssues(storeType);
  const { getUserDetails } = useMember();
  if (!view || !view.id) return null;
  const filters = viewId ? issuesFilter?.getIssueFilters(viewId) : undefined;
  const itemCount = issues?.groupedIssueCount?.["All Issues"] ?? null;
  const ownerId = view.owned_by ?? null;

  return {
    type: "view",
    id: view.id,
    title: view.name,
    name: view.name,
    owner: ownerId ? (getUserDetails(ownerId)?.display_name ?? ownerId) : null,
    item_count: itemCount,
    ...summarizeFilters(filters),
  };
};

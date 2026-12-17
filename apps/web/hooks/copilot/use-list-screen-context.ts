/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { EIssuesStoreType, IIssueFilters } from "@plane/types";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useIssues } from "@/hooks/store/use-issues";
import { useLabel } from "@/hooks/store/use-label";
import { useMember } from "@/hooks/store/use-member";
import { useModule } from "@/hooks/store/use-module";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useCycle } from "@/hooks/store/use-cycle";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// utils
import {
  buildGroupedCounts,
  flattenIssueFilters,
  flattenScreenOrderIds,
  type TCopilotListLookups,
} from "@/utils/copilot-list-summary";

/**
 * The Copilot "list" layer for any issue collection on screen (a project's
 * work items, a module's or view's items, "your work", archives …). It carries
 * what the collection is, how it is laid out / grouped / ordered, the active
 * filters in the form the list tool accepts, the per-group counts, and the
 * first rows in screen order — so "how many are in backlog?" answers from
 * context and "list all of them" re-runs the same query with one tool call.
 */
export const useIssueListScreenContext = ({
  storeType,
  entityId,
  kind,
  label,
  maxItems = 30,
  orderedIds: orderedIdsOverride,
  count: countOverride,
}: {
  storeType: EIssuesStoreType;
  entityId: string | undefined;
  kind: string;
  label: string;
  maxItems?: number;
  /** For stores without a grouped-id map (drafts): the ids in screen order. */
  orderedIds?: string[];
  count?: number;
}): TCopilotContextInput | null => {
  const { issues, issuesFilter } = useIssues(storeType);
  const {
    issue: { getIssueById },
  } = useIssueDetail();
  const { getProjectById, getProjectIdentifierById } = useProject();
  const { getStateById } = useProjectState();
  const { getUserDetails } = useMember();
  const { getCycleById } = useCycle();
  const { getModuleById } = useModule();
  const { getLabelById } = useLabel();

  if (!entityId) return null;

  const filterStore = issuesFilter as { getIssueFilters?: (id: string) => IIssueFilters | undefined } | undefined;
  const filters = filterStore?.getIssueFilters?.(entityId);
  const display = filters?.displayFilters;

  const lookups: TCopilotListLookups = {
    getStateById,
    getUserDetails,
    getCycleById,
    getModuleById,
    getProjectById,
    getLabelById,
  };

  // Grouped data shape differs per store type (drafts expose only a flat id
  // list), so read it through a narrow optional type.
  const issueStore = issues as
    | { groupedIssueIds?: unknown; groupedIssueCount?: Record<string, number> }
    | null
    | undefined;
  const groupedIssueIds = issueStore?.groupedIssueIds;
  const groupedIssueCount = issueStore?.groupedIssueCount;
  const orderedIds = orderedIdsOverride ?? flattenScreenOrderIds(groupedIssueIds);
  const count = countOverride ?? groupedIssueCount?.["All Issues"] ?? orderedIds.length;

  const items = orderedIds
    .slice(0, maxItems)
    .map((issueId) => {
      const issue = getIssueById(issueId);
      if (!issue) return null;
      const projectIdentifier = getProjectIdentifierById(issue.project_id);
      const identifier =
        projectIdentifier && issue.sequence_id != null ? `${projectIdentifier}-${issue.sequence_id}` : issue.id;
      return {
        id: issue.id,
        identifier,
        name: issue.name,
        state: getStateById(issue.state_id)?.name ?? null,
        priority: issue.priority ?? null,
        assignees: (issue.assignee_ids ?? []).map(
          (assigneeId) => getUserDetails(assigneeId)?.display_name ?? assigneeId
        ),
        due_date: issue.target_date ?? null,
      };
    })
    .filter((row): row is NonNullable<typeof row> => row !== null);

  return {
    type: "list",
    id: entityId,
    title: label,
    kind,
    label,
    layout: display?.layout ?? null,
    group_by: display?.group_by ?? null,
    sub_group_by: display?.sub_group_by ?? null,
    order_by: display?.order_by ?? null,
    filters: flattenIssueFilters(filters?.richFilters),
    count,
    counts: buildGroupedCounts(groupedIssueCount, display?.group_by, lookups),
    shown: items.length,
    items,
  };
};

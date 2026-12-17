/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useMember } from "@/hooks/store/use-member";
import { useModule } from "@/hooks/store/use-module";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// utils
import { descriptionOutline } from "@/utils/copilot-description-outline";

/**
 * The Copilot context item for an open work item: identity plus a short summary
 * (state, priority, assignees, dates, parent, module, a description outline with
 * heading sizes, and the comment / sub-item counts) — never the body itself. The
 * model fetches content with its read tools when it needs it.
 */
export const useWorkItemScreenContext = (issueId?: string | null): TCopilotContextInput | null => {
  const {
    issue: { getIssueById },
    comment: { getCommentsByIssueId },
    subIssues: { subIssuesByIssueId },
  } = useIssueDetail();
  const { getProjectIdentifierById } = useProject();
  const { getStateById } = useProjectState();
  const { getUserDetails } = useMember();
  const { getModuleById } = useModule();

  if (!issueId) return null;
  const issue = getIssueById(issueId);
  if (!issue) return null;

  const projectIdentifier = getProjectIdentifierById(issue.project_id);
  const identifier =
    projectIdentifier && issue.sequence_id != null ? `${projectIdentifier}-${issue.sequence_id}` : issue.id;

  const state = getStateById(issue.state_id);
  const assignees = (issue.assignee_ids ?? []).map((assigneeId) => {
    const details = getUserDetails(assigneeId);
    return details?.display_name ?? assigneeId;
  });
  const parent = issue.parent_id ? getIssueById(issue.parent_id) : undefined;
  const parentIdentifier = parent
    ? (() => {
        const parentProjectIdentifier = getProjectIdentifierById(parent.project_id);
        return parentProjectIdentifier && parent.sequence_id != null
          ? `${parentProjectIdentifier}-${parent.sequence_id}`
          : parent.id;
      })()
    : undefined;
  const module = issue.module_ids?.length ? getModuleById(issue.module_ids[0]) : undefined;

  return {
    type: "work_item",
    id: issue.id,
    title: issue.name,
    identifier,
    name: issue.name,
    sequence_id: issue.sequence_id,
    state: state?.name,
    state_group: state?.group,
    priority: issue.priority,
    assignees,
    start_date: issue.start_date,
    target_date: issue.target_date,
    parent: parent ? { id: parent.id, name: parent.name, identifier: parentIdentifier } : null,
    module: module ? { id: module.id, name: module.name } : null,
    description_outline: descriptionOutline(issue.description_html),
    comments_count: getCommentsByIssueId(issue.id)?.length ?? 0,
    sub_items_count: subIssuesByIssueId(issue.id)?.length ?? issue.sub_issues_count ?? 0,
  };
};

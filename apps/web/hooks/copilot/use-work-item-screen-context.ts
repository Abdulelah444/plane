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
import { useCycle } from "@/hooks/store/use-cycle";
import { useLabel } from "@/hooks/store/use-label";
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// utils
import { descriptionOutline } from "@/utils/copilot-description-outline";

/** How many recent comments the work-item layer carries (newest last). */
const LAST_COMMENTS = 3;

/**
 * The Copilot context item for an open work item: identity plus a short summary
 * (state, priority, assignees, labels, cycle, estimate, dates, parent, module, a
 * description outline with heading sizes, the last few comments and the comment /
 * sub-item counts) — never the body itself. The model fetches content with its
 * read tools when it needs it.
 */
export const useWorkItemScreenContext = (issueId?: string | null): TCopilotContextInput | null => {
  const {
    issue: { getIssueById },
    comment: { getCommentsByIssueId, getCommentById },
    subIssues: { subIssuesByIssueId },
  } = useIssueDetail();
  const { getProjectIdentifierById } = useProject();
  const { getStateById } = useProjectState();
  const { getUserDetails } = useMember();
  const { getModuleById } = useModule();
  const { getCycleById } = useCycle();
  const { getLabelById } = useLabel();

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
  const labels = (issue.label_ids ?? []).map((labelId) => getLabelById(labelId)?.name).filter(Boolean) as string[];
  const cycle = issue.cycle_id ? (getCycleById(issue.cycle_id)?.name ?? null) : null;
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

  // The last few comments (plain text + author), newest last, so "what did they
  // say on this" answers from context without a read round-trip.
  const commentIds = getCommentsByIssueId(issue.id) ?? [];
  const lastComments: { actor: string | null; text: string }[] = [];
  for (const commentId of commentIds.slice(-LAST_COMMENTS)) {
    const comment = getCommentById(commentId);
    if (!comment) continue;
    const actor = comment.actor_detail?.display_name ?? comment.actor ?? null;
    const text = comment.comment_stripped?.trim();
    if (!text) continue;
    lastComments.push({ actor, text: text.slice(0, 280) });
  }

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
    labels,
    cycle,
    estimate: issue.estimate_point ?? null,
    start_date: issue.start_date,
    target_date: issue.target_date,
    parent: parent ? { id: parent.id, name: parent.name, identifier: parentIdentifier } : null,
    module: module ? { id: module.id, name: module.name } : null,
    description_outline: descriptionOutline(issue.description_html),
    last_comments: lastComments,
    comments_count: getCommentsByIssueId(issue.id)?.length ?? 0,
    sub_items_count: subIssuesByIssueId(issue.id)?.length ?? issue.sub_issues_count ?? 0,
  };
};

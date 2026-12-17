/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo } from "react";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useModule } from "@/hooks/store/use-module";
import { usePageStore, EPageStoreType } from "@/hooks/store/use-page-store";
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";

/**
 * The open entity the copilot is looking at, derived from the current route and
 * the peeked work item. This is what makes the copilot context-aware: instead
 * of only knowing the project, it also knows the work item, page or module the
 * user has open. Each entry is a compact, JSON-safe summary (id + name + enough
 * to locate the entity again), sent to the server as the turn's ``context``.
 */
export const useCopilotEntityContext = (): Record<string, unknown> => {
  // The open work item: the peek overview drives this observable, so the copilot
  // follows whichever work item the user is currently looking at.
  const {
    issue: { getIssueById },
    peekIssue,
  } = useIssueDetail();
  const { getProjectIdentifierById } = useProject();
  const { getModuleById } = useModule();
  const { getPageById } = usePageStore(EPageStoreType.PROJECT);
  const { moduleId, pageId } = useRouterParams();

  return useMemo(() => {
    const entityContext: Record<string, unknown> = {};

    if (peekIssue) {
      const workItem = getIssueById(peekIssue.issueId);
      if (workItem) {
        const projectIdentifier = getProjectIdentifierById(workItem.project_id);
        entityContext.work_item = {
          id: workItem.id,
          name: workItem.name,
          sequence_id: workItem.sequence_id,
          project_id: workItem.project_id,
          identifier: projectIdentifier ? `${projectIdentifier}-${workItem.sequence_id}` : workItem.id,
        };
      } else {
        // The store may not have the peeked item yet; the id still lets the
        // copilot read it via a tool once it fetches.
        entityContext.work_item = { id: peekIssue.issueId, project_id: peekIssue.projectId };
      }
    }

    if (moduleId) {
      const module = getModuleById(moduleId);
      entityContext.module = module
        ? { id: module.id, name: module.name, project_id: module.project_id }
        : { id: moduleId };
    }

    if (pageId) {
      const page = getPageById(pageId);
      entityContext.page = page ? { id: page.id, name: page.name } : { id: pageId };
    }

    return entityContext;
  }, [peekIssue, moduleId, pageId, getIssueById, getProjectIdentifierById, getModuleById, getPageById]);
};

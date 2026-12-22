/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotContextInput } from "@/store/copilot-context.store";
// hooks
import { useProject } from "@/hooks/store/use-project";

/**
 * The Copilot context item for the workspace projects directory: how many
 * projects there are and each project's identifier/name, so "which projects do
 * we have" and "find the one about X" answer from context. A single open project
 * is a separate, more-specific ``project`` layer.
 */
export const useProjectsListScreenContext = (): TCopilotContextInput | null => {
  const { workspaceProjectIds, getProjectById } = useProject();
  if (!workspaceProjectIds?.length) return null;

  const projects = workspaceProjectIds
    .map((id) => getProjectById(id))
    .filter((project) => project !== undefined)
    .map((project) => ({ id: project!.id, identifier: project!.identifier, name: project!.name }))
    .slice(0, 24);

  if (projects.length === 0) return null;

  return {
    type: "projects_list",
    id: "workspace",
    title: "Projects",
    count: workspaceProjectIds.length,
    projects,
  };
};

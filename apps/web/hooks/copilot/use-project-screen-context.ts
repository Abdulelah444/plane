/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { IProject } from "@plane/types";
// hooks
import { EPageStoreType, usePageStore } from "@/hooks/store/use-page-store";
import { useMember } from "@/hooks/store/use-member";
import { useModule } from "@/hooks/store/use-module";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";

/**
 * The Copilot context item for the open project, deeper than the old name +
 * identifier: its description, lead, member / module / page counts. (Per-state
 * item counts come from the board's list layer.) Still the least-specific layer.
 */
export const useProjectScreenContext = (project: IProject | null | undefined): TCopilotContextInput | null => {
  const { getUserDetails } = useMember();
  const { getProjectModuleIds } = useModule();
  const projectPageStore = usePageStore(EPageStoreType.PROJECT);

  if (!project) return null;

  const rawLead = project.project_lead;
  const lead =
    typeof rawLead === "string" && rawLead
      ? (getUserDetails(rawLead)?.display_name ?? null)
      : rawLead && typeof rawLead === "object" && "display_name" in rawLead
        ? rawLead.display_name
        : null;

  return {
    type: "project",
    id: project.id,
    title: project.name,
    name: project.name,
    identifier: project.identifier,
    description: project.description ? project.description.slice(0, 240) : null,
    lead,
    member_count: project.members?.length ?? null,
    module_count: getProjectModuleIds(project.id)?.length ?? null,
    page_count: projectPageStore.getCurrentProjectPageIds(project.id).length,
  };
};

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
// components
import { NotAuthorizedView } from "@/components/auth-screens/not-authorized-view";
import { PageHead } from "@/components/core/page-title";
import { ProjectAgentsSettings } from "@/components/settings/project/agents-settings";
import { SettingsContentWrapper } from "@/components/settings/content-wrapper";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useUserPermissions } from "@/hooks/store/user";
// local imports
import type { Route } from "./+types/page";
import { AgentsProjectSettingsHeader } from "./header";

function ProjectAgentsSettingsPage({ params }: Route.ComponentProps) {
  const { workspaceSlug, projectId } = params;
  const { allowPermissions, workspaceUserInfo } = useUserPermissions();
  const { currentProjectDetails: projectDetails } = useProject();

  const canPerformProjectAdminActions = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.PROJECT);
  const pageTitle = projectDetails?.name ? `${projectDetails.name} - Agents` : undefined;

  // Only a project admin changes how the copilot and its agents run here.
  if (workspaceUserInfo && !canPerformProjectAdminActions) {
    return <NotAuthorizedView section="settings" isProjectView className="h-auto" />;
  }

  return (
    <SettingsContentWrapper header={<AgentsProjectSettingsHeader />}>
      <PageHead title={pageTitle} />
      <ProjectAgentsSettings workspaceSlug={workspaceSlug.toString()} projectId={projectId.toString()} />
    </SettingsContentWrapper>
  );
}

export default observer(ProjectAgentsSettingsPage);

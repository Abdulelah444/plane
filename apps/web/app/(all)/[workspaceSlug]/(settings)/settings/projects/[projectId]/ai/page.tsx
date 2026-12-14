/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
// components
import { PageHead } from "@/components/core/page-title";
import { ProjectAISettingsForm } from "@/components/project/ai-settings-form";
import { SettingsContentWrapper } from "@/components/settings/content-wrapper";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useUserPermissions } from "@/hooks/store/user";
// local imports
import type { Route } from "./+types/page";
import { AIProjectSettingsHeader } from "./header";

function ProjectAISettingsPage({ params }: Route.ComponentProps) {
  const { workspaceSlug, projectId } = params;
  // store hooks
  const { currentProjectDetails } = useProject();
  const { allowPermissions } = useUserPermissions();
  // derived values
  const isAdmin = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.PROJECT, workspaceSlug, projectId);
  const pageTitle = currentProjectDetails?.name ? `${currentProjectDetails.name} - AI` : undefined;

  return (
    <SettingsContentWrapper header={<AIProjectSettingsHeader />}>
      <PageHead title={pageTitle} />
      <ProjectAISettingsForm workspaceSlug={workspaceSlug} projectId={projectId} isAdmin={isAdmin} />
    </SettingsContentWrapper>
  );
}

export default observer(ProjectAISettingsPage);

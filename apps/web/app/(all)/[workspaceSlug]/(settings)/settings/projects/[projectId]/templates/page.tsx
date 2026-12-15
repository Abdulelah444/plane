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
import { TemplatesSettingsForm } from "@/components/project/templates/templates-settings";
import { SettingsContentWrapper } from "@/components/settings/content-wrapper";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useUserPermissions } from "@/hooks/store/user";
// local imports
import type { Route } from "./+types/page";
import { TemplatesProjectSettingsHeader } from "./header";

function ProjectTemplatesSettingsPage({ params }: Route.ComponentProps) {
  const { workspaceSlug, projectId } = params;
  // store hooks
  const { currentProjectDetails } = useProject();
  const { allowPermissions } = useUserPermissions();
  // derived values
  const isAdmin = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.PROJECT, workspaceSlug, projectId);
  const pageTitle = currentProjectDetails?.name ? `${currentProjectDetails.name} - Templates` : undefined;

  return (
    <SettingsContentWrapper header={<TemplatesProjectSettingsHeader />}>
      <PageHead title={pageTitle} />
      <TemplatesSettingsForm workspaceSlug={workspaceSlug} projectId={projectId} isAdmin={isAdmin} />
    </SettingsContentWrapper>
  );
}

export default observer(ProjectTemplatesSettingsPage);

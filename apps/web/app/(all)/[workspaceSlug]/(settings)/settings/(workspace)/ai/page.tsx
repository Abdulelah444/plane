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
import { SettingsContentWrapper } from "@/components/settings/content-wrapper";
import { WorkspaceAISettingsForm } from "@/components/settings/workspace/ai-settings";
// hooks
import { useUserPermissions } from "@/hooks/store/user";
import { useWorkspace } from "@/hooks/store/use-workspace";
// local imports
import type { Route } from "./+types/page";
import { AIWorkspaceSettingsHeader } from "./header";

function WorkspaceAISettingsPage({ params }: Route.ComponentProps) {
  const { workspaceSlug } = params;
  // store hooks
  const { allowPermissions } = useUserPermissions();
  const { currentWorkspace } = useWorkspace();
  // derived values
  const isAdmin = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.WORKSPACE, workspaceSlug);
  const pageTitle = currentWorkspace?.name ? `${currentWorkspace.name} - Copilot` : undefined;

  // Admin only: every switch on this page is an admin's, and a member could
  // only read twelve disabled sections.
  if (!isAdmin) {
    return <NotAuthorizedView section="settings" className="h-auto" />;
  }

  return (
    <SettingsContentWrapper header={<AIWorkspaceSettingsHeader />}>
      <PageHead title={pageTitle} />
      <WorkspaceAISettingsForm workspaceSlug={workspaceSlug.toString()} isAdmin={isAdmin} />
    </SettingsContentWrapper>
  );
}

export default observer(WorkspaceAISettingsPage);

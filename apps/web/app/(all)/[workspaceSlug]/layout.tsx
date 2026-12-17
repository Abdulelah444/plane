/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Outlet } from "react-router";
import { AuthenticationWrapper } from "@/lib/wrappers/authentication-wrapper";
import { WorkspaceContentWrapper } from "@/components/workspace/content-wrapper";
import { AppRailVisibilityProvider } from "@/lib/app-rail";
import { GlobalModals } from "@/components/common/modal/global";
import { CopilotPanel } from "@/components/copilot/copilot-panel";
import { CopilotContextProviders } from "@/components/copilot/copilot-context-providers";
import { GenerationIndicator } from "@/components/copilot/generation-indicator";
import { WorkspaceAuthWrapper } from "@/layouts/auth-layout/workspace-wrapper";
import type { Route } from "./+types/layout";

export default function WorkspaceLayout(props: Route.ComponentProps) {
  const { workspaceSlug } = props.params;

  return (
    <AuthenticationWrapper>
      <WorkspaceAuthWrapper>
        <AppRailVisibilityProvider>
          <WorkspaceContentWrapper>
            <GlobalModals workspaceSlug={workspaceSlug} />
            <Outlet />
            {/* Available on every workspace route, not just editors. */}
            <CopilotPanel workspaceSlug={workspaceSlug} />
            {/* Global screen-context registration (selected rows, text selection). */}
            <CopilotContextProviders />
            {/* A generation outlives its modal, so its progress stays visible. */}
            <GenerationIndicator />
          </WorkspaceContentWrapper>
        </AppRailVisibilityProvider>
      </WorkspaceAuthWrapper>
    </AuthenticationWrapper>
  );
}

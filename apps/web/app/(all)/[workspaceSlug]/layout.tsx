/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Outlet } from "react-router";
import { useEffect } from "react";
import { AuthenticationWrapper } from "@/lib/wrappers/authentication-wrapper";
import { WorkspaceContentWrapper } from "@/components/workspace/content-wrapper";
import { AppRailVisibilityProvider } from "@/lib/app-rail";
import { GlobalModals } from "@/components/common/modal/global";
import { CopilotPanel } from "@/components/copilot/copilot-panel";
import { CopilotContextProviders } from "@/components/copilot/copilot-context-providers";
import { GenerationIndicator } from "@/components/copilot/generation-indicator";
import { generationTracker } from "@/store/generation-tracker.store";
import { useCommandPalette } from "@/hooks/store/use-command-palette";
import { WorkspaceAuthWrapper } from "@/layouts/auth-layout/workspace-wrapper";
import type { Route } from "./+types/layout";

export default function WorkspaceLayout(props: Route.ComponentProps) {
  const { workspaceSlug } = props.params;
  const { toggleCreateIssueModal } = useCommandPalette();

  // A full reload empties memory, but runs live on the server: restore them so
  // the indicator comes back and a click reopens the same run.
  useEffect(() => {
    generationTracker.restore();
  }, []);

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
            <GenerationIndicator
              onOpen={(runId) => {
                // Reopen the run: ask its host to open the panel on it, and open
                // the create modal (the host for issue/new-issue runs).
                generationTracker.requestReopen(runId);
                toggleCreateIssueModal(true);
              }}
            />
          </WorkspaceContentWrapper>
        </AppRailVisibilityProvider>
      </WorkspaceAuthWrapper>
    </AuthenticationWrapper>
  );
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { DEFAULT_GLOBAL_VIEWS_LIST } from "@plane/constants";
import { EIssuesStoreType } from "@plane/types";
// components
import { PageHead } from "@/components/core/page-title";
import { AllIssueLayoutRoot } from "@/components/issues/issue-layouts/roots/all-issue-layout-root";
// hooks
import { useWorkspace } from "@/hooks/store/use-workspace";
import { useGlobalView } from "@/hooks/store/use-global-view";
import { useCopilotContext } from "@/hooks/store/use-copilot-context";
import { useViewScreenContext } from "@/hooks/copilot/use-view-screen-context";
import type { Route } from "./+types/page";

function GlobalViewIssuesPage({ params }: Route.ComponentProps) {
  // router
  const { globalViewId } = params;
  // store hooks
  const { currentWorkspace } = useWorkspace();
  const { getViewDetailsById } = useGlobalView();
  // states
  const [isLoading, setIsLoading] = useState(false);

  // derived values
  const defaultView = DEFAULT_GLOBAL_VIEWS_LIST.find((view) => view.key === globalViewId);
  const pageTitle = currentWorkspace?.name ? `${currentWorkspace?.name} - All Views` : undefined;
  // register the open global view (with its active filters and grouping) as context.
  const globalView = globalViewId ? getViewDetailsById(globalViewId) : null;
  const viewContext = useViewScreenContext({
    view: globalView,
    viewId: globalViewId,
    storeType: EIssuesStoreType.GLOBAL,
  });
  useCopilotContext(viewContext);

  // handlers
  const toggleLoading = (value: boolean) => setIsLoading(value);
  return (
    <>
      <PageHead title={pageTitle} />
      <AllIssueLayoutRoot isDefaultView={!!defaultView} isLoading={isLoading} toggleLoading={toggleLoading} />
    </>
  );
}

export default observer(GlobalViewIssuesPage);

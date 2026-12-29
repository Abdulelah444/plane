/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Outlet } from "react-router";
// components
import { AppHeader } from "@/components/core/app-header";
import { ContentWrapper } from "@/components/core/content-wrapper";
import { ModuleIssuesHeader } from "./header";
import { ModuleIssuesMobileHeader } from "./mobile-header";

export default function ProjectModuleIssuesLayout() {
  return (
    <>
      <AppHeader
        header={<ModuleIssuesHeader />}
        mobileHeader={<ModuleIssuesMobileHeader />}
        // The module header stacks the breadcrumbs and the Work items | Page tabs,
        // so it must grow past the 48px single-row height instead of clipping the top row.
        rowClassName="min-h-12 h-auto py-2"
      />
      <ContentWrapper>
        <Outlet />
      </ContentWrapper>
    </>
  );
}

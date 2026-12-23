/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { useTranslation } from "@plane/i18n";
// components
import { IssueDescriptionVersionHistoryTrigger } from "@/components/issues/issue-detail/description-version-history/trigger";
// local imports
import { IssueDetailSidebarGroup } from "./sidebar-group";

/**
 * The sidebar section that opens a work item's description history, sitting with the metadata rows at the
 * bottom of the properties where pages keep their "Last edited by" row.
 */
export const IssueDetailSidebarHistorySection = observer(function IssueDetailSidebarHistorySection() {
  // translation
  const { t } = useTranslation();

  return (
    <IssueDetailSidebarGroup label={t("issue.description_versions.history")}>
      <IssueDescriptionVersionHistoryTrigger />
    </IssueDetailSidebarGroup>
  );
});

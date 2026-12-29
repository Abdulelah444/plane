/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import Link from "next/link";
import { Tab, Tabs, TabsList } from "@makeplane/propel/components/tabs";
import { useTranslation } from "@plane/i18n";
// hooks
import { usePageOpenThreadCount } from "@/components/pages/editor/comment-threads/open-thread-count";
import { useModuleTab } from "@/hooks/use-module-tab";

type Props = {
  workspaceSlug: string;
  projectId: string;
  moduleId: string;
  /** The module's linked page, when there is one: its open threads badge the Page tab. */
  pageId?: string | null;
};

/**
 * The module screen tabs. The active tab lives in the URL (`?tab=page`, default
 * Work items), so links and reloads keep it and the route stays the same.
 */
export const ModuleTabs = observer(function ModuleTabs(props: Props) {
  const { workspaceSlug, projectId, moduleId, pageId = null } = props;
  // plane hooks
  const { t } = useTranslation();
  // derived values
  const activeTab = useModuleTab();
  const basePath = `/${workspaceSlug}/projects/${projectId}/modules/${moduleId}`;
  const openThreadCount = usePageOpenThreadCount(workspaceSlug, projectId, pageId);
  const pageLabel =
    openThreadCount > 0 ? t("module.tabs.page_with_count", { count: openThreadCount }) : t("module.tabs.page");

  return (
    <Tabs variant="underline" value={activeTab}>
      {/* Bottom-aligned so the active bar sits on the header's bottom rule. */}
      <div className="flex self-stretch pt-2.5">
        <TabsList aria-label={t("module.tabs.label")}>
          <Tab
            value="work_items"
            label={t("module.tabs.work_items")}
            nativeButton={false}
            render={<Link href={basePath} />}
          />
          <Tab value="page" label={pageLabel} nativeButton={false} render={<Link href={`${basePath}?tab=page`} />} />
        </TabsList>
      </div>
    </Tabs>
  );
});

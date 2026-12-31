/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import Link from "next/link";
import { Tab, Tabs, TabsList } from "@makeplane/propel/components/tabs";
import { ChatOutline } from "@makeplane/propel/icons";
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
  // The linked-page count is a small badge beside the "Page" label; the open
  // thread count (with its comment icon) is a second, optional badge.
  const pageBadge =
    pageId || openThreadCount > 0 ? (
      <span
        className="bg-subtle inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-caption-xs-regular text-secondary"
        data-testid={openThreadCount > 0 ? "module-page-open-thread-badge" : "module-page-count-badge"}
        role="img"
        aria-label={
          openThreadCount > 0
            ? t("module.tabs.page_open_threads", { count: openThreadCount })
            : t("module.tabs.page_with_count", { count: 1 })
        }
      >
        {openThreadCount > 0 ? (
          <>
            <ChatOutline className="size-3" aria-hidden />
            <span aria-hidden>{openThreadCount}</span>
          </>
        ) : (
          <span aria-hidden>1</span>
        )}
      </span>
    ) : null;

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
          <Tab
            value="page"
            label={t("module.tabs.page")}
            icon={pageBadge}
            nativeButton={false}
            render={<Link href={`${basePath}?tab=page`} />}
          />
        </TabsList>
      </div>
    </Tabs>
  );
});

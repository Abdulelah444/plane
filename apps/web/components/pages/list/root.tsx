/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// types
import type { TPageNavigationTabs } from "@plane/types";
// components
import { ListLayout } from "@/components/core/list";
// plane web hooks
import type { EPageStoreType } from "@/hooks/store";
import { usePageStore } from "@/hooks/store";
import { useCopilotContext } from "@/hooks/store/use-copilot-context";
// local imports
import { PageListBlock } from "./block";

type TPagesListRoot = {
  pageType: TPageNavigationTabs;
  storeType: EPageStoreType;
};

export const PagesListRoot = observer(function PagesListRoot(props: TPagesListRoot) {
  const { pageType, storeType } = props;
  // store hooks
  const { getCurrentProjectFilteredPageIdsByTab, getPageById, getCurrentProjectPageIdsByTab } = usePageStore(storeType);
  // derived values
  const filteredPageIds = getCurrentProjectFilteredPageIdsByTab(pageType);
  const allPageIds = getCurrentProjectPageIdsByTab(pageType);
  // register the pages collection as a copilot list layer.
  const items = (filteredPageIds ?? []).slice(0, 30).map((pageId) => {
    const page = getPageById(pageId);
    return page ? { id: pageId, name: page.name ?? pageId } : { id: pageId, name: pageId };
  });
  useCopilotContext({
    type: "list",
    id: `pages:${pageType}`,
    title: "Pages",
    kind: "pages",
    label: "pages of this project",
    layout: "list",
    count: allPageIds?.length ?? 0,
    shown: items.length,
    items,
  });

  if (!filteredPageIds) return <></>;
  return (
    <ListLayout>
      {filteredPageIds.map((pageId) => (
        <PageListBlock key={pageId} pageId={pageId} storeType={storeType} />
      ))}
    </ListLayout>
  );
});

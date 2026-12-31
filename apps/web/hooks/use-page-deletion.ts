/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useState } from "react";
// ui
import { setToast } from "@plane/blocks/toast";
// plane web hooks
import type { EPageStoreType } from "@/hooks/store";
import { usePageStore } from "@/hooks/store";
import { useModule } from "@/hooks/store/use-module";
import type { TModulePageContext } from "@/components/pages/module-page-context";
// store
import type { TPageInstance } from "@/store/pages/base-page";

type Props = {
  page: TPageInstance;
  storeType: EPageStoreType;
  moduleContext?: TModulePageContext;
};

/** Strip tags so an empty page body reads as no content. */
const stripHtml = (html?: string): string => (html ?? "").replace(/<[^>]*>/g, "");

/**
 * Delete a page, archiving it first when needed (Plane deletes only archived
 * pages). In a module context the linked module is refreshed so its Page tab
 * empties, matching the "delete unlinks the module" rule on the backend.
 */
export const usePageDeletion = ({ page, storeType, moduleContext }: Props) => {
  const { removePage } = usePageStore(storeType);
  const { fetchModuleDetails } = useModule();
  const [isDeleting, setIsDeleting] = useState(false);

  const { id: pageId } = page;
  const isEmpty = stripHtml(page.description_html).trim().length === 0;

  const performDelete = useCallback(async () => {
    if (!pageId) return;
    setIsDeleting(true);
    try {
      if (!page.archived_at) await page.archive({ shouldSync: true });
      await removePage({ pageId });
      if (moduleContext) {
        await fetchModuleDetails(moduleContext.workspaceSlug, moduleContext.projectId, moduleContext.moduleId);
      }
      setToast({ type: "success", title: "Success!", message: "Page deleted successfully." });
    } catch {
      setToast({
        type: "error",
        title: "Error!",
        message: "Page could not be deleted. Please try again.",
      });
    } finally {
      setIsDeleting(false);
    }
  }, [page, pageId, removePage, moduleContext, fetchModuleDetails]);

  return { isDeleting, isEmpty, performDelete };
};

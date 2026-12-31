/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useState } from "react";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { useTranslation } from "@plane/i18n";
// plane web hooks
import { useModule } from "@/hooks/store/use-module";
import type { TModulePageContext } from "@/components/pages/module-page-context";

type Props = {
  /** Present only when the page is embedded in a module's Page tab. */
  moduleContext?: TModulePageContext;
  /** The page currently linked to the module — needed to re-link on undo. */
  pageId: string;
};

/**
 * Unlink the module's linked page and refresh the module so its Page tab empties.
 * A 10s "Undo" toast re-links the same page. A no-op outside a module context.
 */
export const useModulePageUnlink = ({ moduleContext, pageId }: Props) => {
  const { t } = useTranslation();
  const { unlinkModulePage, linkModulePage, fetchModuleDetails } = useModule();
  const [isUnlinking, setIsUnlinking] = useState(false);

  const performUnlink = useCallback(async () => {
    if (!moduleContext) return;
    const { workspaceSlug, projectId, moduleId } = moduleContext;
    setIsUnlinking(true);
    try {
      await unlinkModulePage(workspaceSlug, projectId, moduleId);
      await fetchModuleDetails(workspaceSlug, projectId, moduleId);
      setToast({
        type: "success",
        title: t("module.page.actions.unlink_success_title"),
        message: t("module.page.actions.unlink_success_message"),
        actionItems: [
          {
            // i18n-ignore: undo action label kept untranslated like the vault's
            label: "Undo",
            onClick: async () => {
              try {
                await linkModulePage(workspaceSlug, projectId, moduleId, pageId);
                await fetchModuleDetails(workspaceSlug, projectId, moduleId);
              } catch {
                setToast({
                  type: "error",
                  title: t("module.page.actions.link_error_title"),
                  message: t("module.page.actions.link_error_message"),
                });
              }
            },
          },
        ],
      });
    } catch {
      setToast({
        type: "error",
        title: t("module.page.actions.unlink_error_title"),
        message: t("module.page.actions.unlink_error_message"),
      });
    } finally {
      setIsUnlinking(false);
    }
  }, [moduleContext, pageId, unlinkModulePage, linkModulePage, fetchModuleDetails, t]);

  return { isUnlinking, performUnlink };
};

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useParams } from "next/navigation";
// ui
import { ConfirmDialog } from "@plane/blocks/dialog";
import { getPageName } from "@plane/utils";
// plane web hooks
import { useAppRouter } from "@/hooks/use-app-router";
import type { EPageStoreType } from "@/hooks/store";
import { useModule } from "@/hooks/store/use-module";
import { usePageDeletion } from "@/hooks/use-page-deletion";
import type { TModulePageContext } from "@/components/pages/module-page-context";
// store
import type { TPageInstance } from "@/store/pages/base-page";

type TConfirmPageDeletionProps = {
  isOpen: boolean;
  onClose: () => void;
  page: TPageInstance;
  storeType: EPageStoreType;
  /** Present when the page is embedded in a module's Page tab. */
  moduleContext?: TModulePageContext;
};

export const DeletePageModal = observer(function DeletePageModal(props: TConfirmPageDeletionProps) {
  const { isOpen, onClose, page, storeType, moduleContext } = props;
  const { moduleMap } = useModule();
  const { isDeleting, performDelete } = usePageDeletion({ page, storeType, moduleContext });
  const { pageId: routePageId } = useParams();
  const router = useAppRouter();

  // derived values
  const { id: pageId, name } = page;
  const linkedModules = moduleContext
    ? Object.values(moduleMap).filter((module) => module.page_id === pageId && !module.archived_at)
    : [];

  const handleClose = () => onClose();

  const handleDelete = async () => {
    await performDelete();
    handleClose();
    // On the standalone page route, step back to the pages list after deleting.
    if (!moduleContext && routePageId) router.back();
  };

  if (!page || !page.id) return null;

  return (
    <ConfirmDialog
      handleClose={handleClose}
      handleSubmit={handleDelete}
      isSubmitting={isDeleting}
      isOpen={isOpen}
      title="Delete page"
      content={
        <>
          {/* i18n-ignore: pre-existing hardcoded page-delete confirmation copy */}
          Are you sure you want to delete page{" "}
          <span className="font-medium break-words break-all text-primary">{getPageName(name)}</span>
          {/* i18n-ignore: page-delete confirmation copy follows the existing modal wording */}? This will also remove
          its comments and version history
          {linkedModules.length > 0 ? (
            <>
              {/* i18n-ignore: lists the modules that will lose the deleted page */}, and these linked modules will lose
              it:{" "}
              <span className="font-medium text-primary">{linkedModules.map((module) => module.name).join(", ")}</span>
            </>
          ) : (
            ""
          )}
          {/* i18n-ignore: page-delete confirmation copy follows the existing modal wording */}. This action cannot be
          undone.
        </>
      }
    />
  );
});

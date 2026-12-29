/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import { ConfirmDialog } from "@plane/blocks/dialog";
import { setToast } from "@plane/blocks/toast";
// hooks
import { useModule } from "@/hooks/store/use-module";
import { useUserPermissions } from "@/hooks/store/user";

type Props = {
  workspaceSlug: string;
  projectId: string;
  moduleId: string;
};

/**
 * "Unlink page" for the module's Page tab. Only project admins see it; the
 * page itself is never deleted, the module just stops showing it.
 */
export const ModulePageUnlinkButton = observer(function ModulePageUnlinkButton(props: Props) {
  const { workspaceSlug, projectId, moduleId } = props;
  // states
  const [isConfirmOpen, setIsConfirmOpen] = useState(false);
  const [isUnlinking, setIsUnlinking] = useState(false);
  // plane hooks
  const { t } = useTranslation();
  // store hooks
  const { getModuleById, unlinkModulePage } = useModule();
  const { allowPermissions } = useUserPermissions();
  // derived values
  const moduleDetails = getModuleById(moduleId);
  const canUnlink = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.PROJECT, workspaceSlug, projectId);

  if (!canUnlink || !moduleDetails?.page_id) return null;

  const handleUnlink = async () => {
    setIsUnlinking(true);
    try {
      await unlinkModulePage(workspaceSlug, projectId, moduleId);
      setIsConfirmOpen(false);
      setToast({
        type: "success",
        title: t("module.page.actions.unlink_success_title"),
        message: t("module.page.actions.unlink_success_message"),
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
  };

  return (
    <>
      <ConfirmDialog
        isOpen={isConfirmOpen}
        handleClose={() => !isUnlinking && setIsConfirmOpen(false)}
        handleSubmit={handleUnlink}
        title={t("module.page.actions.unlink_confirm_title")}
        content={t("module.page.actions.unlink_confirm_description")}
        primaryButtonText={{
          default: t("module.page.actions.unlink_confirm"),
          loading: t("module.page.actions.unlinking"),
        }}
        secondaryButtonText={t("common.cancel")}
        isSubmitting={isUnlinking}
        variant="warning"
      />
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label={t("module.page.actions.unlink")}
        onClick={() => setIsConfirmOpen(true)}
      />
    </>
  );
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { Icon } from "@makeplane/propel/components/icon";
import { HistoryOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";
// local imports
import { useDescriptionVersionHistory } from "./context";

/** The sidebar row that swaps a work item's description for its version history. */
export const IssueDescriptionVersionHistoryTrigger = observer(function IssueDescriptionVersionHistoryTrigger() {
  const { isActive, open } = useDescriptionVersionHistory();
  // translation
  const { t } = useTranslation();

  return (
    <button
      type="button"
      onClick={open}
      aria-pressed={isActive}
      className={cn(
        "flex w-full items-center gap-2 rounded-md p-1.5 text-body-sm-regular text-secondary transition-colors outline-none hover:bg-layer-transparent-hover",
        { "bg-layer-transparent-selected text-primary": isActive }
      )}
    >
      <Icon icon={HistoryOutline} />
      {t("issue.description_versions.version_history")}
    </button>
  );
});

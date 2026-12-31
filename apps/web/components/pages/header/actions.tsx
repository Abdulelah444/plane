/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// components
import { AskCopilotButton } from "@/components/copilot/ask-copilot-button";
// plane web hooks
import type { EPageStoreType } from "@/hooks/store";
// store
import type { TPageInstance } from "@/store/pages/base-page";
// types
import type { TContextMenuItem } from "@plane/blocks/context-menu";
// local imports
import type { TModulePageContext } from "../module-page-context";
import { PageOptionsDropdown } from "../editor/toolbar";
import { PageArchivedBadge } from "./archived-badge";
import { PageCopyLinkControl } from "./copy-link-control";
import { PageFavoriteControl } from "./favorite-control";
import { PageOfflineBadge } from "./offline-badge";
import { PageLockControl } from "./lock-control";

type Props = {
  page: TPageInstance;
  storeType: EPageStoreType;
  /** Extra rows for the page's "..." dropdown (module-specific actions). */
  extraOptions?: TContextMenuItem[];
  /** Present when the page is embedded in a module's Page tab. */
  moduleContext?: TModulePageContext;
};

export const PageHeaderActions = observer(function PageHeaderActions(props: Props) {
  const { page, storeType, extraOptions, moduleContext } = props;

  return (
    <div className="flex items-center gap-1">
      <PageArchivedBadge page={page} />
      <PageOfflineBadge page={page} />
      <PageLockControl page={page} />
      <AskCopilotButton suggestedPrompt={`Summarize this page (${page.name}).`} />
      <PageCopyLinkControl page={page} />
      <PageFavoriteControl page={page} />
      <PageOptionsDropdown
        page={page}
        storeType={storeType}
        extraOptions={extraOptions}
        moduleContext={moduleContext}
      />
    </div>
  );
});

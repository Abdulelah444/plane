/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton, type IconButtonSize, type IconButtonVariant } from "@makeplane/propel/components/icon-button";
import { PinFilled, PinOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import type { TPinnedItemEntityType } from "@plane/types";
// hooks
import { usePinnedItems } from "@/hooks/use-pinned-items";

type Props = {
  workspaceSlug: string;
  projectId: string;
  entityType: TPinnedItemEntityType;
  entityIdentifier: string;
  size?: IconButtonSize;
  variant?: IconButtonVariant;
  showTooltip?: boolean;
};

export const PinButton = observer(function PinButton(props: Props) {
  const {
    workspaceSlug,
    projectId,
    entityType,
    entityIdentifier,
    size = "sm",
    variant = "ghost",
    showTooltip = true,
  } = props;
  const { t } = useTranslation();
  // hook
  const { isPinned, togglePin } = usePinnedItems(workspaceSlug);
  // state
  const [pending, setPending] = useState(false);

  // derived
  const pinned = isPinned(entityType, entityIdentifier);
  const label = pinned ? t("home.pinned.unpin") : t("home.pinned.pin");

  const handleClick = async (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    e.preventDefault();
    if (!projectId || pending) return;
    setPending(true);
    try {
      await togglePin({ entity_type: entityType, entity_identifier: entityIdentifier, project_id: projectId });
    } finally {
      setPending(false);
    }
  };

  return (
    <IconButton
      type="button"
      variant={variant}
      size={size}
      showTooltip={showTooltip}
      loading={pending}
      onClick={handleClick}
      aria-label={label}
      aria-pressed={pinned}
      icon={<Icon icon={pinned ? PinFilled : PinOutline} />}
    />
  );
});

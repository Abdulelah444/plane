/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo } from "react";
import useSWR from "swr";
// plane types
import type { TPinnedItem, TPinnedItemEntityType, TPinnedItemTogglePayload } from "@plane/types";
// services
import { WorkspaceService } from "@/services/workspace.service";

const workspaceService = new WorkspaceService();

const pinnedItemsKey = (workspaceSlug: string) => `WORKSPACE_PINNED_ITEMS_${workspaceSlug}`;

/**
 * Shared per-workspace pin state for the home "Pinned items" widget and the
 * pin buttons on vault documents, modules and work items. Because everything
 * reads and mutates the same SWR key, toggling in one place updates the rest.
 */
export function usePinnedItems(workspaceSlug?: string) {
  const slug = workspaceSlug?.toString();
  const { data, isLoading, isValidating, mutate } = useSWR<TPinnedItem[]>(
    slug ? pinnedItemsKey(slug) : null,
    slug ? () => workspaceService.fetchPinnedItems(slug) : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  const items = useMemo(() => (Array.isArray(data) ? data.filter((item) => item.entity_data) : []), [data]);

  const isPinned = useCallback(
    (entityType: TPinnedItemEntityType, entityId: string) =>
      items.some((item) => item.entity_type === entityType && item.entity_identifier === entityId),
    [items]
  );

  const togglePin = useCallback(
    async (payload: TPinnedItemTogglePayload) => {
      if (!slug) throw new Error("Workspace slug is required");
      const response = await workspaceService.togglePinnedItem(slug, payload);
      // The same SWR key is shared by the widget and every pin button, so a
      // local revalidate updates them all.
      await mutate();
      return response;
    },
    [slug, mutate]
  );

  return {
    items,
    isLoading,
    isValidating,
    isPinned,
    togglePin,
    mutate,
  };
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";

/**
 * Re-run ``onRefresh`` when the copilot finishes applying approved actions, so
 * the list or board behind the panel shows the new items without a reload.
 *
 * The copilot store dispatches a `plane:copilot-refresh` event after each
 * decision it applies; pages subscribe here and refetch their own data.
 */
export function useCopilotRefresh(onRefresh: () => void): void {
  useEffect(() => {
    const handler = () => onRefresh();
    window.addEventListener("plane:copilot-refresh", handler);
    return () => window.removeEventListener("plane:copilot-refresh", handler);
  }, [onRefresh]);
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useContext } from "react";
// plane imports
import type { IVisualPlacePort } from "@plane/editor";
// local imports
import { StoreContext } from "@/lib/store-context";

/**
 * The port `@plane/editor`'s previews use to place a visual.
 *
 * The editor cannot reach the app's stores, so the app builds this bridge: the
 * copilot store owns the write (the same `insert_visual` proposal the chat's
 * Place menu runs), and the caller's issue store is how a work-item
 * description is written the one way the app writes it.
 */
export const useVisualPlacePort = (): IVisualPlacePort => {
  const context = useContext(StoreContext);
  const copilot = context.copilot;
  const place = useCallback<IVisualPlacePort["place"]>(
    async ({ source, target, identifier, caption }) => {
      const result = await copilot.placeVisual(context.router.workspaceSlug ?? "", {
        source,
        target,
        identifier,
        caption,
      });
      return result.ok ? { ok: true, message: result.message } : { ok: false, error: result.message };
    },
    // The store is stable; `workspaceSlug` is read per call.
    [copilot, context.router]
  );
  return { place };
};

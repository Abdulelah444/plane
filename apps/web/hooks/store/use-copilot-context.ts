/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useContext, useEffect, useRef } from "react";
// mobx store
import { StoreContext } from "@/lib/store-context";
import type { ICopilotContextStore, TCopilotContextInput } from "@/store/copilot-context.store";

export const useCopilotContextStore = (): ICopilotContextStore => {
  const context = useContext(StoreContext);
  if (context === undefined) throw new Error("useCopilotContext must be used within StoreProvider");
  return context.copilotContext;
};

/**
 * Register what is currently on screen with the Copilot's context registry.
 *
 * The item registers when the screen mounts (and whenever its identity changes)
 * and unregisters when it closes. Pass ``undefined``/``null`` to show nothing of
 * this kind, e.g. when the entity is still loading. The summary must stay short
 * and JSON-safe — never the full body; the model fetches content with its read
 * tools when it needs it.
 *
 * ``type`` + ``id`` are the stable identity: pinning and chip-removal key off it,
 * and a re-registered entity cancels an earlier one-shot removal.
 */
export const useCopilotContext = (input: TCopilotContextInput | null | undefined): void => {
  const store = useCopilotContextStore();
  const key = input ? `${input.type}:${input.id}` : null;
  const keyRef = useRef<string | null>(null);

  // Register/unregister keyed on the identity, so navigation re-keys cleanly.
  useEffect(() => {
    keyRef.current = key;
    if (key === null) return;
    if (input !== null && input !== undefined) store.register(input);
    return () => {
      if (keyRef.current !== null) store.unregister(keyRef.current);
      keyRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, key]);

  // Keep the live summary fresh as observables the screen depends on change.
  // The effect is keyed on the input's serialised content (not its identity,
  // which is a fresh object every render) so it only fires when the summary the
  // screen registered actually changed — never on an unrelated re-render.
  const snapshot = input === null || input === undefined ? null : JSON.stringify(input);
  useEffect(() => {
    if (key === null || input === null || input === undefined) return;
    store.update(key, input);
    // ``input`` is a fresh object every render; ``snapshot`` keys the effect on
    // its actual content instead, which is the dependency that matters here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, key, snapshot]);
};

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useState } from "react";

/**
 * Temporary feature flag for the Copilot composer's @-mentions and /-commands.
 *
 * The roadmap lands "one clear settings model" (workspace admin allows an
 * inline surface, each person can turn it off, default ON) as its own card. Until
 * that settings API exists, this reads a local per-user flag that defaults to ON
 * so the composer can be toggled by hand. Replace these functions with the real
 * settings read once the unified model ships.
 */

const STORAGE_KEY = "plane:copilot:composer-enabled";

/** Read the effective composer flag, defaulting to ON for new users. */
export function isCopilotComposerEnabled(): boolean {
  if (typeof window === "undefined") return true;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw === null ? true : raw === "true";
  } catch {
    return true;
  }
}

/** Persist the composer flag for the current user (temporary storage). */
export function setCopilotComposerEnabled(enabled: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    // Ignore quota/private-mode failures; the in-memory value still applies.
  }
}

/**
 * A small reactive hook around the temporary flag. Reads once on mount and
 * exposes a setter that keeps the local value and the store in sync, so the
 * composer can render its own on/off switch until the real settings model lands.
 */
export function useCopilotComposerEnabled(): [boolean, (enabled: boolean) => void] {
  const [enabled, setEnabled] = useState<boolean>(() => isCopilotComposerEnabled());
  const update = useCallback((value: boolean) => {
    setCopilotComposerEnabled(value);
    setEnabled(value);
  }, []);
  return [enabled, update];
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Mascot settings — a tiny module-level store persisted to localStorage,
 * so the launcher and the copilot panel share one source of truth and stay
 * in sync when a setting changes.
 *
 * Persisted settings are applied only AFTER mount, never during render:
 * reading localStorage while rendering would make the client's first render
 * differ from the server snapshot and break hydration (React error #418).
 */

import { useEffect, useSyncExternalStore } from "react";
import { DEFAULT_MASCOT_CONFIG } from "./mascot.config";
import type { MascotConfig } from "./mascot.config";

const STORAGE_KEY = "plane.copilot.mascot";

/** Starts as the default on both server and client — no hydration mismatch. */
let config: MascotConfig = DEFAULT_MASCOT_CONFIG;
const listeners = new Set<() => void>();

function emit(): void {
  listeners.forEach((listener) => listener());
}

function persist(): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // storage blocked — settings live for this session only
  }
}

function readStored(): MascotConfig {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return config;
    const parsed = JSON.parse(raw) as Partial<MascotConfig>;
    return {
      ...DEFAULT_MASCOT_CONFIG,
      ...parsed,
      colors: { ...DEFAULT_MASCOT_CONFIG.colors, ...(parsed.colors ?? {}) },
    };
  } catch {
    return config;
  }
}

/** Apply persisted settings (call from an effect, client-only). */
export function hydrateMascotConfig(): void {
  if (typeof window === "undefined") return;
  const stored = readStored();
  if (stored !== config) {
    config = stored;
    emit();
  }
}

export function getMascotConfig(): MascotConfig {
  return config;
}

export function updateMascotConfig(patch: Partial<MascotConfig>): void {
  config = { ...config, ...patch };
  persist();
  emit();
}

export function resetMascotConfig(): void {
  config = DEFAULT_MASCOT_CONFIG;
  try {
    window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore
  }
  emit();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useMascotConfig(): MascotConfig {
  // Runs after hydration, so the server and client first renders match.
  useEffect(() => {
    hydrateMascotConfig();
  }, []);
  return useSyncExternalStore(subscribe, getMascotConfig, getMascotConfig);
}

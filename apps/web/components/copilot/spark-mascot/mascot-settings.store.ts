/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Mascot settings — a tiny module-level store persisted to localStorage,
 * so the launcher and the copilot panel share one source of truth and stay
 * in sync when a setting changes.
 */

import { useSyncExternalStore } from "react";
import { DEFAULT_MASCOT_CONFIG } from "./mascot.config";
import type { MascotConfig } from "./mascot.config";

const STORAGE_KEY = "plane.copilot.mascot";

function load(): MascotConfig {
  if (typeof window === "undefined") return DEFAULT_MASCOT_CONFIG;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_MASCOT_CONFIG;
    const parsed = JSON.parse(raw) as Partial<MascotConfig>;
    return {
      ...DEFAULT_MASCOT_CONFIG,
      ...parsed,
      colors: { ...DEFAULT_MASCOT_CONFIG.colors, ...(parsed.colors ?? {}) },
    };
  } catch {
    return DEFAULT_MASCOT_CONFIG;
  }
}

let config: MascotConfig = load();
const listeners = new Set<() => void>();

function persist(): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // storage blocked — settings live for this session only
  }
}

function emit(): void {
  listeners.forEach((listener) => listener());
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
  return useSyncExternalStore(subscribe, getMascotConfig, getMascotConfig);
}

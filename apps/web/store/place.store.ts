/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, makeObservable, observable } from "mobx";
import type { TPlaceTarget } from "@/components/copilot/copilot-visual-place";

/**
 * Where a Place menu's write stands, while it runs.
 *
 * A visual is drawn the moment it arrives (a preview costs nothing); placing it
 * is the approved write, and this is the small amount of state the menu needs to
 * say what happened. One entry per visual, keyed by the visual's own key, so two
 * menus in the same answer never show each other's result.
 */
export type TPlaceState = {
  /** Which target is running, or null when nothing is. */
  busy: TPlaceTarget | null;
  /** What to tell the person once it finishes. */
  notice?: string;
  /** True when the last attempt failed, so the menu can show it as an error. */
  failed?: boolean;
};

export class PlaceStore {
  /** Per-visual place state, keyed by the visual's own key. */
  states: Record<string, TPlaceState> = {};

  constructor() {
    makeObservable(this, {
      states: observable,
      set: action,
      clear: action,
    });
  }

  get = (key: string): TPlaceState | undefined => this.states[key];

  set = (key: string, patch: Partial<TPlaceState>): void => {
    const current = this.states[key] ?? { busy: null };
    this.states = { ...this.states, [key]: { ...current, ...patch } };
  };

  clear = (key: string): void => {
    const { [key]: _removed, ...rest } = this.states;
    this.states = rest;
  };
}

/**
 * A visual's key: what makes one visual in an answer distinct from another. Two
 * diagrams with the same source are the same visual, and placing either is the
 * same placement.
 */
export function visualKey(source: { kind: string; diagram?: string; chart?: unknown; html?: string }): string {
  if (source.kind === "mermaid") return `mermaid:${source.diagram ?? ""}`;
  if (source.kind === "chart") return `chart:${JSON.stringify(source.chart ?? {})}`;
  return `html:${(source.html ?? "").length}:${(source.html ?? "").slice(0, 64)}`;
}

/**
 * The app's one place store.
 *
 * It is also hung on the root store (so a component can reach it with `usePlace`);
 * a store-level caller (the copilot store, running one placement) writes here
 * directly, which is what keeps a menu's label and its notice in step with the
 * request itself.
 */
export const placeStore = new PlaceStore();

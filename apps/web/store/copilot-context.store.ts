/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, computed, makeObservable, observable } from "mobx";

/**
 * The screen-context registry for the Copilot.
 *
 * Any screen registers what it is showing through ``useCopilotContext`` and
 * unregisters when it closes; no screen talks to the Copilot panel directly.
 * The registry is layered, not a single slot: a project, a module and the work
 * item open in peek can all register at once, and they are sent most-specific
 * first. The panel renders each live item as a chip and reads the final payload
 * at send time, so navigating between messages carries the new context.
 */

export type TCopilotContextType =
  | "text_selection"
  | "selected_rows"
  | "work_item"
  | "page"
  | "module"
  | "view"
  | "vault_file"
  | "vault_folder"
  | "templates"
  | "sticky_board"
  | "notifications"
  | "project";

/**
 * Specificity order, most specific first. A lower rank is sent (and shown)
 * before a higher one. The least specific layer — the project — is always last.
 */
export const COPILOT_CONTEXT_ORDER: Record<TCopilotContextType, number> = {
  text_selection: 0,
  selected_rows: 1,
  work_item: 2,
  page: 3,
  module: 4,
  view: 5,
  vault_file: 6,
  vault_folder: 7,
  templates: 8,
  sticky_board: 9,
  notifications: 10,
  project: 11,
};

/** Rough character budget for the whole context payload (about 400 tokens). */
export const COPILOT_CONTEXT_CHAR_BUDGET = 1600;

/** The argument a screen passes to ``useCopilotContext``: identity plus a short summary. */
export type TCopilotContextInput = {
  type: TCopilotContextType;
  /** A stable entity id, or a constant for singletons like the templates page. */
  id: string;
  title: string;
  /** Compact summary fields, JSON-safe, sent as-is (never the full body). */
  [key: string]: unknown;
};

/** A registered context item as it travels to the server. */
export type TCopilotContextItem = {
  type: TCopilotContextType;
  id: string;
  title: string;
  summary: Record<string, unknown>;
};

/** The payload shape sent to the Copilot as the turn's ``context``. */
export type TCopilotContextPayload = {
  screen: TCopilotContextItem[];
};

export type TCopilotContextChip = TCopilotContextItem & {
  /** ``type:id`` — the stable identity used for remove/pin. */
  key: string;
  pinned: boolean;
};

const keyOf = (item: TCopilotContextItem): string => `${item.type}:${item.id}`;

const itemOf = (input: TCopilotContextInput): TCopilotContextItem => {
  const { type, id, title, ...summary } = input;
  return { type, id, title, summary };
};

const encodeItem = (item: TCopilotContextItem): string =>
  JSON.stringify({ type: item.type, id: item.id, title: item.title, ...item.summary });

/** Sort most-specific (lowest rank) first, stable for equal ranks. */
export const orderItems = (items: TCopilotContextItem[]): TCopilotContextItem[] =>
  // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source array.
  [...items].sort((a, b) => {
    const rankA = COPILOT_CONTEXT_ORDER[a.type] ?? 99;
    const rankB = COPILOT_CONTEXT_ORDER[b.type] ?? 99;
    if (rankA !== rankB) return rankA - rankB;
    return a.title.localeCompare(b.title);
  });

/**
 * Drop the least specific items first, never the most specific. ``items`` must
 * already be ordered most-specific-first. If the single most-specific item
 * alone exceeds the budget, its summary is trimmed field by field until it fits.
 */
export const applyBudget = (
  items: TCopilotContextItem[],
  budget = COPILOT_CONTEXT_CHAR_BUDGET
): TCopilotContextItem[] => {
  const kept: TCopilotContextItem[] = [];
  let used = 0;
  for (const item of items) {
    const size = encodeItem(item).length;
    if (kept.length === 0 || used + size <= budget) {
      kept.push(item);
      used += size;
    } else {
      break;
    }
  }
  if (kept.length === 1 && encodeItem(kept[0]).length > budget) {
    kept[0] = trimToBudget(kept[0], budget);
  }
  return kept;
};

/** Trim one item's summary fields until its JSON encoding fits the budget. */
const trimToBudget = (item: TCopilotContextItem, budget: number): TCopilotContextItem => {
  const base = { type: item.type, id: item.id, title: item.title };
  if (JSON.stringify(base).length >= budget) {
    return { ...item, summary: {} };
  }
  const summary: Record<string, unknown> = {};
  let used = JSON.stringify({ ...base, ...summary }).length;
  for (const [key, value] of Object.entries(item.summary)) {
    const candidate = { ...base, ...summary, [key]: value };
    if (used + JSON.stringify({ [key]: value }).length <= budget) {
      summary[key] = value;
      used = JSON.stringify(candidate).length;
      if (used >= budget) break;
    } else if (typeof value === "string" && value.length > 0) {
      // A single oversized string field still contributes a truncated slice.
      const suffix = JSON.stringify({ [key]: "" }).length;
      const room = Math.max(0, budget - used - suffix - 2);
      const truncated = value.slice(0, Math.max(1, room));
      if (truncated) summary[key] = truncated;
      break;
    } else {
      break;
    }
  }
  return { ...item, summary };
};

export interface ICopilotContextStore {
  removed: string[];
  pinned: Record<string, TCopilotContextItem>;
  textSelection: string;

  register: (input: TCopilotContextInput) => void;
  update: (key: string, input: TCopilotContextInput) => void;
  unregister: (key: string) => void;
  removeItem: (key: string) => void;
  pinItem: (key: string) => void;
  unpinItem: (key: string) => void;
  setTextSelection: (text: string) => void;
  /** Capture the live DOM selection before a click collapses it. */
  captureTextSelection: () => void;
  /** Drop one-shot chip removals after a message was sent. */
  clearRemoved: () => void;
  /** Drop the text selection after it has been used for a message. */
  clearTextSelection: () => void;
  activeItems: TCopilotContextItem[];
  chips: TCopilotContextChip[];
  payload: TCopilotContextPayload;
}

export class CopilotContextStore implements ICopilotContextStore {
  /** Live registrations, keyed by ``type:id`` (last screen wins for the summary). */
  liveItems: Record<string, TCopilotContextItem> = {};
  /** Ref-count so two screens sharing an entity do not unregister each other. */
  liveCounts: Record<string, number> = {};
  /** Pinned snapshots that survive their screen unmounting. */
  pinned: Record<string, TCopilotContextItem> = {};
  /** Chip removals, in effect for the next message only. */
  removed: string[] = [];
  /** The user's current text selection on the page (mirrored by a provider). */
  textSelection = "";

  constructor() {
    makeObservable(this, {
      liveItems: observable,
      liveCounts: observable,
      pinned: observable,
      removed: observable,
      textSelection: observable,
      register: action,
      update: action,
      unregister: action,
      removeItem: action,
      pinItem: action,
      unpinItem: action,
      setTextSelection: action,
      captureTextSelection: action,
      clearRemoved: action,
      clearTextSelection: action,
      activeItems: computed,
      chips: computed,
      payload: computed,
    });
  }

  register = (input: TCopilotContextInput) => {
    const key = `${input.type}:${input.id}`;
    const item = itemOf(input);
    this.liveItems[key] = item;
    this.liveCounts[key] = (this.liveCounts[key] ?? 0) + 1;
    // A newly-registered entity re-appears even if its chip was removed earlier.
    this.removed = this.removed.filter((removedKey) => removedKey !== key);
  };

  update = (key: string, input: TCopilotContextInput) => {
    this.liveItems[key] = itemOf(input);
  };

  unregister = (key: string) => {
    const count = (this.liveCounts[key] ?? 0) - 1;
    if (count <= 0) {
      delete this.liveCounts[key];
      delete this.liveItems[key];
    } else {
      this.liveCounts[key] = count;
    }
  };

  removeItem = (key: string) => {
    if (!this.removed.includes(key)) this.removed.push(key);
  };

  pinItem = (key: string) => {
    const item = this.liveItems[key] ?? this.pinned[key];
    if (item) this.pinned[key] = item;
  };

  unpinItem = (key: string) => {
    delete this.pinned[key];
  };

  setTextSelection = (text: string) => {
    this.textSelection = text;
  };

  captureTextSelection = () => {
    if (typeof window === "undefined") return;
    const selection = window.getSelection()?.toString() ?? "";
    if (selection.trim()) this.textSelection = selection;
  };

  clearRemoved = () => {
    this.removed = [];
  };

  clearTextSelection = () => {
    this.textSelection = "";
  };

  /**
   * The items to send — and to show as chips — most specific first. Live
   * registrations win over pinned snapshots for the same entity, the user's
   * current text selection is prepended, one-shot removals are excluded, and
   * the least specific items are dropped first under the token budget.
   */
  get activeItems(): TCopilotContextItem[] {
    const merged = new Map<string, TCopilotContextItem>();
    for (const [key, item] of Object.entries(this.pinned)) merged.set(key, item);
    for (const [key, item] of Object.entries(this.liveItems)) merged.set(key, item);

    if (this.textSelection.trim()) {
      merged.set("text_selection:selection", {
        type: "text_selection",
        id: "selection",
        title: "Selected text",
        summary: { text: this.textSelection.slice(0, 2000) },
      });
    }

    const removed = new Set(this.removed);
    const items = [...merged.values()].filter((item) => !removed.has(keyOf(item)));
    return applyBudget(orderItems(items));
  }

  get chips(): TCopilotContextChip[] {
    return this.activeItems.map((item) => ({ ...item, key: keyOf(item), pinned: Boolean(this.pinned[keyOf(item)]) }));
  }

  get payload(): TCopilotContextPayload {
    return { screen: this.activeItems.map((item) => ({ ...item, summary: { ...item.summary } })) };
  }
}

export { keyOf as copilotContextKeyOf };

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
  | "writing_surface"
  | "text_selection"
  | "selected_rows"
  | "comment_thread"
  | "intake_item"
  | "work_item"
  | "page"
  | "module"
  | "cycle"
  | "view"
  | "list"
  | "cycles"
  | "analytics"
  | "vault_file"
  | "vault_folder"
  | "templates"
  | "sticky_board"
  | "notifications"
  | "projects_list"
  | "project"
  | "member";

/**
 * Specificity order, most specific first. A lower rank is sent (and shown)
 * before a higher one. The least specific layer — the project — is always last.
 */
export const COPILOT_CONTEXT_ORDER: Record<TCopilotContextType, number> = {
  writing_surface: 0,
  text_selection: 1,
  selected_rows: 2,
  comment_thread: 3,
  intake_item: 4,
  work_item: 5,
  page: 6,
  module: 7,
  cycle: 8,
  view: 9,
  list: 10,
  cycles: 11,
  analytics: 12,
  vault_file: 13,
  vault_folder: 14,
  templates: 15,
  sticky_board: 16,
  notifications: 17,
  projects_list: 18,
  project: 19,
  member: 20,
};

/**
 * Rough character budget for the whole context payload. Large enough for a
 * "list" layer to carry its counts, filters and up to 30 rows alongside the
 * single-item layers; lists shed rows (never counts or filters) when it is not.
 */
export const COPILOT_CONTEXT_CHAR_BUDGET = 8000;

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
  /** True when the user pinned this layer, so it persists across turns. */
  pinned?: boolean;
};

/**
 * Merge extra context inputs (e.g. the entities a user @-mentioned in a message)
 * into an existing screen list. Entities already on screen keep their live,
 * richer entry; new ones are appended, then the whole list is re-sorted and
 * re-budgeted so mentions never push a more-specific live layer out.
 */
export const mergeScreenContext = (
  base: TCopilotContextItem[],
  additions: TCopilotContextInput[]
): TCopilotContextItem[] => {
  const added = additions.map(itemOf);
  const seen = new Set(base.map(keyOf));
  const extra = added.filter((item) => !seen.has(keyOf(item)));
  return applyBudget(orderItems([...base, ...extra]));
};

/** The payload shape sent to the Copilot as the turn's ``context``. */
export type TCopilotContextPayload = {
  screen: TCopilotContextItem[];
};

export type TCopilotContextChip = TCopilotContextItem & {
  /** ``type:id`` — the stable identity used for remove/pin. */
  key: string;
  pinned: boolean;
  /** Epoch ms of when a pinned layer was snapshotted, present only when the
   * layer's live screen is gone (so the chip can say "snapshot from <time>"). */
  snapshotAt?: number;
};

/** The stable ``type:id`` identity of a context item. */
export const keyOf = (item: TCopilotContextItem): string => `${item.type}:${item.id}`;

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
 * already be ordered most-specific-first. A "list" layer that would overflow is
 * trimmed (rows first, then fields, never counts or filters) instead of dropped,
 * so the model still knows what is on screen and how to page for the rest. If
 * the single most-specific item alone exceeds the budget, its summary is
 * trimmed until it fits.
 */
export const applyBudget = (
  items: TCopilotContextItem[],
  budget = COPILOT_CONTEXT_CHAR_BUDGET
): TCopilotContextItem[] => {
  const kept: TCopilotContextItem[] = [];
  let used = 0;
  for (const item of items) {
    // The most specific layer is always kept; the others must fit in the rest.
    if (kept.length === 0) {
      kept.push(item);
      used += encodeItem(item).length;
      continue;
    }
    const size = encodeItem(item).length;
    if (used + size <= budget) {
      kept.push(item);
      used += size;
      continue;
    }
    // A list can shrink to fit (rows first, never counts/filters); a pinned
    // layer or a document the user kept in context is trimmed instead of
    // dropped, so pinning survives a budget squeeze. Any other non-list that
    // does not fit means we have run out of room for less-specific layers.
    if ((item.type === "list" || item.type === "vault_file" || item.pinned) && budget - used > 0) {
      const trimmed = trimToBudget(item, budget - used);
      kept.push(trimmed);
      used += encodeItem(trimmed).length;
    }
  }
  if (kept.length === 1 && encodeItem(kept[0]).length > budget) {
    kept[0] = trimToBudget(kept[0], budget);
  }
  return kept;
};

/** List-summary fields the budget must never sacrifice: the counts and filters
 * the model needs to re-run the query, plus the identifiers of the collection. */
const LIST_PROTECTED_FIELDS = new Set([
  "count",
  "counts",
  "filters",
  "shown",
  "total",
  "kind",
  "label",
  "layout",
  "group_by",
  "sub_group_by",
  "order_by",
]);

/** Trim one item's summary until its JSON encoding fits the budget. */
const trimToBudget = (item: TCopilotContextItem, budget: number): TCopilotContextItem => {
  const base = { type: item.type, id: item.id, title: item.title };
  if (JSON.stringify(base).length >= budget) {
    return { ...item, summary: {} };
  }

  // Lists shed their item rows first — from the tail, screen order preserved —
  // before any field is dropped, so the counts and filters always survive.
  if (item.type === "list" && Array.isArray(item.summary.items) && item.summary.items.length > 0) {
    const summary: Record<string, unknown> = { ...item.summary };
    let items = item.summary.items as unknown[];
    while (items.length > 0) {
      if (JSON.stringify({ ...base, ...summary, items }).length <= budget) break;
      items = items.slice(0, -1);
    }
    summary.items = items;
    summary.shown = items.length;
    if (JSON.stringify({ ...base, ...summary }).length <= budget) {
      return { ...item, summary };
    }
  }

  // A background AI draft keeps its target and its task — the two fields the
  // Copilot needs to say "rewrite this for a work item description" — and sheds
  // the document window first, then its own text from the end, so even a huge
  // selection still travels as a request the model can act on.
  if (item.type === "writing_surface") {
    const summary: Record<string, unknown> = {};
    let used = JSON.stringify(base).length;
    for (const key of ["target", "task", "instruction"]) {
      const value = item.summary[key];
      if (typeof value !== "string" || value.length === 0) continue;
      if (used + JSON.stringify({ [key]: value }).length > budget) continue;
      summary[key] = value;
      used = JSON.stringify({ ...base, ...summary }).length;
    }
    for (const key of ["original", "document"]) {
      const value = item.summary[key];
      if (typeof value !== "string" || value.length === 0) continue;
      const suffix = JSON.stringify({ [key]: "" }).length;
      const room = Math.max(0, budget - used - suffix - 2);
      if (room > 0) {
        summary[key] = value.slice(0, room);
        used = JSON.stringify({ ...base, ...summary }).length;
      }
    }
    return { ...item, summary };
  }

  // A pinned document (vault_file) keeps its paging fields — path, project id,
  // outline — and sheds only the first-page text when the budget is tight, so a
  // pinned file stays addressable even when its text cannot all ship.
  if (item.type === "vault_file") {
    const summary: Record<string, unknown> = {};
    let used = JSON.stringify(base).length;
    for (const key of ["path", "project_id", "name", "file_type", "size", "outline", "total_chars", "truncated"]) {
      const value = item.summary[key];
      if (value === undefined) continue;
      const encoded = JSON.stringify({ [key]: value }).length;
      if (used + encoded <= budget) {
        summary[key] = value;
        used = JSON.stringify({ ...base, ...summary }).length;
      }
    }
    const text = item.summary.text;
    if (typeof text === "string" && text.length > 0) {
      const suffix = JSON.stringify({ text: "" }).length;
      const room = Math.max(0, budget - used - suffix);
      if (room > 0) summary.text = text.slice(0, room);
    }
    return { ...item, summary };
  }

  const summary: Record<string, unknown> = {};
  let used = JSON.stringify({ ...base, ...summary }).length;
  for (const [key, value] of Object.entries(item.summary)) {
    // Counts and filters are never dropped, even if they overflow the budget.
    if (LIST_PROTECTED_FIELDS.has(key)) {
      summary[key] = value;
      continue;
    }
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

/**
 * The one-shot "run in background" context: the text an inline-AI draft was
 * asked to replace, in the place it was asked about. Captured by the review
 * dialog when the user sends the request to the Copilot instead of waiting in
 * the editor, and picked up by the panel at send time.
 *
 * It is its own layer, never the free-form text selection: a selection made by
 * hand while the panel is open must not hijack a background request that is
 * still waiting in the input.
 */
export type TCopilotWritingSurface = {
  /** Where the draft goes when accepted: "work item description", "page body", "a comment". */
  label: string;
  /** The inline-edit task the request came from (``improve``, ``custom``, …). */
  task: string;
  /** The user's own instruction, for the ``/ai`` free-form task. */
  prompt?: string;
  /** The text the draft will replace, as plain text (absent for ``continue``). */
  original?: string;
  /** The nearby document text, so the Copilot can match the writing around it. */
  document?: string;
};

export interface ICopilotContextStore {
  removed: string[];
  pinned: Record<string, TCopilotContextItem>;
  textSelection: string;
  /** A background inline-AI request waiting to be sent from the panel, if any. */
  writingSurface: TCopilotWritingSurface | null;

  register: (input: TCopilotContextInput) => void;
  update: (key: string, input: TCopilotContextInput) => void;
  unregister: (key: string) => void;
  removeItem: (key: string) => void;
  pinItem: (key: string) => void;
  unpinItem: (key: string) => void;
  setTextSelection: (text: string) => void;
  /** Hold a background inline-AI request until the panel sends it. */
  setWritingSurface: (surface: TCopilotWritingSurface | null) => void;
  /** Drop the background request after it has been sent (or abandoned). */
  clearWritingSurface: () => void;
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
  /** When each pinned layer was snapshotted, for the "snapshot from <time>" chip. */
  pinnedAt: Record<string, number> = {};
  /** Chip removals, in effect for the next message only. */
  removed: string[] = [];
  /** The user's current text selection on the page (mirrored by a provider). */
  textSelection = "";
  /** A background inline-AI request waiting for the panel's next send. */
  writingSurface: TCopilotWritingSurface | null = null;

  constructor() {
    makeObservable(this, {
      liveItems: observable,
      liveCounts: observable,
      pinned: observable,
      pinnedAt: observable,
      removed: observable,
      textSelection: observable,
      writingSurface: observable.ref,
      register: action,
      update: action,
      unregister: action,
      removeItem: action,
      pinItem: action,
      unpinItem: action,
      setTextSelection: action,
      setWritingSurface: action,
      clearWritingSurface: action,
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
    if (item) {
      this.pinned[key] = item;
      this.pinnedAt[key] = Date.now();
    }
  };

  unpinItem = (key: string) => {
    delete this.pinned[key];
    delete this.pinnedAt[key];
  };

  setTextSelection = (text: string) => {
    this.textSelection = text;
  };

  setWritingSurface = (surface: TCopilotWritingSurface | null) => {
    this.writingSurface = surface;
  };

  clearWritingSurface = () => {
    this.writingSurface = null;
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
   * The items to send — and to show as chips — most specific first. A
   * background inline-AI request is prepended in place of the text selection
   * (it names the text it would replace), then the user's current text
   * selection, then live registrations (which win over pinned snapshots for the
   * same entity); one-shot removals are excluded and the least specific items
   * are dropped first under the token budget.
   */
  get activeItems(): TCopilotContextItem[] {
    const merged = new Map<string, TCopilotContextItem>();
    for (const [key, item] of Object.entries(this.pinned)) merged.set(key, item);
    for (const [key, item] of Object.entries(this.liveItems)) merged.set(key, item);

    if (this.writingSurface) {
      const { label, task, prompt, original, document } = this.writingSurface;
      merged.set("writing_surface:draft", {
        type: "writing_surface",
        id: "draft",
        title: label,
        summary: {
          target: label,
          task,
          ...(prompt ? { instruction: prompt } : {}),
          ...(original ? { original: original.slice(0, 4000) } : {}),
          ...(document ? { document: document.slice(0, 2400) } : {}),
        },
      });
    }
    // A background draft names its own text; a hand-made selection on top of it
    // would name a second, unrelated one, so the draft wins.
    if (this.textSelection.trim() && !this.writingSurface) {
      merged.set("text_selection:selection", {
        type: "text_selection",
        id: "selection",
        title: "Selected text",
        summary: { text: this.textSelection.slice(0, 2000) },
      });
    }

    const removed = new Set(this.removed);
    const items = [...merged.values()]
      .filter((item) => !removed.has(keyOf(item)))
      // oxlint-disable-next-line no-map-spread -- copy-on-write: never mutate the store's live/pinned items.
      .map((item) => ({ ...item, pinned: Boolean(this.pinned[keyOf(item)]) }));
    return applyBudget(orderItems(items));
  }

  get chips(): TCopilotContextChip[] {
    return this.activeItems.map((item) => {
      const key = keyOf(item);
      const isPinned = Boolean(this.pinned[key]);
      // A pinned layer whose live screen is gone is a frozen snapshot; tag it
      // with the time it was snapshotted so the panel can say "snapshot from …".
      const snapshotAt = isPinned && !this.liveItems[key] ? this.pinnedAt[key] : undefined;
      return { ...item, key, pinned: isPinned, ...(snapshotAt !== undefined ? { snapshotAt } : {}) };
    });
  }

  get payload(): TCopilotContextPayload {
    return { screen: this.activeItems.map((item) => ({ ...item, summary: { ...item.summary } })) };
  }
}

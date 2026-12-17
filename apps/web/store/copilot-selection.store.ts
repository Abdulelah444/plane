/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, computed, makeObservable, observable, runInAction } from "mobx";
import { computedFn } from "mobx-utils";

/**
 * A lightweight multi-select whose only purpose is the Copilot's "these". It is
 * deliberately independent of ``useBulkOperationStatus`` and the bulk-select
 * machinery (no reload confirmation, no group/active/keyboard handling): rows
 * and cards offer a hover-revealed checkbox, shift-click selects a range, and a
 * long-press toggles on a phone.
 */
export interface ICopilotSelectionStore {
  selectedIds: string[];
  screenOrder: string[];
  isSelectionActive: boolean;
  count: number;
  lastSelectedId: string | null;
  isSelected: (id: string) => boolean;
  toggle: (id: string, shiftKey?: boolean) => void;
  select: (id: string) => void;
  setScreenOrder: (ids: string[]) => void;
  clear: () => void;
}

export class CopilotSelectionStore implements ICopilotSelectionStore {
  selectedIds: string[] = [];
  /** The rows in screen order, to compute a shift-click range between two. */
  screenOrder: string[] = [];
  lastSelectedId: string | null = null;

  constructor() {
    makeObservable(this, {
      selectedIds: observable,
      screenOrder: observable,
      lastSelectedId: observable,
      isSelectionActive: computed,
      count: computed,
      toggle: action,
      select: action,
      setScreenOrder: action,
      clear: action,
    });
  }

  get isSelectionActive() {
    return this.selectedIds.length > 0;
  }

  get count() {
    return this.selectedIds.length;
  }

  isSelected = computedFn((id: string): boolean => this.selectedIds.includes(id));

  setScreenOrder = (ids: string[]) => {
    runInAction(() => {
      this.screenOrder = ids;
    });
  };

  toggle = (id: string, shiftKey = false) => {
    runInAction(() => {
      if (shiftKey && this.lastSelectedId && this.screenOrder.length > 0) {
        const from = this.screenOrder.indexOf(this.lastSelectedId);
        const to = this.screenOrder.indexOf(id);
        if (from !== -1 && to !== -1) {
          const [start, end] = from < to ? [from, to] : [to, from];
          const range = this.screenOrder.slice(start, end + 1);
          for (const rangeId of range) {
            if (!this.selectedIds.includes(rangeId)) this.selectedIds.push(rangeId);
          }
          this.lastSelectedId = id;
          return;
        }
      }
      if (this.selectedIds.includes(id)) {
        this.selectedIds = this.selectedIds.filter((selectedId) => selectedId !== id);
      } else {
        this.selectedIds.push(id);
      }
      this.lastSelectedId = id;
    });
  };

  select = (id: string) => {
    runInAction(() => {
      if (!this.selectedIds.includes(id)) this.selectedIds.push(id);
      this.lastSelectedId = id;
    });
  };

  clear = () => {
    runInAction(() => {
      this.selectedIds = [];
      this.lastSelectedId = null;
    });
  };
}

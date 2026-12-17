/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { CopilotSelectionStore } from "./copilot-selection.store";

describe("CopilotSelectionStore", () => {
  it("toggles a single id and clears", () => {
    const store = new CopilotSelectionStore();
    store.toggle("a");
    expect(store.selectedIds).toEqual(["a"]);
    store.toggle("a");
    expect(store.selectedIds).toEqual([]);
    store.select("b");
    expect(store.count).toBe(1);
    store.clear();
    expect(store.isSelectionActive).toBe(false);
  });

  it("selects a shift-click range in screen order", () => {
    const store = new CopilotSelectionStore();
    store.setScreenOrder(["a", "b", "c", "d", "e"]);
    store.toggle("a");
    store.toggle("d", true);
    expect(store.selectedIds).toEqual(["a", "b", "c", "d"]);
  });
});

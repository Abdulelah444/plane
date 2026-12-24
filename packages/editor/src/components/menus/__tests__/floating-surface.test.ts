/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { isNearWindow, isOnScreen, LAYER, selectionRect } from "../bubble-menu/floating-surface";

const rect = (left: number, top: number, right: number, bottom: number) => ({ left, top, right, bottom });

/** An editor stand-in that reads coordinates from a selection it is told about. */
const editorWith = (selection: { empty: boolean; from: number; to: number }, coords: Record<number, number[]>) => ({
  state: { selection },
  view: {
    coordsAtPos: (position: number) => {
      const [left, top, right, bottom] = coords[position] ?? [0, 0, 0, 0];
      return { left, top, right, bottom };
    },
  },
});

describe("the selection's rectangle", () => {
  it("covers both ends of a multi-line selection", () => {
    const editor = editorWith({ empty: false, from: 1, to: 9 }, { 1: [100, 200, 160, 220], 9: [40, 240, 90, 260] });

    expect(selectionRect(editor)).toEqual(rect(40, 200, 160, 260));
  });

  it("is null for an empty selection, unless a target supplies its own", () => {
    const editor = editorWith({ empty: true, from: 3, to: 3 }, {});

    expect(selectionRect(editor)).toBeNull();
    expect(selectionRect(editor, rect(1, 2, 3, 4))).toEqual(rect(1, 2, 3, 4));
  });
});

describe("where a selection sits relative to the window", () => {
  it("is on screen when it overlaps the window at all", () => {
    expect(isOnScreen(rect(10, 10, 110, 30))).toBe(true);
    expect(isOnScreen(rect(-40, 10, 10, 30))).toBe(true);
    expect(isOnScreen(rect(10, 900, 110, 930))).toBe(false);
  });

  it("keeps its bar just past an edge, and drops it a screen away", () => {
    const height = window.innerHeight;

    expect(isNearWindow(rect(10, height + 20, 110, height + 40))).toBe(true);
    expect(isNearWindow(rect(10, height * 2 + 100, 110, height * 2 + 120))).toBe(false);
    expect(isNearWindow(rect(-30, 10, -2, 30))).toBe(true);
  });
});

/** The number inside a Tailwind layer class (`z-[55]` → 55). */
const layerValue = (layer: string) => Number(layer.match(/-?\d+/)?.[0]);

describe("the layer scale", () => {
  it("sits above the editor, panels and the Copilot, and below modals and toasts", () => {
    const value = layerValue;

    expect(value(LAYER.editorFloat)).toBeGreaterThan(50);
    expect(value(LAYER.editorFloat)).toBeLessThan(value(LAYER.editorPopover));
    expect(value(LAYER.editorPopover)).toBeLessThan(value(LAYER.modal));
    expect(value(LAYER.modal)).toBeLessThan(value(LAYER.toast));
  });
});

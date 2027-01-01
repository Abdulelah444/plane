/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  constrainLauncherPoint,
  defaultLauncherPoint,
  FLOATING_MIN_HEIGHT,
  FLOATING_MIN_WIDTH,
  nudgeAwayFromSidePanels,
} from "../window-geometry";

const dockedPanel = () => {
  vi.spyOn(window, "innerWidth", "get").mockReturnValue(1440);
  vi.spyOn(window, "innerHeight", "get").mockReturnValue(900);
  const panel = document.createElement("aside");
  panel.setAttribute("data-variant", "docked");
  document.body.appendChild(panel);
  // The panel is docked on the right: 380px wide, full-height, left edge at 1060.
  vi.spyOn(panel, "getBoundingClientRect").mockReturnValue({
    x: 1060,
    left: 1060,
    top: 0,
    width: 380,
    height: 900,
    right: 1440,
    bottom: 900,
  } as DOMRect);
};

describe("nudgeAwayFromSidePanels", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("moves the launcher left of an open docked side panel", () => {
    dockedPanel();
    // The orb's top-left corner near the bottom-right (inside the panel's span).
    const nudged = nudgeAwayFromSidePanels({ x: 1400, y: 820 }, 80);

    // Its right edge must clear the panel's left edge.
    expect(nudged.x + 80).toBeLessThanOrEqual(1060);
  });

  it("uses the launcher's real width, not the configured size, when measured", () => {
    dockedPanel();

    // The launcher is 180px wide in reality (the person resized it), not 80px.
    const launcher = document.createElement("button");
    launcher.setAttribute("data-testid", "copilot-launcher");
    document.body.appendChild(launcher);
    vi.spyOn(launcher, "getBoundingClientRect").mockReturnValue({
      x: 0,
      left: 0,
      top: 0,
      width: 180,
      height: 40,
      right: 180,
      bottom: 40,
    } as DOMRect);

    const nudged = nudgeAwayFromSidePanels({ x: 1400, y: 860 }, 80);

    // The whole measured box must be pushed left of the panel.
    expect(nudged.x + 180).toBeLessThanOrEqual(1060);
  });

  it("leaves the launcher where it is when no side panel is open", () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(1440);
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(900);

    const nudged = nudgeAwayFromSidePanels({ x: 1300, y: 820 }, 80);

    expect(nudged.x).toBe(1300);
    expect(nudged.y).toBe(820);
  });
});

describe("the launcher's spot", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("defaults to a 24px margin from the window's bottom-right corner", () => {
    expect(defaultLauncherPoint(80, { width: 1440, height: 900 })).toEqual({ x: 1440 - 80 - 24, y: 900 - 80 - 24 });
  });

  it("is null before the window size is known (the server render)", () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(0);
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(0);
    expect(defaultLauncherPoint(80)).toBeNull();
  });

  it("is clamped inside the window while dragging, on load and on resize", () => {
    expect(constrainLauncherPoint({ x: 5000, y: -50 }, 80, { width: 1024, height: 600 })).toEqual({ x: 944, y: 0 });
    expect(constrainLauncherPoint({ x: 10, y: 10 }, 80, { width: 1024, height: 600 })).toEqual({ x: 10, y: 10 });
  });

  it("pulls a spot saved on a bigger window back inside a smaller one", () => {
    // Saved on a 1440x900 window, opened in a 390x844 one.
    expect(constrainLauncherPoint({ x: 1336, y: 796 }, 80, { width: 390, height: 844 })).toEqual({ x: 310, y: 764 });
  });
});

describe("the floating window's minimums", () => {
  it("keeps the header on one row: 380 wide, 320 tall", () => {
    expect(FLOATING_MIN_WIDTH).toBe(380);
    expect(FLOATING_MIN_HEIGHT).toBe(320);
  });
});

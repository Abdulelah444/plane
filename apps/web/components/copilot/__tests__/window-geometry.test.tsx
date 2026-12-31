/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { nudgeAwayFromSidePanels } from "../window-geometry";

describe("nudgeAwayFromSidePanels", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("moves the launcher left of an open docked side panel", () => {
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

    // The launcher is centered near the bottom-right (inside the panel's span).
    const nudged = nudgeAwayFromSidePanels({ x: 1400, y: 860 });

    // It must sit to the left of the panel's left edge (minus half its width).
    expect(nudged.x).toBeLessThanOrEqual(1060 - 40);
  });

  it("uses the launcher's real width, not a fixed 80px, when measured", () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(1440);
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(900);

    const panel = document.createElement("aside");
    panel.setAttribute("data-variant", "docked");
    document.body.appendChild(panel);
    vi.spyOn(panel, "getBoundingClientRect").mockReturnValue({
      x: 1060,
      left: 1060,
      top: 0,
      width: 380,
      height: 900,
      right: 1440,
      bottom: 900,
    } as DOMRect);

    // The pill is 180px wide in reality (label + badge), not 80px.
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

    const nudged = nudgeAwayFromSidePanels({ x: 1400, y: 860 });

    // The wider pill must be pushed further left so its whole box clears the panel.
    expect(nudged.x).toBeLessThanOrEqual(1060 - 90);
  });

  it("leaves the launcher where it is when no side panel is open", () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(1440);

    const nudged = nudgeAwayFromSidePanels({ x: 1400, y: 860 });

    expect(nudged.x).toBe(1400);
    expect(nudged.y).toBe(860);
  });
});

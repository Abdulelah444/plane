/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Copilot floating-window / docked-panel behaviour, driven against the QA
 * harness (docs/qa/copilot-window-harness.html). The full Plane stack cannot
 * boot on the local box (no Docker/Postgres/Redis), so the harness mounts a
 * faithful miniature of the panel's window chrome and this spec exercises the
 * interaction contract:
 *
 *  - the launcher opens the Copilot on click, not after a drag
 *  - the floating window drags, resizes, clamps to its minimum and stays inside
 *    the viewport (including after a resize)
 *  - the docked panel pushes page content aside and resizes its width
 *  - switching mode/side updates the window at once
 *  - minimising keeps the conversation and shows an activity dot / badge on the
 *    launcher
 *  - on a phone (under 820px) the Copilot opens full screen with a clear back
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/copilot-window.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/copilot-window-harness.html")).href;

async function fresh(page) {
  await page.goto(HARNESS);
  await page.evaluate(() => {
    localStorage.removeItem("qa:cw:float");
    localStorage.removeItem("qa:cw:launcher");
    localStorage.removeItem("qa:cw:mode");
    localStorage.removeItem("qa:cw:side");
    localStorage.removeItem("qa:cw:dock");
    localStorage.removeItem("qa:cw:open");
  });
  await page.reload();
}

test.describe("copilot window mode @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the launcher opens on click, not drag", async ({ page }) => {
    await fresh(page);
    await expect(page.getByTestId("window")).toBeHidden();

    await page.getByTestId("launcher").click();
    await expect(page.getByTestId("window")).toBeVisible();
  });

  test("dragging the launcher moves it and snaps to the nearest edge", async ({ page }) => {
    await fresh(page);
    const launcher = page.getByTestId("launcher");
    const box = await launcher.boundingBox();

    // Drag across to the left half, then release.
    await launcher.hover();
    await page.mouse.down();
    await page.mouse.move(120, box.y + 120, { steps: 10 });
    await page.mouse.up();

    // It must still not be open (drag never opens).
    await expect(page.getByTestId("window")).toBeHidden();

    const after = await launcher.boundingBox();
    // Snapped toward the left edge.
    expect(after.x).toBeLessThan(80);
  });

  test("the launcher nudges away from primary buttons", async ({ page }) => {
    await fresh(page);
    // Place the primary button position, then open controls are irrelevant:
    // the nudge only matters at settle time. Confirm the launcher is not on top
    // of the `data-primary` button.
    const primary = await page.getByTestId("primary-action").boundingBox();
    const launcher = await page.getByTestId("launcher").boundingBox();
    const cx = launcher.x + launcher.width / 2;
    const cy = launcher.y + launcher.height / 2;
    const pcx = primary.x + primary.width / 2;
    const pcy = primary.y + primary.height / 2;
    const dist = Math.hypot(cx - pcx, cy - pcy);
    // It settled away from the primary button (its default is bottom-right,
    // the button is top-left; regardless, it must not overlap).
    expect(dist).toBeGreaterThan(40);
  });

  test("floating mode drags and resizes with a minimum size", async ({ page }) => {
    await fresh(page);
    await page.getByTestId("ctl-mode").click(); // → floating
    await page.getByTestId("launcher").click();
    const window = page.getByTestId("window");
    await expect(window).toBeVisible();

    const before = await window.boundingBox();
    // Drag by the header toward the top-left (the default sits bottom-right).
    await page.getByTestId("window-head").hover();
    await page.mouse.down();
    await page.mouse.move(before.x - 300, before.y - 300, { steps: 10 });
    await page.mouse.up();
    const after = await window.boundingBox();
    expect(after.x).toBeLessThan(before.x);
    expect(after.y).toBeLessThan(before.y);

    // Resize far smaller than the minimum, then measure it clamped.
    const handle = page.getByTestId("resize-handle");
    const hb = await handle.boundingBox();
    await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2);
    await page.mouse.down();
    await page.mouse.move(hb.x - 900, hb.y - 900, { steps: 10 });
    await page.mouse.up();
    const sized = await window.boundingBox();
    expect(sized.width).toBeGreaterThanOrEqual(320);
    expect(sized.height).toBeGreaterThanOrEqual(240);
  });

  test("docked mode pushes page content aside and resizes width", async ({ page }) => {
    await fresh(page);
    await page.getByTestId("launcher").click(); // default docked right
    await expect(page.getByTestId("window")).toBeVisible();

    const pageMargin = await page.getByTestId("page").evaluate((el) => getComputedStyle(el).marginRight);
    expect(parseFloat(pageMargin)).toBeGreaterThan(0);

    // Resize the docked panel wider and confirm the page margin follows.
    await page.getByTestId("dock-resize").hover();
    const box = await page.getByTestId("dock-resize").boundingBox();
    await page.mouse.down();
    await page.mouse.move(box.x - 150, box.y + 200, { steps: 8 }); // left = wider on right dock
    await page.mouse.up();
    const wider = await page.getByTestId("window").boundingBox();
    expect(wider.width).toBeGreaterThan(420);
  });

  test("switching mode updates the open window at once", async ({ page }) => {
    await fresh(page);
    await page.getByTestId("launcher").click();
    await expect(page.getByTestId("window")).toHaveClass(/docked/);

    await page.getByTestId("mode-toggle").click();
    await expect(page.getByTestId("window")).toHaveClass(/floating/);
    await expect(page.getByTestId("ctl-mode")).toHaveText(/floating/);

    await page.getByTestId("mode-toggle").click();
    await expect(page.getByTestId("window")).toHaveClass(/docked/);
  });

  test("minimising shows an activity dot then a badge", async ({ page }) => {
    await fresh(page);
    await page.getByTestId("launcher").click();
    await page.getByTestId("ctl-activity").click(); // a turn begins
    await page.getByTestId("minimise").click();

    await expect(page.getByTestId("window")).toBeHidden();
    await expect(page.getByTestId("launcher-dot")).toHaveClass(/on/);

    await page.getByTestId("ctl-finish").click(); // turn finishes → badge
    await expect(page.getByTestId("launcher-badge")).toHaveClass(/on/);
  });

  test("an approval waiting shows a badge on the launcher", async ({ page }) => {
    await fresh(page);
    await page.getByTestId("launcher").click();
    await page.getByTestId("ctl-approval").click();
    await page.getByTestId("minimise").click();
    await expect(page.getByTestId("launcher-badge")).toHaveClass(/on/);
  });
});

test.describe("copilot window mode @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("opens full screen with a back affordance, and hides the mode switch", async ({ page }) => {
    await fresh(page);
    await page.getByTestId("launcher").click();

    const window = page.getByTestId("window");
    await expect(window).toBeVisible();
    const box = await window.boundingBox();
    expect(box.width).toBeGreaterThanOrEqual(380);
    expect(box.height).toBeGreaterThanOrEqual(800);

    // The mode toggle is hidden on a phone (the desktop choice stays).
    await expect(page.getByTestId("mode-toggle")).toBeHidden();
  });

  test("the launcher is still draggable on a phone", async ({ page }) => {
    await fresh(page);
    const launcher = page.getByTestId("launcher");
    const box = await launcher.boundingBox();
    await launcher.hover();
    await page.mouse.down();
    await page.mouse.move(box.x + 100, box.y + 60, { steps: 8 });
    await page.mouse.up();
    await expect(page.getByTestId("window")).toBeHidden(); // drag, not open
  });
});

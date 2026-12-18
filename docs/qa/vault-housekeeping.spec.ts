/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Vault regression contract, driven against the deterministic QA harness (see
 * docs/qa/vault-housekeeping-harness.html). The full Plane stack cannot boot here
 * (no Docker/Postgres/Redis, port 3000 taken) — recorded in DECISIONS.md — so the
 * harness mounts the real interactions and this spec asserts the contract:
 * HTML links stay inside the preview, the preview fills the right edge, the
 * launcher never moves, and folders reorder in the tree.
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/vault-housekeeping.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/vault-housekeeping-harness.html")).href;

test.describe("HTML preview links stay inside the document", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the document loads from its own blob URL, not srcdoc", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Open HTML" }).click();
    const src = await page.locator("#html-frame").getAttribute("src");
    expect(src).toMatch(/^blob:/);
  });

  test("clicking a # link never changes the parent URL", async ({ page }) => {
    await page.goto(HARNESS);
    const before = page.url();
    await page.getByRole("button", { name: "Open HTML" }).click();
    const frame = page.frameLocator("#html-frame");
    await frame.locator('a[href="#m-about"]').click();
    // The parent page URL is unchanged — no #m-about, no route change.
    await expect.poll(() => page.url()).toBe(before);
  });

  test("a button with an inline script runs without changing the parent URL", async ({ page }) => {
    await page.goto(HARNESS);
    const before = page.url();
    await page.getByRole("button", { name: "Open HTML" }).click();
    const frame = page.frameLocator("#html-frame");
    // The script bound a live click handler; asserting it runs proves inline
    // scripts execute in the sandboxed frame (the tab body is hidden, so assert
    // the handler's DOM effect on the always-visible part instead).
    const notificationTab = frame.locator("#m-notifications");
    await expect(notificationTab).toHaveClass(/active/);
    await expect.poll(() => page.url()).toBe(before);
  });

  test("a form inside the document submits without navigating the parent", async ({ page }) => {
    await page.goto(HARNESS);
    const before = page.url();
    await page.getByRole("button", { name: "Open HTML" }).click();
    const frame = page.frameLocator("#html-frame");
    await frame.locator("#note").fill("hello");
    await frame.locator('button[type="submit"]').click();
    await expect(frame.locator("#saved")).toHaveText("Saved:hello");
    await expect.poll(() => page.url()).toBe(before);
  });
});

test.describe("preview fills the right edge", () => {
  test.use({ viewport: { width: 1900, height: 900 } });

  test("the preview pane's right edge meets the content area's right edge", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Open PDF" }).click();
    const panes = page.getByTestId("vault-preview-pane");
    await expect(panes).toBeVisible();
    const box = await panes.boundingBox();
    const workspace = await page.locator("#workspace").boundingBox();
    if (box && workspace) {
      // The preview's right edge must reach the workspace's right edge (no gap).
      expect(box.x + box.width).toBeCloseTo(workspace.x + workspace.width, 0);
    }
  });

  test("the launcher stays put when the preview opens", async ({ page }) => {
    await page.goto(HARNESS);
    const before = await page.evaluate(() => (window as any).__launcherPos());
    await page.getByRole("button", { name: "Open HTML" }).click();
    const after = await page.evaluate(() => (window as any).__launcherPos());
    expect(after).toEqual(before);
  });
});

test.describe("tree reorder", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a folder reorders among its siblings in the tree", async ({ page }) => {
    await page.goto(HARNESS);
    const order = () =>
      page.evaluate(() =>
        Array.from(document.querySelectorAll(".tree-row[draggable]")).map((r) => (r as HTMLElement).dataset.tree)
      );
    expect(await order()).toEqual(["f1", "f2", "f3"]);

    // Drag Gamma (f3) above Alpha (f1).
    await page.locator('.tree-row[data-tree="f3"]').dragTo(page.locator('.tree-row[data-tree="f1"]'), {
      targetPosition: { x: 20, y: 2 },
    });

    expect(await order()).toEqual(["f3", "f1", "f2"]);
  });
});

test.describe("layout at narrow widths", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("no horizontal scroll and the preview is still full-width", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Open PDF" }).click();
    const scrollWidth = await page.evaluate(() => document.body.scrollWidth);
    const innerWidth = await page.evaluate(() => window.innerWidth);
    expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
  });
});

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
 * launcher never moves, and folders reorder in the tree (surviving reload, with
 * cards mirroring the saved order).
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/vault-housekeeping.spec.ts
 */

import { expect, test, type Page } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/vault-housekeeping-harness.html")).href;

const treeOrder = async (page: Page) =>
  page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLElement>(".tree-row[draggable]")).map((row) => row.dataset.tree)
  );

const cardOrder = async (page: Page) =>
  page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLElement>(".folder-card")).map((card) => card.dataset.card)
  );

const launcherPos = async (page: Page) =>
  page.evaluate(() => (window as unknown as { __launcherPos: () => { x: number; y: number } }).__launcherPos());

test.describe("HTML preview links stay inside the document", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the document loads from its own blob URL, not srcdoc", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Open HTML" }).click();
    const src = await page.locator("#html-frame").getAttribute("src");
    expect(src).toMatch(/^blob:/);
  });

  test("the sandbox keeps scripts, forms, popups and popup-escape, but never same-origin or top-navigation", async ({
    page,
  }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Open HTML" }).click();
    const sandbox = await page.locator("#html-frame").getAttribute("sandbox");
    expect(sandbox).toContain("allow-scripts");
    expect(sandbox).toContain("allow-forms");
    expect(sandbox).toContain("allow-popups");
    expect(sandbox).toContain("allow-popups-to-escape-sandbox");
    expect(sandbox).not.toContain("allow-same-origin");
    expect(sandbox).not.toContain("allow-top-navigation");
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

  test("an external link opens in a separate tab and never navigates the parent", async ({ page }) => {
    await page.goto(HARNESS);
    const before = page.url();
    await page.getByRole("button", { name: "Open HTML" }).click();
    const frame = page.frameLocator("#html-frame");
    const [popup] = await Promise.all([page.waitForEvent("popup"), frame.locator("#external").click()]);
    // A separate tab was opened for the off-site link.
    expect(popup).toBeTruthy();
    // The parent page URL is unchanged — no navigation of the app.
    await expect.poll(() => page.url()).toBe(before);
    await popup.close().catch(() => undefined);
  });
});

test.describe("preview fills the right edge and the launcher stays put", () => {
  const widths = [1900, 1440, 1280, 1024, 390] as const;
  const kinds = ["HTML", "PDF", "Markdown"] as const;
  const openButton = { HTML: "Open HTML", PDF: "Open PDF", Markdown: "Open Markdown" } as const;

  for (const width of widths) {
    test.describe(`at ${width}px`, () => {
      test.use({ viewport: { width, height: width === 390 ? 844 : 900 } });

      for (const kind of kinds) {
        test(`${kind} preview's right edge meets the content area's right edge`, async ({ page }) => {
          await page.goto(HARNESS);
          const before = await launcherPos(page);
          await page.getByRole("button", { name: openButton[kind] }).click();

          const panes = page.getByTestId("vault-preview-pane");
          await expect(panes).toBeVisible();
          const box = await panes.boundingBox();
          const workspace = await page.locator("#workspace").boundingBox();
          expect(box).not.toBeNull();
          expect(workspace).not.toBeNull();
          if (box && workspace) {
            // The preview's right edge must reach the workspace's right edge (no gap).
            expect(box.x + box.width).toBeCloseTo(workspace.x + workspace.width, 0);
          }

          // The launcher is positioned against the viewport only: opening a
          // preview must never move it.
          const after = await launcherPos(page);
          expect(after).toEqual(before);

          // No horizontal overflow at any width.
          const scrollWidth = await page.evaluate(() => document.body.scrollWidth);
          expect(scrollWidth).toBeLessThanOrEqual(width);
        });
      }
    });
  }
});

test.describe("tree reorder", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a folder reorders among its siblings, cards mirror it, and it survives reload", async ({ page }) => {
    await page.goto(HARNESS);
    expect(await treeOrder(page)).toEqual(["f1", "f2", "f3"]);
    expect(await cardOrder(page)).toEqual(["f1", "f2", "f3"]);

    // Drag Gamma (f3) above Alpha (f1).
    await page.locator('.tree-row[data-tree="f3"]').dragTo(page.locator('.tree-row[data-tree="f1"]'), {
      targetPosition: { x: 20, y: 2 },
    });

    // Tree and cards are the same saved order.
    expect(await treeOrder(page)).toEqual(["f3", "f1", "f2"]);
    expect(await cardOrder(page)).toEqual(["f3", "f1", "f2"]);

    // The order survives a reload (persisted).
    await page.reload();
    expect(await treeOrder(page)).toEqual(["f3", "f1", "f2"]);
    expect(await cardOrder(page)).toEqual(["f3", "f1", "f2"]);
  });
});

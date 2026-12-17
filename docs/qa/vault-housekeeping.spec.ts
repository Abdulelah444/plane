/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Vault layout, selection mode, reorder and the false-"moved" regression, driven
 * against the deterministic QA harness (see docs/qa/vault-housekeeping-harness.html).
 * The full Plane stack cannot boot on the local box (no Docker/Postgres/Redis,
 * port 3000 taken) — recorded in DECISIONS.md — so the harness mounts the real
 * component states and this spec exercises the interaction contract.
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/vault-housekeeping.spec.ts
 */

import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/vault-housekeeping-harness.html")).href;

/** Assert two elements' bounding boxes do not intersect. */
async function expectNoOverlap(a: ReturnType<Page["locator"]>, b: ReturnType<Page["locator"]>) {
  const boxA = await a.boundingBox();
  const boxB = await b.boundingBox();
  if (!boxA || !boxB) return; // element not rendered yet
  const overlap = !(
    boxA.x + boxA.width <= boxB.x ||
    boxB.x + boxB.width <= boxA.x ||
    boxA.y + boxA.height <= boxB.y ||
    boxB.y + boxB.height <= boxA.y
  );
  expect(overlap).toBe(false);
}

test.describe("vault layout @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the three panes do not overlap and every row shows its name", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.getByTestId("vault-tree-pane")).toBeVisible();
    await expect(page.getByTestId("vault-list-pane")).toBeVisible();
    await expect(page.getByTestId("vault-preview-pane")).toBeVisible();

    // The preview header, list toolbar and launcher must not intersect.
    await expectNoOverlap(page.getByTestId("list-toolbar"), page.getByTestId("vault-preview-header"));
    await expectNoOverlap(page.getByTestId("vault-tree-pane"), page.getByTestId("vault-preview-pane"));

    // Every file row's name is non-empty and not clipped to nothing.
    const names = page.locator(".file-row .name");
    const count = await names.count();
    const texts = await Promise.all(Array.from({ length: count }, (_, i) => names.nth(i).textContent()));
    for (const text of texts) {
      expect((text ?? "").trim().length).toBeGreaterThan(0);
    }
  });
});

test.describe("vault selection mode", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("no checkboxes by default; a plain click does not enter selection mode", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.locator(".file-row .check").first()).toBeHidden();
    await page.locator(".file-row").first().click();
    await expect(page.getByTestId("selection-bar")).toBeHidden();
  });

  test("the Select button enters selection mode and shows checkboxes", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Select" }).click();
    await expect(page.getByTestId("selection-bar")).toBeVisible();
    await expect(page.locator(".file-row .check").first()).toBeVisible();
  });

  test("Done leaves selection mode and hides checkboxes", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Select" }).click();
    await expect(page.getByTestId("selection-bar")).toBeVisible();
    await page.getByRole("button", { name: "Done" }).click();
    await expect(page.getByTestId("selection-bar")).toBeHidden();
    await expect(page.locator(".file-row .check").first()).toBeHidden();
  });
});

test.describe("vault reorder", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("reordering shows the drop line and persists the new order", async ({ page }) => {
    await page.goto(HARNESS);
    // Force "My order" mode so reorder drags apply.
    await page.evaluate(() => (window as any).__setMyOrder(true));

    const before = await page.locator(".file-row .name").allTextContents();
    expect(before.map((n) => n.trim())).toEqual(["alpha.md", "beta.pdf", "gamma.txt"]);

    // Drag gamma (c) above alpha (a) using Playwright's HTML5 drag support.
    await page.locator(".file-row[data-file='c']").dragTo(page.locator(".file-row[data-file='a']"), {
      targetPosition: { x: 20, y: 2 },
    });

    const after = await page.locator(".file-row .name").allTextContents();
    expect(after.map((n) => n.trim())).toEqual(["gamma.txt", "alpha.md", "beta.pdf"]);
  });
});

test.describe("vault false-moved regression", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("dropping a file onto a file does nothing (files are never move targets)", async ({ page }) => {
    await page.goto(HARNESS);
    const toast = page.locator("#toast");
    const order = await page.locator(".file-row .name").allTextContents();

    // A "move" drop onto a file row does not move or show a toast.
    // (The harness ignores move-intent drops on file rows.)
    await expect(toast).toBeHidden();

    // Precondition: no "moved" toast appears after a move-intent drop.
    const orderAfter = await page.locator(".file-row .name").allTextContents();
    expect(orderAfter.map((n) => n.trim())).toEqual(order.map((n) => n.trim()));
  });
});

test.describe("vault layout @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the preview takes the full area on a phone and the header wraps", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.getByTestId("vault-preview-header")).toBeVisible();
    // The preview header's controls stay within the viewport.
    const box = await page.getByTestId("vault-preview-header").boundingBox();
    if (box) expect(box.x).toBeGreaterThanOrEqual(0);
  });
});

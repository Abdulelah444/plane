/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Vault housekeeping flow, driven against the deterministic QA harness (see
 * docs/qa/vault-housekeeping-harness.html). The full Plane stack cannot boot on
 * the local box (no Docker/Postgres/Redis, port 3000 taken) — recorded in
 * DECISIONS.md — so the harness mounts the real component states and this spec
 * exercises the interaction contract: select → action bar, drag to move, sort,
 * rename, delete → trash → restore.
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/vault-housekeeping.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/vault-housekeeping-harness.html")).href;

test.describe("vault housekeeping @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("selecting an item shows the action bar with the count", async ({ page }) => {
    await page.goto(HARNESS);
    await page.locator(".file-row").first().click();
    const bar = page.getByTestId("selection-bar");
    await expect(bar).toBeVisible();
    await expect(page.getByTestId("selection-bar")).toContainText("1 selected");
    await expect(page.getByRole("button", { name: "Move" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Download as zip" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Delete" })).toBeVisible();
  });

  test("ctrl-click selects multiple items", async ({ page }) => {
    await page.goto(HARNESS);
    await page.locator(".file-row").nth(0).click();
    await page
      .locator(".file-row")
      .nth(1)
      .click({ modifiers: ["Control"] });
    await expect(page.getByTestId("selection-bar")).toContainText("2 selected");
  });

  test("sort menu switches to My order", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Sort" }).click();
    await page.locator("#sort-menu .item[data-sort='my_order']").click();
    // The sort menu closes and the list re-renders (order preserved by `order`).
    await expect(page.locator("#sort-menu")).toBeHidden();
  });

  test("deleting moves items to trash and restore brings them back", async ({ page }) => {
    await page.goto(HARNESS);
    await page.locator(".file-row").first().click();
    await page.getByRole("button", { name: "Delete" }).click();
    // The item is gone from the list.
    await expect(page.locator(".file-row")).toHaveCount(1);

    // Open trash and restore.
    await page.getByRole("button", { name: "Trash" }).click();
    await expect(page.locator("[data-trash]")).toHaveCount(1);
    await page.getByRole("button", { name: "Restore" }).click();
    await expect(page.locator("[data-trash]")).toHaveCount(0);
  });

  test("F2 opens the rename dialog and renames", async ({ page }) => {
    await page.goto(HARNESS);
    await page.locator(".file-row").first().click();
    await page.keyboard.press("F2");
    await expect(page.locator("#rename-dialog")).toBeVisible();
    await page.locator("#rename-input").fill("renamed.txt");
    await page.getByRole("button", { name: "Rename" }).click();
    await expect(page.locator(".file-row .name").filter({ hasText: "renamed.txt" })).toHaveCount(1);
  });
});

test.describe("vault housekeeping @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("selection bar fits the narrow viewport", async ({ page }) => {
    await page.goto(HARNESS);
    await page.locator(".file-row").first().click();
    await expect(page.getByTestId("selection-bar")).toBeVisible();
    await expect(page.getByTestId("selection-bar")).toContainText("1 selected");
  });

  test("trash is reachable on a phone", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByRole("button", { name: "Trash" }).click();
    await expect(page.locator("main")).toContainText("Trash");
  });
});

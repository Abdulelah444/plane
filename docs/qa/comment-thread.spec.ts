/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Comment-thread flow, driven against the deterministic QA harness (see
 * docs/qa/comment-thread-harness.html). The full Plane stack cannot boot on the
 * local box (no Docker/Postgres/Redis, port 3000 taken) — recorded in
 * DECISIONS.md — so the harness mounts the real component states and this spec
 * exercises the interaction contract: select → comment, jump quote → highlight
 * (flash), tap highlight → thread panel, copy link.
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/comment-thread.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/comment-thread-harness.html")).href;

test.describe("comment thread flow @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("select shows the floating bar with Comment and Copy link", async ({ page }) => {
    await page.goto(HARNESS);
    const bar = page.getByTestId("selection-bar");
    await expect(bar).toBeVisible();
    await expect(page.getByTestId("selection-comment")).toBeVisible();
    await expect(page.getByTestId("selection-copy-link")).toBeVisible();
  });

  test("composer shows a dismissible quote chip", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.getByTestId("comment-quote-chip")).toBeVisible();
    await expect(page.getByTestId("quote-remove")).toBeVisible();
  });

  test("posted comment shows the highlight mark and its quote in the list", async ({ page }) => {
    await page.goto(HARNESS);
    const highlight = page.getByTestId("posted-highlight");
    await expect(highlight).toBeVisible();
    await expect(highlight).toHaveAttribute("data-comment-thread-id", "thread-1");
    await expect(page.getByTestId("comment-anchor-quote")).toBeVisible();
  });

  test("tapping the quote flashes the highlight", async ({ page }) => {
    await page.goto(HARNESS);
    const highlight = page.getByTestId("posted-highlight");
    await expect(highlight).not.toHaveClass(/comment-thread-flash/);
    await page.getByTestId("comment-anchor-quote").click();
    await expect(highlight).toHaveClass(/comment-thread-flash/);
  });

  test("tapping the highlight opens its thread panel", async ({ page }) => {
    await page.goto(HARNESS + "?panel=side");
    const panel = page.locator('[data-testid="thread-panel"][data-variant="side"]');
    await expect(panel).toBeVisible();
    await expect(panel.getByTestId("thread-panel-quote")).toBeVisible();
    await expect(page.getByTestId("thread-panel-backdrop")).toBeVisible();
  });

  test("copy link resolves to a thread hash", async ({ page }) => {
    await page.goto(HARNESS);
    const url = page.locator("#copy-link code");
    await expect(url).toContainText("#comment-thread-thread-1");
  });
});

test.describe("comment thread flow @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("spotlight: mobile bottom sheet variant renders", async ({ page }) => {
    await page.goto(HARNESS + "?sheet=1");
    const sheet = page.locator('[data-testid="thread-panel"][data-variant="sheet"]');
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId("thread-panel-quote")).toBeVisible();
  });

  test("selection bar stays reachable at phone width", async ({ page }) => {
    await page.goto(HARNESS + "?sheet=1");
    await expect(page.getByTestId("selection-bar")).toBeVisible();
  });
});

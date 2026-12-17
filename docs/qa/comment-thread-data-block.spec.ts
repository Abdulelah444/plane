/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Anchors on templated data blocks (cards / rows / fields) by stable id, the
 * per-section and per-block open-thread count badge, and the regenerate
 * survival rule — ids kept → anchors kept, ids gone → orphaned.
 *
 * Driven against the deterministic QA harness (docs/qa/comment-thread-harness.html)
 * for the same reason as the earlier specs: the full Plane stack cannot boot on
 * this box (no Docker/Postgres/Redis, port 3000 taken — see DECISIONS.md).
 *
 * The two things only a rendered surface can prove:
 *   - the quote chip shows the id ("R3") next to the quoted text, and
 *   - the two regenerate outcomes are visible at 1440 and 390 (ids kept keeps
 *     the highlight; ids gone drops it and greys the thread).
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/comment-thread-harness.html")).href;

test.describe("data-block anchors @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("quote chip shows the id badge and the section/block carry a count", async ({ page }) => {
    await page.goto(HARNESS);

    // The anchored card's chip shows the stable id next to its text.
    await expect(page.getByTestId("quote-target-id")).toHaveText("R3");
    await expect(page.getByTestId("quote-chip-r3")).toContainText("Open the gate");

    // The count badge appears on the section header and the block header.
    await expect(page.getByTestId("section-thread-count")).toHaveText("1");
    await expect(page.getByTestId("block-thread-count")).toHaveText("1");
  });

  test("regenerate keeping ids keeps the anchor", async ({ page }) => {
    await page.goto(HARNESS);

    await page.getByTestId("regenerate-keep").click();
    await expect(page.locator("#card-regenerate")).toHaveAttribute("data-anchor-state", "kept");
    await expect(page.getByTestId("mark-r3")).toHaveText("Open the gate promptly");
    await expect(page.getByTestId("regenerate-outcome")).toHaveAttribute("data-outcome", "kept");
  });

  test("regenerate dropping ids orphans the anchor", async ({ page }) => {
    await page.goto(HARNESS);

    await page.getByTestId("regenerate-drop").click();
    await expect(page.locator("#card-regenerate")).toHaveAttribute("data-anchor-state", "orphaned");
    await expect(page.getByTestId("mark-r3")).toHaveCount(0);
    await expect(page.getByTestId("thread-orphaned-note")).toHaveText("the text this referred to was changed");
    await expect(page.getByTestId("regenerate-outcome")).toHaveAttribute("data-outcome", "orphaned");
  });
});

test.describe("data-block anchors @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("id badge and count badges are visible at phone width", async ({ page }) => {
    await page.goto(HARNESS);

    await expect(page.getByTestId("quote-target-id")).toBeVisible();
    await expect(page.getByTestId("section-thread-count")).toBeVisible();
    await expect(page.getByTestId("block-thread-count")).toBeVisible();
  });

  test("both regenerate outcomes are reachable without a hover", async ({ page }) => {
    await page.goto(HARNESS);

    await page.getByTestId("regenerate-keep").click();
    await expect(page.getByTestId("mark-r3")).toBeVisible();
    await expect(page.locator("#card-regenerate")).toHaveAttribute("data-anchor-state", "kept");

    await page.getByTestId("regenerate-drop").click();
    await expect(page.locator("#card-regenerate")).toHaveAttribute("data-anchor-state", "orphaned");
    await expect(page.getByTestId("thread-orphaned-note")).toBeVisible();
  });
});
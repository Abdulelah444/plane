/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Anchors on collaborative pages, and on the text of an existing comment.
 *
 * Driven against the deterministic QA harness (docs/qa/comment-thread-harness.html),
 * for the same reason as the earlier specs: the full Plane stack cannot boot on
 * this box (no Docker/Postgres/Redis, port 3000 taken — see DECISIONS.md).
 *
 * The two things this covers that unit tests cannot:
 *   - both anchors are present at once while the body is edited (section 9), and
 *   - a comment's own text carries a mark that opens its thread (section 10),
 * at 1440 and 390.
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/comment-thread-harness.html")).href;

test.describe("page anchors and comments on comments @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("two anchors stay in a page body while it is edited", async ({ page }) => {
    await page.goto(HARNESS);

    const markA = page.getByTestId("page-mark-a");
    const markB = page.getByTestId("page-mark-b");
    await expect(markA).toHaveAttribute("data-comment-thread-id", "page-thread-a");
    await expect(markB).toHaveAttribute("data-comment-thread-id", "page-thread-b");
    await expect(markA).toHaveText("Friday at noon");
    await expect(markB).toHaveText("add a note");

    await page.getByTestId("page-concurrent-edit").click();

    const body = page.locator("#page-body");
    await expect(body).toHaveAttribute("data-marks", "2");
    await expect(body).toContainText("Heads up:");
    await expect(markA).toHaveText("Friday at noon");
    await expect(markB).toHaveText("add a note");
  });

  test("a comment's text can be anchored and opens its thread", async ({ page }) => {
    await page.goto(HARNESS);

    const inner = page.getByTestId("comment-inner-mark");
    await expect(inner).toHaveAttribute("data-comment-thread-id", "inner-thread");
    await expect(page.getByTestId("comment-inner-quote")).toBeVisible();

    await inner.click();
    await expect(inner).toHaveAttribute("data-opened", "true");
  });
});

test.describe("page anchors and comments on comments @390", () => {
  // A phone has touch, not hover: that is what makes the tap check meaningful.
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("both page anchors are visible and survive an edit at phone width", async ({ page }) => {
    await page.goto(HARNESS);

    const markA = page.getByTestId("page-mark-a");
    const markB = page.getByTestId("page-mark-b");
    await expect(markA).toBeVisible();
    await expect(markB).toBeVisible();

    await page.getByTestId("page-concurrent-edit").click();

    await expect(page.locator("#page-body")).toHaveAttribute("data-marks", "2");
    await expect(markA).toBeVisible();
    await expect(markB).toBeVisible();
  });

  test("the anchored comment text is reachable without hovering", async ({ page }) => {
    await page.goto(HARNESS);

    // On a phone there is no hover: the mark must be visible and tappable.
    const inner = page.getByTestId("comment-inner-mark");
    await expect(inner).toBeVisible();
    await inner.tap();
    await expect(inner).toHaveAttribute("data-opened", "true");
  });
});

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
 *   - both anchors are present at once while the body is edited (section 9),
 *   - a comment's own text carries a mark that opens its thread (section 10), and
 *   - the Word-style margin gutter (bubbles + spot glyph) and docked
 *     complementary comment pane sync hover/focus and open from bubble/spot
 *     (sections 13-14), at 1440 and 390.
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/comment-thread-harness.html")).href;

test.describe("page anchors and comments on comments @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });
  test.beforeEach(async ({ page }) => {
    // The older fixed thread side panel covers the page content at these
    // viewports; this spec drives the new docked pane instead.
    await page.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        document.querySelectorAll('[data-testid="thread-panel"]').forEach((el) => {
          (el as HTMLElement).style.display = "none";
        });
      });
    });
  });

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

  test("gutter bubbles are labelled buttons that sync hover with their range", async ({ page }) => {
    await page.goto(HARNESS);

    const bubbles = page.getByTestId("comment-gutter-bubble");
    await expect(bubbles).toHaveCount(2);
    await expect(bubbles.first()).toHaveAttribute("aria-label", "Comment by Ada");
    await expect(page.getByTestId("gutter-spot")).toHaveAttribute("aria-label", "Comment by Grace");
    await expect(page.getByTestId("gutter-spot")).toHaveAttribute("role", "button");

    await bubbles.first().hover();
    await expect(page.getByTestId("gutter-mark-range")).toHaveClass(/comment-thread-active/);
    await expect(bubbles.first()).toHaveClass(/comment-thread-active/);

    // Hovering the text highlights its bubble in the other direction.
    await page.getByTestId("gutter-mark-range").hover();
    await expect(bubbles.first()).toHaveClass(/comment-thread-active/);
  });

  test("clicking a bubble or spot opens the docked complementary pane and Escape closes it", async ({ page }) => {
    await page.goto(HARNESS);

    const pane = page.locator('[data-testid="page-thread-panel"][data-variant="docked"]');
    await expect(pane).toHaveAttribute("role", "complementary");
    await expect(pane).not.toHaveAttribute("aria-modal", "true");

    await page.getByTestId("gutter-spot").click();
    await expect(page.locator("#gutter-bubbles")).toHaveAttribute("data-opened-thread", "g-spot-1");
    await expect(pane).toHaveAttribute("data-open-thread", "g-spot-1");

    const spotBubble = page.locator('[data-testid="comment-gutter-bubble"][data-thread-id="g-spot-1"]');
    await expect(spotBubble).toHaveAttribute("aria-current", "true");

    await page.keyboard.press("Escape");
    await expect(pane).toHaveAttribute("data-escape", "true");
  });
});

test.describe("page anchors and comments on comments @390", () => {
  // A phone has touch, not hover: that is what makes the tap check meaningful.
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        document.querySelectorAll('[data-testid="thread-panel"]').forEach((el) => {
          (el as HTMLElement).style.display = "none";
        });
      });
    });
  });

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

  test("the gutter bubble and spot glyph are tappable at phone width", async ({ page }) => {
    await page.goto(HARNESS);

    const bubbles = page.getByTestId("comment-gutter-bubble");
    await expect(bubbles).toHaveCount(2);
    const spot = page.getByTestId("gutter-spot");
    await expect(spot).toBeVisible();
    await spot.tap();
    await expect(page.locator("#gutter-bubbles")).toHaveAttribute("data-opened-thread", "g-spot-1");
    const pane = page.locator('[data-testid="page-thread-panel"][data-variant="docked"]');
    await expect(pane).toHaveAttribute("role", "complementary");

    // Close the docked pane before tapping the next bubble: on a phone it is
    // shown as a bottom sheet in the real app, and the harness pane sits at the
    // edge of the 390 viewport.
    await page.keyboard.press("Escape");
    await bubbles.first().tap();
    await expect(page.locator("#gutter-bubbles")).toHaveAttribute("data-opened-thread", "g-range-1");
  });
});

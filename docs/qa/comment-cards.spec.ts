/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Word-style comment CARDS in the page margin, proven against the real app at
 * 1440 (cards, three threads with two on adjacent lines, then the docked
 * comment pane open) and 390 (marker fallback, sheet).
 *
 * Env:
 *   PLAPP_WEB_URL        web app origin (default http://localhost:3001)
 *   PLAPP_SESSION_COOKIE session-id cookie value for a signed-in user
 *   PLAPP_PAGE_URL       full path to a page that has three open threads
 *                        (two anchored on adjacent lines) — e.g.
 *                        /qa-workspace/projects/<pid>/pages/<pageId>
 */

import { expect, test } from "@playwright/test";

const WEB_URL = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const SESSION = process.env.PLAPP_SESSION_COOKIE ?? "";
const PAGE_PATH = process.env.PLAPP_PAGE_URL ?? "";

const signIn = async (context: import("@playwright/test").BrowserContext) => {
  if (!SESSION) return;
  const url = new URL(WEB_URL);
  await context.addCookies([{ name: "session-id", value: SESSION, domain: url.hostname, path: "/" }]);
};

const dumpCards = async (page: import("@playwright/test").Page) =>
  page.evaluate(() =>
    Array.from(document.querySelectorAll('[data-testid="comment-gutter-bubble"]')).map((element) => {
      const rect = (element as HTMLElement).getBoundingClientRect();
      return {
        id: element.getAttribute("data-thread-id"),
        layout: element.getAttribute("data-layout"),
        top: parseFloat((element as HTMLElement).style.top),
        left: parseFloat((element as HTMLElement).style.left),
        // Viewport position and box width: the style.left is relative to the gutter.
        viewportLeft: rect.left,
        width: parseFloat((element as HTMLElement).style.width),
        active: element.classList.contains("comment-thread-active"),
        expanded: element.getAttribute("data-expanded"),
      };
    })
  );

test.describe("comment cards @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("three open threads render as cards, never overlapping; the pane hides them and lists them", async ({
    page,
    context,
  }) => {
    test.skip(!SESSION || !PAGE_PATH, "PLAPP_SESSION_COOKIE and PLAPP_PAGE_URL are required");
    await signIn(context);
    await page.goto(`${WEB_URL}${PAGE_PATH}`, { waitUntil: "domcontentloaded" });
    await expect(page.locator(".ProseMirror").first()).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(2500);

    const closed = await dumpCards(page);
    expect(closed.length).toBeGreaterThanOrEqual(3);
    expect(closed.every((card) => card.layout === "card")).toBe(true);
    // A collapsed card is about 240px wide (never the old 300), never a past-the-edge fixed size.
    for (const card of closed) {
      expect(card.width).toBeLessThanOrEqual(240);
      expect(card.width).toBeGreaterThanOrEqual(150);
    }
    // Two threads on adjacent lines: no two cards overlap.
    const sorted = closed.toSorted((a, b) => a.top - b.top);
    for (let index = 1; index < sorted.length; index += 1) {
      expect(sorted[index].top).toBeGreaterThan(sorted[index - 1].top + 20);
    }

    // The comment pane docks beside the document: the margin cards hide so no
    // thread shows twice, the highlights in the body stay, and the pane lists
    // every open thread (one row each, none titled just "Comment").
    await page.getByTestId("page-comments-toggle").first().click();
    await expect(page.locator('[data-testid="page-thread-panel"][data-variant="docked"]')).toBeVisible();
    await page.waitForTimeout(1200);
    await expect(page.getByTestId("comment-gutter")).toHaveCount(0);
    await expect(page.locator(".ProseMirror [data-comment-thread-id]").first()).toBeAttached();
    const rows = page.locator('[data-testid="page-thread-list-item"]');
    expect(await rows.count()).toBeGreaterThanOrEqual(3);
    expect((await rows.first().textContent())?.trim()).not.toBe("Comment");

    // Clicking a row scrolls to its anchor, activates it and opens the thread.
    const firstClosed = closed[0];
    await rows.first().click();
    await page.waitForTimeout(900);
    await expect(
      page.locator(`.ProseMirror [data-comment-thread-id="${firstClosed.id}"].comment-thread-active`).first()
    ).toBeAttached();

    // Closing the pane restores the cards in the margin; the highlights stay.
    await page.getByTestId("page-thread-panel-close").click();
    await page.waitForTimeout(900);
    const restored = await dumpCards(page);
    expect(restored.map((card) => card.id)).toEqual(closed.map((card) => card.id));
    await expect(page.locator(".ProseMirror [data-comment-thread-id]").first()).toBeAttached();

    // One switch hides the gutter; the highlights stay.
    await page.getByTestId("page-comments-gutter-toggle").click();
    await page.waitForTimeout(400);
    await expect(page.getByTestId("comment-gutter")).toHaveCount(0);
    await expect(page.locator(".ProseMirror [data-comment-thread-id]").first()).toBeAttached();
  });
});

test.describe("comment markers @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("a narrow window falls back to a marker with a count that opens the thread sheet", async ({ page, context }) => {
    test.skip(!SESSION || !PAGE_PATH, "PLAPP_SESSION_COOKIE and PLAPP_PAGE_URL are required");
    await signIn(context);
    await page.goto(`${WEB_URL}${PAGE_PATH}`, { waitUntil: "domcontentloaded" });
    await expect(page.locator(".ProseMirror").first()).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(2500);

    const markers = await dumpCards(page);
    expect(markers.length).toBeGreaterThan(0);
    expect(markers.every((marker) => marker.layout === "marker")).toBe(true);
    // The marker sits in the right margin beside its line, never the left edge.
    // Threshold above the old left-fallback measurement (259 at 390) and below
    // the fixed right-margin position (359), per the measured before/after.
    for (const marker of markers) {
      expect(marker.viewportLeft).toBeGreaterThanOrEqual(300);
    }

    const first = markers[0];
    const marker = page.locator(`[data-testid="comment-gutter-bubble"][data-thread-id="${first.id}"]`).first();
    await marker.tap();
    await expect(page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]')).toBeVisible({
      timeout: 8_000,
    });
  });
});

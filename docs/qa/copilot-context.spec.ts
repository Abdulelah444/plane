/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Copilot screen-context, driven against the deterministic QA harness
 * (docs/qa/copilot-context-harness.html). The full Plane stack cannot boot on
 * the local box (no Docker/Postgres/Redis), so the harness mounts the panel's
 * chip row, debug view and "Now on" divider and this spec exercises the
 * interaction contract:
 *
 *  - the open work item is in context, most specific first
 *  - peek over a module keeps both layers, work item first
 *  - selected rows and selected text become context layers
 *  - navigating to another item shows "Now on" and carries the new item
 *  - removing a chip excludes it from the next message only
 *  - pinning keeps an item attached across navigation
 *  - the admin debug view lists the exact payload
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/copilot-context.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/copilot-context-harness.html")).href;

async function sentPayload(page) {
  const raw = await page.getByTestId("debug-payload").textContent();
  return JSON.parse(raw ?? "{}");
}

test.describe("copilot screen context @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("an open work item is in context, most specific first", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.getByTestId("chips").locator(".chip")).toHaveCount(2);
    const chips = page.getByTestId("chips").locator(".chip .title");
    await expect(chips.nth(0)).toHaveText("Fix login");
    await expect(chips.nth(1)).toHaveText("Ownit");

    const payload = await sentPayload(page);
    expect(payload.screen.map((i) => i.type)).toEqual(["work_item", "project"]);
    expect(payload.screen[0].summary.identifier).toBe("OWNIT-12");
  });

  test("a peek over a module keeps both layers, the work item first", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-peek").click();

    const payload = await sentPayload(page);
    expect(payload.screen.map((i) => i.type)).toEqual(["work_item", "module", "project"]);
    expect(payload.screen[0].title).toBe("Fix login");
    expect(payload.screen[1].title).toBe("API");
  });

  test("three selected rows become one context layer with those items", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-rows").click();

    const payload = await sentPayload(page);
    expect(payload.screen[0].type).toBe("selected_rows");
    expect(payload.screen[0].summary.identifiers).toEqual(["OWNIT-4", "OWNIT-5", "OWNIT-6"]);
  });

  test("a selected paragraph becomes the selected-text layer", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-selection").click();

    const payload = await sentPayload(page);
    expect(payload.screen[0].type).toBe("text_selection");
    expect(payload.screen[0].summary.text).toContain("checkout flow");
  });

  test("navigating to another item shows Now on and carries the new item", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("input").fill("summarise this");
    await page.getByTestId("send").click();
    await page.getByTestId("set-other-item").click();
    await page.getByTestId("input").fill("and this one?");
    await page.getByTestId("send").click();

    const dividers = page.getByTestId("now-on");
    await expect(dividers).toHaveCount(2);
    await expect(dividers.nth(0)).toContainText("OWNIT-12");
    await expect(dividers.nth(1)).toContainText("OWNIT-18");

    const payload = await sentPayload(page);
    expect(payload.screen[0].title).toBe("Add SSO");
  });

  test("removing a chip excludes that item from the next message only", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("chips").locator(".chip").first().locator('[data-testid="remove"]').click();

    const without = await sentPayload(page);
    expect(without.screen.map((i) => i.type)).toEqual(["project"]);

    // After a send the one-shot removal clears; the still-open screen re-registers it.
    await page.getByTestId("send").click();
    const after = await sentPayload(page);
    expect(after.screen.map((i) => i.type)).toEqual(["work_item", "project"]);
  });

  test("pinning keeps an item attached across navigation", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("chips").locator(".chip").first().locator('[data-testid="pin"]').click();

    // Navigate away: the pinned work item stays, the project drops.
    await page.getByTestId("set-other-item").click();
    const payload = await sentPayload(page);
    expect(payload.screen.map((i) => i.type)).toContain("work_item");
    expect(payload.screen.some((i) => i.id === "wi-1")).toBe(true);
  });

  test("the admin debug view lists the exact payload", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.getByTestId("debug")).toBeVisible();
    await expect(page.getByTestId("debug-payload")).toContainText('"type"');
    await expect(page.getByTestId("debug-payload")).toContainText("OWNIT-12");
  });
});

test.describe("copilot screen context @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("chips, payload and the Now on divider hold on a narrow viewport", async ({ page }) => {
    await page.goto(HARNESS);
    await expect(page.getByTestId("chips").locator(".chip")).toHaveCount(2);
    await page.getByTestId("input").fill("summarise this");
    await page.getByTestId("send").click();
    await expect(page.getByTestId("now-on")).toHaveCount(1);

    const payload = await sentPayload(page);
    expect(payload.screen[0].type).toBe("work_item");
  });
});

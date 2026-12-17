/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * The richer "list" screen-context layer, driven against the deterministic QA
 * harness (docs/qa/copilot-context-harness.html). The full Plane stack cannot
 * boot on the local box, so the harness mounts the panel's chip row and debug
 * view and this spec exercises the new layer:
 *
 *  - a board registers a "list" layer carrying per-group counts, active
 *    filters and the first rows (so "how many are in backlog?" answers with no
 *    tool call and "list all of them" can re-run the same query)
 *  - a module registers its progress (done %, items per state group) and its
 *    own item list, both more specific than the project
 *  - the admin debug view lists the list layer's exact payload
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/copilot-list-context.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/copilot-context-harness.html")).href;

async function sentPayload(page) {
  const raw = await page.getByTestId("debug-payload").textContent();
  return JSON.parse(raw ?? "{}");
}

test.describe("copilot list screen context @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a board registers a list layer with counts, filters and rows", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-board").click();

    const payload = await sentPayload(page);
    expect(payload.screen[0].type).toBe("list");
    expect(payload.screen[1].type).toBe("project");

    const summary = payload.screen[0].summary;
    expect(summary.counts).toEqual({ Backlog: 25, Todo: 2 });
    expect(summary.shown).toBe(2);
    expect(summary.count).toBe(27);
    expect(summary.filters.state_group).toEqual(["backlog"]);
    expect(summary.items.map((i) => i.identifier)).toEqual(["OWNIT-1", "OWNIT-2"]);
  });

  test("a module carries its progress and its items, more specific than the project", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-module").click();

    const payload = await sentPayload(page);
    expect(payload.screen.map((i) => i.type)).toEqual(["module", "list", "project"]);
    expect(payload.screen[0].summary.progress.done_percent).toBe(50);
    expect(payload.screen[1].summary.kind).toBe("module_items");
    expect(payload.screen[1].summary.counts).toEqual({ Backlog: 2, "In Progress": 1, Done: 3 });
  });

  test("the admin debug view lists the list layer payload", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-board").click();
    await expect(page.getByTestId("debug-payload")).toContainText('"counts"');
    await expect(page.getByTestId("debug-payload")).toContainText("Backlog");
  });

  test("captures the board list context", async ({ page }) => {
    await page.goto(`${HARNESS}?screen=board&prefill=1`);
    await expect(page.getByTestId("chips").locator(".chip")).toHaveCount(2);
    await expect(page.getByTestId("now-on")).toHaveCount(1);
    await page.screenshot({ path: "docs/qa/copilot-list-context-1440.png" });
  });
});

test.describe("copilot list screen context @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the list layer holds on a narrow viewport", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("set-board").click();

    await expect(page.getByTestId("chips").locator(".chip")).toHaveCount(2);
    const payload = await sentPayload(page);
    expect(payload.screen[0].type).toBe("list");
    expect(payload.screen[0].summary.counts.Backlog).toBe(25);
  });

  test("captures the board list context on a phone", async ({ page }) => {
    await page.goto(`${HARNESS}?screen=board&prefill=1`);
    await expect(page.getByTestId("chips").locator(".chip")).toHaveCount(2);
    await page.screenshot({ path: "docs/qa/copilot-list-context-390.png" });
  });
});

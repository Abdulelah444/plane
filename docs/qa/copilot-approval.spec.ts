/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Copilot approval → resume flow, driven against the deterministic QA harness
 * (docs/qa/copilot-approval-harness.html). The full Plane stack cannot boot on
 * the local box (no Docker/Postgres/Redis), so the harness mounts the copilot
 * panel states and this spec exercises the interaction contract:
 *
 *  - approve → results reach the model, a final message with links appears
 *  - reject with a note → one reply, no retry
 *  - one of three actions fails → the final message names it
 *  - an unanswered card stays Waiting and says so
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/copilot-approval.spec.ts
 * (on this box @playwright/test is not installed in the workspace, so the same
 * throwaway-copy approach the other QA specs use applies).
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/copilot-approval-harness.html")).href;

test.describe("copilot approval flow @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("approve applies the card and streams a final message with links", async ({ page }) => {
    await page.goto(HARNESS);
    const turn = page.getByTestId("scenario-1-turn");

    const card = turn.locator('[data-testid="card"]').first();
    await expect(card.locator(".badge")).toHaveText("Waiting");

    await turn.getByTestId("approve").click();

    // Card resolves to Approved and applied.
    await expect(card.locator(".badge")).toHaveText("Approved");
    await expect(card).toContainText("Approved and applied.");

    // The final message streams in with links to every item.
    await expect(page.getByText(/Created module/)).toBeVisible();
    const links = page.locator('a[href="#OWNIT-17"], a[href="#OWNIT-18"], a[href="#OWNIT-19"], a[href="#OWNIT-20"]');
    await expect(links).toHaveCount(4);
  });

  test("reject replies once and never retries", async ({ page }) => {
    await page.goto(HARNESS);
    const turn = page.getByTestId("scenario-2-turn");

    const card = turn.locator('[data-testid="card"]').first();
    await turn.getByTestId("reject").click();

    await expect(card.locator(".badge")).toHaveText("Rejected");
    await expect(page.getByText(/won't archive the API module/)).toBeVisible();

    // One reply, no new card left waiting afterwards.
    await expect(turn.locator(".badge.waiting")).toHaveCount(0);
  });

  test("a partial failure is named in the final message", async ({ page }) => {
    await page.goto(HARNESS);
    const turn = page.getByTestId("scenario-3-turn");

    await expect(turn.locator(".badge.failed")).toHaveCount(1);
    await expect(page.getByText(/state it referenced no longer exists/)).toBeVisible();
    await expect(page.locator('a[href="#OWNIT-22"]')).toHaveCount(1);
  });

  test("an unanswered card stays Waiting and says so", async ({ page }) => {
    await page.goto(HARNESS);
    const turn = page.getByTestId("scenario-4-turn");

    await expect(turn.locator(".badge.waiting")).toHaveText("Waiting");
    await expect(turn.getByText("Waiting for your approval.")).toBeVisible();
  });
});

test.describe("copilot approval flow @390", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("approve and final links hold on a narrow viewport", async ({ page }) => {
    await page.goto(HARNESS);
    const turn = page.getByTestId("scenario-1-turn");
    const card = turn.locator('[data-testid="card"]').first();

    await turn.getByTestId("approve").click();
    await expect(card.locator(".badge")).toHaveText("Approved");
    await expect(page.getByText(/Created module/)).toBeVisible();
    await expect(page.locator('a[href^="#OWNIT-"]').first()).toBeVisible();
  });
});

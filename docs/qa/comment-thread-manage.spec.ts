/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Comment-thread management flow (reply / resolve / reopen / orphan), driven
 * against the deterministic QA harness (docs/qa/comment-thread-harness.html).
 * Same constraints as comment-thread.spec.ts: the harness mounts the real
 * component states and this spec exercises the interaction contract.
 *
 * Run with: npx --yes playwright@1.49.1 test docs/qa/comment-thread-manage.spec.ts
 */

import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";
import path from "node:path";

const HARNESS = pathToFileURL(path.resolve(process.cwd(), "docs/qa/comment-thread-harness.html")).href;

test.describe("comment thread management @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a thread holds its root comment and replies", async ({ page }) => {
    await page.goto(HARNESS);
    const detail = page.getByTestId("reply-detail");
    await expect(detail.getByTestId("thread-comment")).toHaveCount(2);
    await expect(detail.getByTestId("thread-panel-composer")).toBeVisible();
  });

  test("resolve drops the highlight and surfaces reopen", async ({ page }) => {
    await page.goto(HARNESS);
    const mark = page.locator("#resolve-mark");
    await expect(mark).not.toHaveClass(/comment-thread-resolved/);

    await page.getByTestId("thread-resolve").click();
    await expect(mark).toHaveClass(/comment-thread-resolved/);
    await expect(page.getByTestId("thread-reopen")).toBeVisible();
    await expect(page.getByTestId("thread-resolve")).toBeHidden();
  });

  test("reopen restores the highlight", async ({ page }) => {
    await page.goto(HARNESS);
    await page.getByTestId("thread-resolve").click();
    const mark = page.locator("#resolve-mark");
    await expect(mark).toHaveClass(/comment-thread-resolved/);

    await page.getByTestId("thread-reopen").click();
    await expect(mark).not.toHaveClass(/comment-thread-resolved/);
    await expect(page.getByTestId("thread-resolve")).toBeVisible();
  });

  test("the Resolved filter keeps resolved threads, all shows everything", async ({ page }) => {
    await page.goto(HARNESS);
    const open = page.locator('[data-testid="thread-list-item"][data-thread-id="thread-open"]');
    const done = page.locator('[data-testid="thread-list-item"][data-thread-id="thread-done"]');

    await page.getByTestId("thread-filter-resolved").click();
    await expect(done).toBeVisible();
    await expect(open).toBeHidden();

    await page.getByTestId("thread-filter-all").click();
    await expect(done).toBeVisible();
    await expect(open).toBeVisible();
  });

  test("deleting the quoted text orphans the thread without losing it", async ({ page }) => {
    await page.goto(HARNESS);
    const row = page.locator('[data-testid="thread-list-item"][data-thread-id="thread-orphan"]');
    await expect(page.getByTestId("thread-orphaned")).toBeHidden();

    await page.getByTestId("delete-quoted-text").click();

    // Still present under the list, now greyed with the orphan note.
    await expect(row).toBeVisible();
    await expect(row).toHaveAttribute("data-orphaned", "true");
    await expect(row.getByTestId("thread-list-orphaned-note")).toHaveText("the text this referred to was changed");
    await expect(page.getByTestId("thread-orphaned")).toBeVisible();
  });
});

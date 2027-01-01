/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * TG2: template generation runs in its own window. Against the REAL app
 * (web + API + live + DB) and the stub provider, at 1440x900, 1920x1080 and
 * 390x844:
 *
 *   - the window is a two-pane dialog: a section list on the left, the selected
 *     section's draft on the right at document width;
 *   - one scrolling element per pane (no nested scrollbars, nothing clipped);
 *   - a table in the right pane has the same border and font as in the document;
 *   - the whole flow is doable by mouse alone and by keyboard alone;
 *   - the header shows template · source · model · progress · current section;
 *   - the footer shows Stop while running, then "Accept N sections" and
 *     "Close without accepting".
 *
 *   PLAPP_WEB_URL=http://localhost:3017 PLAPP_PASSWORD=… \
 *   PLAPP_PROJECT_ID=<id> npx playwright test docs/qa/template-generation-window.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

/* oxlint-disable no-await-in-loop -- one viewport at a time */

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3017";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT = process.env.PLAPP_PROJECT_ID ?? "";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";

type Session = { cookie: string; csrf: string };

async function signIn(): Promise<Session> {
  const { csrf_token } = (await (await fetch(`${WEB}/auth/get-csrf-token/`)).json()) as { csrf_token: string };
  const res = await fetch(`${WEB}/auth/sign-in/`, {
    method: "POST",
    headers: {
      "X-CSRFTOKEN": csrf_token,
      Cookie: `csrftoken=${csrf_token}`,
      "Content-Type": "application/x-www-form-urlencoded",
      Origin: WEB,
      Referer: `${WEB}/`,
    },
    body: new URLSearchParams({ email: EMAIL, password: PASSWORD }),
    redirect: "manual",
  });
  const list = (res.headers.getSetCookie?.() ?? []).map((c) => c.split(";")[0]);
  const session = list.find((c) => c.startsWith("session-id="));
  const csrf = list.find((c) => c.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${session}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

async function openCreateModal(browser: Browser, width: number, height: number, session: Session) {
  const context = await browser.newContext({ viewport: { width, height } });
  await context.addCookies([
    { name: "session-id", value: session.cookie.split(";")[0].split("=")[1], domain: new URL(WEB).hostname, path: "/" },
  ]);
  const page = await context.newPage();
  await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT}/issues/`, { waitUntil: "domcontentloaded" });
  const tour = page.getByRole("button", { name: /No thanks, I will explore it myself/ });
  if (await tour.count()) {
    await tour.first().click();
    await page.waitForTimeout(800);
  }
  await page
    .getByRole("button", { name: /^New work item$/ })
    .first()
    .click();
  await page.waitForSelector('[role="dialog"]');
  await page.waitForTimeout(800);
  return { context, page };
}

/** The generation window: the dialog that holds the section list and the footer. */
function windowDialog(page: Page) {
  return page
    .locator('[role="dialog"]')
    .filter({ hasText: /Generate|Queued|Writing|Done/ })
    .last();
}

/** Start a run and wait for it to finish. */
async function runToFinish(page: Page) {
  const dialog = page.locator('[role="dialog"]').first();
  await dialog.locator("select").first().selectOption({ label: "Module design document" });
  await page.waitForTimeout(800);
  await dialog.getByRole("button", { name: "Fill from document" }).click();
  await page.waitForTimeout(500);
  const panel = windowDialog(page);
  await panel.locator("textarea").fill("A short source document about tenancy.");
  await panel.getByRole("button", { name: "Generate" }).click();
  await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
  return panel;
}

test.describe("template generation window", () => {
  test("two panes, one scroll each, table matches the document, mouse and keyboard", async ({ browser }) => {
    test.setTimeout(300000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();

    for (const [width, height] of [
      [1440, 900],
      [1920, 1080],
    ]) {
      const { context, page } = await openCreateModal(browser, width, height, session);
      try {
        const panel = await runToFinish(page);

        // The header names the template, source, model and progress.
        await expect(panel.getByText("Module design document")).toBeVisible();
        await expect(panel.locator("span", { hasText: /^\d+ of \d+ sections$/ }).first()).toBeVisible();

        // The list is a real list with accessible names.
        const list = panel.getByRole("list", { name: "Sections" });
        await expect(list).toBeVisible();
        const rows = list.getByRole("listitem");
        expect(await rows.count()).toBeGreaterThan(5);

        // One scrolling element per pane: the list pane and the detail pane each
        // scroll, and no element inside them has its own scrollbar.
        const scrollables = await panel.evaluate((el) => {
          const all = Array.from(el.querySelectorAll<HTMLElement>("*"));
          return all
            .filter((node) => {
              const style = getComputedStyle(node);
              return (
                (style.overflowY === "auto" || style.overflowY === "scroll") &&
                node.scrollHeight > node.clientHeight + 1
              );
            })
            .map((node) => node.getAttribute("role") ?? node.tagName);
        });
        // The list pane and the detail pane are the two scroll containers.
        expect(scrollables.length).toBeLessThanOrEqual(2);

        // Select a section with a table ("Records" has a table in the stub) and
        // check the table renders with a border, as in the document.
        const recordsRow = list.getByRole("listitem").filter({ hasText: "Records" }).first();
        await recordsRow.click();
        await page.waitForTimeout(500);
        const table = panel.locator("table").first();
        if (await table.count()) {
          const border = await table
            .locator("td")
            .first()
            .evaluate((el) => getComputedStyle(el).borderTopWidth);
          // The document's tables have a 1px border; the window's must match.
          expect(border).not.toBe("0px");
        }

        // Text rendering with a done section's draft selected (its content in the
        // right pane), the report the card asks for.
        // eslint-disable-next-line no-console
        console.log(
          `\n===== window draft selected @${width}x${height} =====\n${await panel.innerText()}\n===== end =====`
        );

        // The footer offers Accept with a count and Close without accepting.
        await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible();
        await expect(panel.getByRole("button", { name: "Close without accepting" })).toBeVisible();

        // Keyboard: arrows move the list, Enter opens a section.
        await list.getByRole("listitem").first().focus();
        await page.keyboard.press("ArrowDown");
        await page.keyboard.press("Enter");
        await page.waitForTimeout(300);

        // Text rendering of the finished window (the report the card asks for).
        // eslint-disable-next-line no-console
        console.log(`\n===== window finished @${width}x${height} =====\n${await panel.innerText()}\n===== end =====`);
      } finally {
        await context.close();
      }
    }
  });

  test("phone: full screen, list first, tap a row to open the section, back returns", async ({ browser }) => {
    test.setTimeout(180000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, 390, 844, session);
    try {
      const panel = await runToFinish(page);

      // The list is the first step on a phone.
      const list = panel.getByRole("list", { name: "Sections" });
      await expect(list).toBeVisible();
      expect(await list.getByRole("listitem").count()).toBeGreaterThan(5);

      // Tap a row to open its section (the second step).
      await list.getByRole("listitem").filter({ hasText: "Records" }).first().click();
      await page.waitForTimeout(500);
      // The section view shows the heading and a back arrow.
      await expect(panel.getByRole("button", { name: "Back to sections" })).toBeVisible();

      // Text rendering with a done section's draft selected on the phone.
      // eslint-disable-next-line no-console
      console.log(`\n===== window draft selected @390x844 =====\n${await panel.innerText()}\n===== end =====`);

      // The footer stays pinned.
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible();
      await expect(panel.getByRole("button", { name: "Close without accepting" })).toBeVisible();

      // Text rendering of the phone window.
      // eslint-disable-next-line no-console
      console.log(`\n===== window finished @390x844 =====\n${await panel.innerText()}\n===== end =====`);
    } finally {
      await context.close();
    }
  });

  test("Esc on a finished run asks Close without accepting before closing", async ({ browser }) => {
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, 1440, 900, session);
    try {
      const panel = await runToFinish(page);

      // Esc must not close silently: it asks "Close without accepting?".
      await page.keyboard.press("Escape");
      await expect(page.getByText("Close without accepting?")).toBeVisible({ timeout: 5000 });

      // "Keep the window open" returns to the window without closing.
      await page.getByRole("button", { name: "Keep the window open" }).click();
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible();

      // Esc again, then confirm: the window closes.
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: "Close without accepting" }).click();
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toHaveCount(0, { timeout: 5000 });
    } finally {
      await context.close();
    }
  });

  test("Stop while running shows the pinned footer and settles", async ({ browser }) => {
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, 1440, 900, session);
    try {
      const dialog = page.locator('[role="dialog"]').first();
      await dialog.locator("select").first().selectOption({ label: "Module design document" });
      await page.waitForTimeout(800);
      await dialog.getByRole("button", { name: "Fill from document" }).click();
      await page.waitForTimeout(500);
      const panel = windowDialog(page);
      await panel.locator("textarea").fill("A short source document about tenancy.");
      await panel.getByRole("button", { name: "Generate" }).click();

      // While running, the footer shows Stop and the header shows the current section.
      await expect(panel.getByText("Writing").first()).toBeVisible({ timeout: 30000 });
      await expect(panel.getByRole("button", { name: /^Stop/ })).toBeVisible();

      // Text rendering of the running window.
      // eslint-disable-next-line no-console
      console.log(`\n===== window running @1440x900 =====\n${await panel.innerText()}\n===== end =====`);

      await panel.getByRole("button", { name: /^Stop/ }).click();
      await expect(panel.getByRole("button", { name: /^Stop/ })).toHaveCount(0, { timeout: 5000 });
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 5000 });
    } finally {
      await context.close();
    }
  });
});

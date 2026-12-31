/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * TG1: template generation Accept merges, never replaces. Against the REAL app
 * (web + API + live + DB) and the stub provider, at 1440x900, 1920x1080 and
 * 390x844:
 *
 *   - text typed inside a section keeps its text (default "Keep mine");
 *   - a discarded section stays as an empty section with its placeholder;
 *   - a failed section stays as an empty section marked failed;
 *   - Accept writes in one editor transaction (no flushSync console errors);
 *   - a second Accept does nothing.
 *
 * Free text above the sections is covered by the merge unit test
 * (template-section-html.test.ts); the template sections fill the whole editor,
 * so there is no "outside" area to type into through the UI.
 *
 *   PLAPP_WEB_URL=http://localhost:3015 PLAPP_PASSWORD=… \
 *   PLAPP_PROJECT_ID=<id> npx playwright test docs/qa/template-generation-accept.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

/* oxlint-disable no-await-in-loop -- one viewport at a time */

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3015";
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
  const consoleErrors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") consoleErrors.push(m.text());
  });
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
  return { context, page, consoleErrors };
}

/** The description editor inside the create modal (the ProseMirror body). */
function descriptionEditor(page: Page) {
  return page.locator('[role="dialog"] .ProseMirror').first();
}

test.describe("template generation Accept merges", () => {
  test("typed text survives; discarded and failed stay empty; one transaction", async ({ browser }) => {
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();

    for (const [width, height] of [
      [1440, 900],
      [1920, 1080],
      [390, 844],
    ]) {
      const { context, page, consoleErrors } = await openCreateModal(browser, width, height, session);
      try {
        const dialog = page.locator('[role="dialog"]').first();

        // Choose the template (auto-applies the empty section skeleton on a new item).
        await dialog.locator("select").first().selectOption({ label: "Module design document" });
        await page.waitForTimeout(800);

        // Type text into the last section ("Open questions") — a section the user typed in.
        const editor = descriptionEditor(page);
        const box = await editor.boundingBox();
        await editor.click({ position: { x: 10, y: (box?.height ?? 200) - 5 } });
        await page.keyboard.type("My own answer, typed by hand.");
        await page.waitForTimeout(300);

        // Open the generation window and run.
        await dialog.getByRole("button", { name: "Fill from document" }).click();
        await page.waitForTimeout(500);
        // The generation window is its own dialog, layered over the create modal.
        const panel = page
          .locator('[role="dialog"]')
          .filter({ hasText: /Generate|Queued|Writing|Done/ })
          .last();
        await panel.locator("textarea").fill("A short source document about tenancy.");
        await panel.getByRole("button", { name: "Generate" }).click();

        // Wait for the run to finish: the Accept button appears only when not running.
        await expect(panel.getByRole("button", { name: /^Accept \d+ sections?$/ })).toBeVisible({ timeout: 120000 });

        // Discard one section ("Requests"): select it, then Discard in the detail pane.
        await panel.locator("li").filter({ hasText: "Requests" }).first().click();
        await panel.getByRole("button", { name: "Discard" }).click();
        await page.waitForTimeout(200);

        // Accept is clickable with the mouse (it is in the pinned footer).
        const accept = panel.getByRole("button", { name: /^Accept \d+ sections?$/ });
        await expect(accept).toBeVisible({ timeout: 15000 });

        // Clear page-load noise so the flushSync check below sees only Accept.
        consoleErrors.length = 0;
        await accept.click();
        await page.waitForTimeout(500);

        // A second Accept does nothing: the window is closed, so no Accept button.
        await expect(panel.getByRole("button", { name: /^Accept \d+ sections?$/ })).toHaveCount(0);

        // The description now holds the merged document.
        const text = await descriptionEditor(page).evaluate((el) => el.textContent || "");

        // The typed text survives (default "Keep mine").
        expect(text).toContain("My own answer, typed by hand.");

        // The discarded section ("Requests") stays as an empty section: its body
        // shows the "Empty" placeholder, never removed.
        const requestsSection = descriptionEditor(page)
          .locator(".node-templateSection")
          .filter({ hasText: "Requests" })
          .first();
        await expect(requestsSection).toContainText("Empty");

        // The failed section ("Services") stays as an empty section marked failed
        // (a danger-coloured status dot), never removed.
        const servicesSection = descriptionEditor(page)
          .locator(".node-templateSection")
          .filter({ hasText: "Services" })
          .first();
        await expect(servicesSection).toContainText("Empty");
        await expect(servicesSection.locator(".bg-danger-primary")).toHaveCount(1);

        // No flushSync console errors: one editor transaction.
        const flushSync = consoleErrors.filter((e) => e.includes("flushSync"));
        expect(flushSync).toEqual([]);

        // Text rendering of the document after Accept (the report the card asks for).
        // eslint-disable-next-line no-console
        console.log(`\n===== document after Accept @${width}x${height} =====\n${text}\n===== end =====`);
      } finally {
        await context.close();
      }
    }
  });

  test("Stop settles within 5 seconds and the in-flight section shows its real final state", async ({ browser }) => {
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();

    const { context, page } = await openCreateModal(browser, 1440, 900, session);
    try {
      const dialog = page.locator('[role="dialog"]').first();

      await dialog.locator("select").first().selectOption({ label: "Module design document" });
      await page.waitForTimeout(800);

      await dialog.getByRole("button", { name: "Fill from document" }).click();
      await page.waitForTimeout(500);
      const panel = page
        .locator('[role="dialog"]')
        .filter({ hasText: /Generate|Queued|Writing|Done/ })
        .last();
      await panel.locator("textarea").fill("A short source document about tenancy.");
      await panel.getByRole("button", { name: "Generate" }).click();

      // Wait until a section is being written (the "Writing" word appears).
      await expect(panel.getByText("Writing").first()).toBeVisible({ timeout: 30000 });

      // Let the first section finish so the run has something to accept, then
      // Stop while a later section is still in flight.
      await expect(panel.getByText("Done", { exact: true }).first()).toBeVisible({ timeout: 30000 });
      const stop = panel.getByRole("button", { name: "Stop", exact: true });
      await expect(stop).toBeVisible({ timeout: 15000 });
      await stop.click();

      // Within 5 seconds the panel settles: Stop is gone and Accept is available.
      await expect(panel.getByRole("button", { name: "Stop", exact: true })).toHaveCount(0, { timeout: 5000 });
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?$/ })).toBeVisible({ timeout: 5000 });

      // The in-flight section is not stuck on "Writing": it shows a settled
      // state (Done / Stopped / Failed), never the pulsing skeleton.
      await expect(panel.getByText("Writing")).toHaveCount(0, { timeout: 5000 });
    } finally {
      await context.close();
    }
  });
});

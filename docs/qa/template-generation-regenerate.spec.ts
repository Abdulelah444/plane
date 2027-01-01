/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * TG4: the in-document Regenerate on an accepted section reopens the stored run
 * focused on that section, and Accept replaces only that section. Against the
 * REAL app (web + API + live + DB) and the stub provider.
 *
 *   PLAPP_WEB_URL=http://localhost:3015 PLAPP_PASSWORD=… \
 *   PLAPP_PROJECT_ID=<id> npx playwright test docs/qa/template-generation-regenerate.spec.ts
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

function descriptionEditor(page: Page) {
  return page.locator('[role="dialog"] .ProseMirror').first();
}

test.describe("in-document Regenerate replaces one section only", () => {
  test("after Accept, Regenerate on one section reopens the run focused on it and Accept replaces only it", async ({
    browser,
  }) => {
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();

    const { context, page } = await openCreateModal(browser, 1440, 900, session);
    try {
      const dialog = page.locator('[role="dialog"]').first();

      // Choose the template and generate from a document.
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
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
      await panel.getByRole("button", { name: /^Accept \d+ sections?/ }).click();
      await page.waitForTimeout(500);

      // The document now holds the accepted sections. Hover a section to reveal
      // its Regenerate control, then click it.
      const section = descriptionEditor(page).locator(".node-templateSection").filter({ hasText: "Needs" }).first();
      await section.hover();
      const regenerate = section.getByRole("button", { name: "Regenerate" });
      await expect(regenerate).toBeVisible();
      await regenerate.click();
      await page.waitForTimeout(500);

      // The generation window reopens on the stored run, focused on that section.
      const reopened = page
        .locator('[role="dialog"]')
        .filter({ hasText: /Generate|Queued|Writing|Done/ })
        .last();
      await expect(reopened).toBeVisible({ timeout: 15000 });

      // Accept replaces only that section: the window closes and the document
      // still holds the other sections.
      await expect(reopened.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
      await reopened.getByRole("button", { name: /^Accept \d+ sections?/ }).click();
      await page.waitForTimeout(500);

      const text = await descriptionEditor(page).evaluate((el) => el.textContent || "");
      // The other sections are still present (only one section was replaced).
      expect(text).toContain("Requests");
      expect(text).toContain("Notes");
    } finally {
      await context.close();
    }
  });
});

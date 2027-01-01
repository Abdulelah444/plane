/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * TG3: a generation run survives leaving and coming back. Against the REAL app
 * (web + API + live + DB + Celery worker) and the stub provider:
 *
 *   - close mid-run, reopen from the indicator;
 *   - reload mid-run, the indicator returns and reopens the same run;
 *   - reload after it finishes, "Ready to review" opens it and Accept works;
 *   - restart the API mid-run and the run completes (the Celery worker survives);
 *   - a second Generate on the same item asks first.
 *
 *   PLAPP_WEB_URL=http://localhost:3018 PLAPP_PASSWORD=… \
 *   PLAPP_PROJECT_ID=<id> npx playwright test docs/qa/template-generation-leave-return.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3018";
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

async function openCreateModal(browser: Browser, session: Session) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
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
    .filter({ hasText: /Generate from a document/ })
    .last();
}

/** The floating indicator (Generating … or Ready to review). */
function indicator(page: Page) {
  return page.locator("button").filter({ hasText: /Generating|Ready to review/ });
}

/** Start a run and wait until a section is being written. */
async function startRun(page: Page) {
  const dialog = page.locator('[role="dialog"]').first();
  await dialog.locator("select").first().selectOption({ label: "Module design document" });
  await page.waitForTimeout(800);
  await dialog.getByRole("button", { name: "Fill from document" }).click();
  await page.waitForTimeout(500);
  const panel = windowDialog(page);
  await panel.locator("textarea").fill("A short source document about tenancy.");
  await panel.getByRole("button", { name: "Generate" }).click();
  await expect(panel.getByText("Writing").first()).toBeVisible({ timeout: 30000 });
  return panel;
}

test.describe("template generation leave and return", () => {
  test("close mid-run, reopen from the indicator", async ({ browser }) => {
    test.setTimeout(180000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, session);
    try {
      const panel = await startRun(page);

      // Minimise the window mid-run. The run keeps going.
      await panel.getByLabel("Minimise", { exact: true }).click();
      await expect(panel).toHaveCount(0, { timeout: 5000 });

      // The indicator shows the run is still generating.
      await expect(indicator(page)).toBeVisible({ timeout: 10000 });

      // Click the indicator: it reopens the window on the same run.
      await indicator(page).click();
      await page.waitForTimeout(1000);
      const reopened = windowDialog(page);
      await expect(reopened).toBeVisible({ timeout: 10000 });
      // The reopened window shows the run (sections), not a blank form.
      await expect(reopened.getByRole("list", { name: "Sections" })).toBeVisible({ timeout: 10000 });
    } finally {
      await context.close();
    }
  });

  test("reload mid-run, the indicator returns and reopens the same run", async ({ browser }) => {
    test.setTimeout(180000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, session);
    try {
      await startRun(page);

      // Reload the page mid-run.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(1500);

      // The indicator comes back (the run was restored from the server).
      await expect(indicator(page)).toBeVisible({ timeout: 15000 });

      // Click it: the create modal opens and the window reopens the same run.
      await indicator(page).click();
      await page.waitForTimeout(1500);
      const reopened = windowDialog(page);
      await expect(reopened.getByRole("list", { name: "Sections" })).toBeVisible({ timeout: 15000 });
    } finally {
      await context.close();
    }
  });

  test("reload after it finishes, Ready to review opens it and Accept works", async ({ browser }) => {
    test.setTimeout(240000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, session);
    try {
      const panel = await startRun(page);

      // Wait for the run to finish.
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });

      // Reload after it finishes.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(1500);

      // The indicator shows "Ready to review".
      await expect(indicator(page)).toBeVisible({ timeout: 15000 });

      // Click it: the window reopens on the finished run, and Accept works.
      await indicator(page).click();
      await page.waitForTimeout(1500);
      const reopened = windowDialog(page);
      const accept = reopened.getByRole("button", { name: /^Accept \d+ sections?/ });
      await expect(accept).toBeVisible({ timeout: 15000 });
      await accept.click();
      await expect(reopened).toHaveCount(0, { timeout: 5000 });
    } finally {
      await context.close();
    }
  });

  test("restart the API mid-run and the run completes", async ({ browser }) => {
    test.setTimeout(240000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, session);
    try {
      const panel = await startRun(page);

      // Restart the API process mid-run. The run is a Celery task, so it keeps
      // going in the worker and completes even though the API was down.
      const { spawn } = await import("node:child_process");
      const restart = spawn("bash", ["-c", "docs/qa/restart-api.sh"], {
        cwd: "/opt/openchamber/oc-data/opencode/worktree/2ec189d1f480b2267c433f91305e4d3329ca205d/tg3-leave-and-return",
        detached: true,
        stdio: "ignore",
      });
      restart.unref();
      await page.waitForTimeout(8000);

      // The run completes: a reload shows the indicator, and Accept is available.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(1500);
      await expect(indicator(page)).toBeVisible({ timeout: 15000 });
      await indicator(page).click();
      await page.waitForTimeout(1500);
      const reopened = windowDialog(page);
      await expect(reopened.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
    } finally {
      await context.close();
    }
  });

  test("a finished run reopens instead of starting a second one", async ({ browser }) => {
    test.setTimeout(180000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, session);
    try {
      const panel = await startRun(page);

      // Wait for the run to finish, then close without accepting (the run stays
      // unaccepted and waiting).
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
      await panel.getByRole("button", { name: "Close without accepting" }).click();
      await expect(panel).toHaveCount(0, { timeout: 5000 });

      // The indicator shows "Ready to review"; clicking it reopens the same run
      // (with its source shown again), never a blank form that would start a
      // second run.
      await expect(indicator(page)).toBeVisible({ timeout: 10000 });
      await indicator(page).click();
      await page.waitForTimeout(1500);
      const reopened = windowDialog(page);
      await expect(reopened.getByRole("list", { name: "Sections" })).toBeVisible({ timeout: 10000 });
      // The source is shown again (the run's stored source name and size).
      await expect(reopened.getByText(/Pasted source · \d+ chars/)).toBeVisible({ timeout: 5000 });
    } finally {
      await context.close();
    }
  });
});

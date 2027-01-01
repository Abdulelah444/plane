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

/* oxlint-disable no-await-in-loop -- one viewport at a time */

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

/** Create a work item and a finished, unaccepted run on it, through the API. */
async function createIssueWithFinishedRun(session: Session): Promise<string> {
  const headers = { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf };
  // Create the work item.
  const issueRes = await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/issues/`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ name: "Banner test item" }),
  });
  const issue = (await issueRes.json()) as { id: string };
  // Find the default template.
  const tplRes = await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/`, { headers });
  const tplData = (await tplRes.json()) as { id: string }[];
  const templateId = tplData[0]?.id ?? "";
  // Start a run on the issue.
  const form = new FormData();
  form.append("source", "A short source document about tenancy.");
  form.append("target_kind", "issue");
  form.append("target_id", issue.id);
  const startRes = await fetch(
    `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/${templateId}/generations/`,
    { method: "POST", headers, body: form }
  );
  const run = (await startRes.json()) as { id: string };
  // Wait for it to finish.
  for (let i = 0; i < 60; i++) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const r = await fetch(
      `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/${templateId}/generations/${run.id}/`,
      { headers }
    );
    const d = (await r.json()) as { status: string };
    if (d.status === "done" || d.status === "failed" || d.status === "stopped") break;
  }
  return issue.id;
}

/** Create a finished, unaccepted run on a page, through the API. */
async function createPageWithFinishedRun(session: Session, pageId: string): Promise<void> {
  const headers = { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf };
  const tplRes = await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/`, { headers });
  const tplData = (await tplRes.json()) as { id: string }[];
  const templateId = tplData[0]?.id ?? "";
  const form = new FormData();
  form.append("source", "A short source document about tenancy.");
  form.append("target_kind", "page");
  form.append("target_id", pageId);
  const startRes = await fetch(
    `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/${templateId}/generations/`,
    { method: "POST", headers, body: form }
  );
  const run = (await startRes.json()) as { id: string };
  for (let i = 0; i < 60; i++) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const r = await fetch(
      `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/${templateId}/generations/${run.id}/`,
      { headers }
    );
    const d = (await r.json()) as { status: string };
    if (d.status === "done" || d.status === "failed" || d.status === "stopped") break;
  }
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
      await startRun(page);

      // Restart the API process mid-run. The run is a Celery task, so it keeps
      // going in the worker and completes even though the API was down.
      const { spawn } = await import("node:child_process");
      const restart = spawn("bash", ["-c", "docs/qa/restart-api.sh"], {
        cwd: process.cwd(),
        detached: true,
        stdio: "ignore",
        env: { ...process.env, PLAPP_API_PORT: process.env.PLAPP_API_PORT ?? "8012" },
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

  test("a new item's typed draft is restored when the run is reopened", async ({ browser }) => {
    test.setTimeout(240000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const { context, page } = await openCreateModal(browser, session);
    try {
      const dialog = page.locator('[role="dialog"]').first();

      // The default template is auto-applied; type a title and a sentence in the
      // description before generating.
      await dialog.locator("#name").fill("My draft title");
      const editor = dialog.locator(".ProseMirror").first();
      await editor.click();
      await page.keyboard.type("A sentence I typed by hand.");
      await page.waitForTimeout(300);

      // Start a run (the template is already selected).
      await dialog.getByRole("button", { name: "Fill from document" }).click();
      await page.waitForTimeout(500);
      const panel = windowDialog(page);
      await panel.locator("textarea").fill("A short source document about tenancy.");
      await panel.getByRole("button", { name: "Generate" }).click();
      await expect(panel.getByText("Writing").first()).toBeVisible({ timeout: 30000 });

      // Close the create dialog (Esc closes the whole modal; the run keeps going).
      await page.keyboard.press("Escape");
      await page.waitForTimeout(1000);

      // The indicator shows the run; clicking it reopens the dialog with the draft.
      await expect(indicator(page)).toBeVisible({ timeout: 10000 });
      await indicator(page).click();
      await page.waitForTimeout(2000);

      // The title and the typed sentence are back.
      const reopenedDialog = page.locator('[role="dialog"]').first();
      await expect(reopenedDialog.locator("#name")).toHaveValue("My draft title", { timeout: 10000 });
      await expect(reopenedDialog.locator(".ProseMirror").first()).toContainText("A sentence I typed by hand.");

      // Accept: the title and the sentence survive above the accepted sections.
      const reopened = windowDialog(page);
      await expect(reopened.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
      await reopened.getByRole("button", { name: /^Accept \d+ sections?/ }).click();
      await page.waitForTimeout(500);
      await expect(reopenedDialog.locator("#name")).toHaveValue("My draft title");
      await expect(reopenedDialog.locator(".ProseMirror").first()).toContainText("A sentence I typed by hand.");
    } finally {
      await context.close();
    }
  });

  test("a finished run shows a Review/Dismiss banner on the work item", async ({ browser }) => {
    test.setTimeout(240000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();

    // Create a work item and a finished run on it, through the API.
    const issueId = await createIssueWithFinishedRun(session);

    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await context.addCookies([
      {
        name: "session-id",
        value: session.cookie.split(";")[0].split("=")[1],
        domain: new URL(WEB).hostname,
        path: "/",
      },
    ]);
    const page = await context.newPage();
    try {
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT}/issues/${issueId}`, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(2000);

      // The banner appears with Review and Dismiss.
      const banner = page.getByText("A generated document is ready to review.");
      await expect(banner).toBeVisible({ timeout: 15000 });
      await expect(page.getByRole("button", { name: "Review" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Dismiss" })).toBeVisible();

      // Review opens the generation window on that run.
      await page.getByRole("button", { name: "Review" }).click();
      await page.waitForTimeout(1000);
      const panel = windowDialog(page);
      await expect(panel.getByRole("list", { name: "Sections" })).toBeVisible({ timeout: 10000 });

      // Close the window; the banner is still there (the run is still waiting).
      await panel.getByRole("button", { name: "Close without accepting" }).click();
      await page.waitForTimeout(1000);
      await expect(banner).toBeVisible({ timeout: 10000 });

      // Dismiss resolves the run and removes the banner.
      await page.getByRole("button", { name: "Dismiss" }).click();
      await page.waitForTimeout(1000);
      await expect(banner).toHaveCount(0, { timeout: 10000 });
    } finally {
      await context.close();
    }
  });

  test("a finished run shows a Review/Dismiss banner on the Page", async ({ browser }) => {
    test.setTimeout(240000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "";
    expect(PAGE_ID, "set PLAPP_PAGE_ID to the seeded QA page").toBeTruthy();
    const session = await signIn();

    // Create a finished, unaccepted run on the page, through the API.
    await createPageWithFinishedRun(session, PAGE_ID);

    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await context.addCookies([
      {
        name: "session-id",
        value: session.cookie.split(";")[0].split("=")[1],
        domain: new URL(WEB).hostname,
        path: "/",
      },
    ]);
    const page = await context.newPage();
    try {
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT}/pages/${PAGE_ID}`, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(3000);

      // The banner appears with Review and Dismiss.
      const banner = page.getByText("A generated document is ready to review.");
      await expect(banner).toBeVisible({ timeout: 15000 });
      await expect(page.getByRole("button", { name: "Review" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Dismiss" })).toBeVisible();

      // Dismiss resolves the run and removes the banner.
      await page.getByRole("button", { name: "Dismiss" }).click();
      await page.waitForTimeout(1000);
      await expect(banner).toHaveCount(0, { timeout: 10000 });
    } finally {
      await context.close();
    }
  });
});

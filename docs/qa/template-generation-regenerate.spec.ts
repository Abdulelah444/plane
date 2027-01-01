/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * TG4: the in-document Regenerate on an accepted section reopens the stored run
 * focused on that section, and Accept replaces only that section. Against the
 * REAL app (web + API + live + DB) and the stub provider.
 *
 * The flow runs on the work item detail page (the item-1 "Fill from document"
 * entry), where the template-section Regenerate handler is wired: create a work
 * item, fill from a document, Accept it, reload (the editor shows the accepted
 * sections), Regenerate one section ("Requests"), Accept, and confirm the other
 * sections are still there and the regenerated section keeps its heading.
 *
 * Prereqs: web, API, live, a Celery worker on the template_generation queue, and
 * the stub provider:
 *
 *   python3 docs/qa/stub_provider.py --port 9093 \
 *     --script /tmp/opencode/tg1-stub-script.json --delay 1.5
 *
 *   PLAPP_WEB_URL=http://localhost:3020 PLAPP_PROJECT_ID=<id> \
 *   PLAPP_PASSWORD=… npx playwright test docs/qa/template-generation-regenerate.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

/* oxlint-disable no-await-in-loop -- one viewport at a time */

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3020";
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

/** Create a work item through the API and return its id. */
async function createIssue(session: Session): Promise<string> {
  const res = await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/issues/`, {
    method: "POST",
    headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf, "Content-Type": "application/json" },
    body: JSON.stringify({ name: "TG4 regenerate item" }),
  });
  const issue = (await res.json()) as { id: string };
  return issue.id;
}

async function openDetailPage(browser: Browser, session: Session, issueId: string) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addCookies([
    { name: "session-id", value: session.cookie.split(";")[0].split("=")[1], domain: new URL(WEB).hostname, path: "/" },
  ]);
  const page = await context.newPage();
  await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT}/issues/${issueId}`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1500);
  const tour = page.getByRole("button", { name: /No thanks, I will explore it myself/ });
  if (await tour.count()) {
    await tour.first().click();
    await page.waitForTimeout(800);
  }
  return { context, page };
}

function generationPanel(page: Page) {
  return page.locator('[role="dialog"]').filter({ hasText: "Generate from a document" }).last();
}

test.describe("in-document Regenerate replaces one section only", () => {
  test("after Accept, Regenerate on one section reopens the run focused on it and Accept replaces only it", async ({
    browser,
  }) => {
    test.setTimeout(300000);
    expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
    const session = await signIn();
    const issueId = await createIssue(session);

    const { context, page } = await openDetailPage(browser, session, issueId);
    try {
      // Fill from document on the detail page: pick the template, generate, Accept.
      await page.getByRole("button", { name: "Fill from document" }).first().click();
      await page.waitForTimeout(800);
      const picker = page.locator('[role="dialog"]').filter({ hasText: "Module design document" }).first();
      await picker.locator("button").filter({ hasText: "Module design document" }).first().click();
      await page.waitForTimeout(1000);
      const panel = generationPanel(page);
      await panel.locator("textarea").fill("A short source document about tenancy.");
      await panel.getByRole("button", { name: "Generate" }).click();
      await expect(panel.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
      await panel.getByRole("button", { name: /^Accept \d+ sections?/ }).click();
      await page.waitForTimeout(800);

      // Reload so the editor shows the accepted sections (the detail editor reads
      // its initial value once).
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(3000);
      const section = page.locator(".node-templateSection").filter({ hasText: "Requests" }).first();
      await section.waitFor({ timeout: 20000 });
      // A heading of another section, to show it survives the single-section Accept.
      await expect(page.locator(".node-templateSection").filter({ hasText: "Records" }).first()).toBeVisible();

      // Hover the section header to reveal its Regenerate control, then click it.
      const header = section.locator(".template-section > div").first();
      await header.scrollIntoViewIfNeeded();
      await page.waitForTimeout(300);
      await header.hover();
      const regenerate = section.getByRole("button", { name: "Regenerate" });
      await expect(regenerate).toBeVisible();
      await regenerate.click();

      // The generation window reopens on the stored run, focused on that section.
      const reopened = generationPanel(page);
      await expect(reopened).toBeVisible({ timeout: 15000 });
      await expect(reopened.getByRole("heading", { name: "Requests", level: 2 })).toBeVisible({ timeout: 15000 });

      // Accept replaces only that section: the window closes and the document
      // still holds the other sections.
      await expect(reopened.getByRole("button", { name: /^Accept \d+ sections?/ })).toBeVisible({ timeout: 120000 });
      await reopened.getByRole("button", { name: /^Accept \d+ sections?/ }).click();
      await page.waitForTimeout(800);
      await expect(reopened).toHaveCount(0);

      // Reload to read the saved document: another section is still present and
      // the regenerated section keeps its heading and its new content.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(3000);
      const sections = page.locator(".node-templateSection");
      await expect(sections.filter({ hasText: "Records" }).first()).toBeVisible({ timeout: 20000 });
      const requests = sections.filter({ hasText: "Requests" }).first();
      await expect(requests).toBeVisible();
      await expect(requests).toContainText("Create an invitation");
    } finally {
      await context.close();
    }
  });
});

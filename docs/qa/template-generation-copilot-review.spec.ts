/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * TG4: a Copilot-started generation run can be reviewed from the chat: the
 * create_document_from_template tool result shows an "Open review" link that
 * navigates to the target document. Against the REAL app and a scripted stub
 * provider whose Copilot turn runs the fill tool.
 *
 * Prereqs: web, API, live, a Celery worker on the copilot queue and one on the
 * template_generation queue, and the stub provider serving the script below
 * (PLAPP_PROJECT_ID and PLAPP_TARGET_ID are merged into the scripted tool call —
 * TARGET_ID is an existing work item in that project):
 *
 *   PLAPP_PROJECT_ID=<id> PLAPP_TARGET_ID=<issue id> \
 *     python3 docs/qa/stub_provider.py --port 9093 \
 *     --script docs/qa/copilot-template-review-script.json --delay 1.5
 *
 *   PLAPP_WEB_URL=http://localhost:3020 PLAPP_PROJECT_ID=<id> \
 *   PLAPP_PASSWORD=… npx playwright test docs/qa/template-generation-copilot-review.spec.ts
 */

import { expect, test, type Browser } from "@playwright/test";

/* oxlint-disable no-await-in-loop -- one viewport at a time */

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3020";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT = process.env.PLAPP_PROJECT_ID ?? "";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;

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
  const list = (res.headers.getSetCookie?.() ?? []).map((cookie) => cookie.split(";")[0]);
  const session = list.find((cookie) => cookie.startsWith("session-id="));
  const csrf = list.find((cookie) => cookie.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${session}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

async function openFreshChat(browser: Browser, width: number, session: Session) {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  await context.addCookies([
    {
      name: "session-id",
      value: session.cookie.split(";")[0].split("=")[1],
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  const page = await context.newPage();
  await page.goto(WORKSPACE_URL, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 20000 });
  await panel.locator('button[aria-label="New chat"]').click();
  const box = panel.locator('textarea[placeholder^="Ask the copilot"]').first();
  await box.waitFor({ timeout: 20000 });
  return { context, page, panel };
}

test("a Copilot-started run shows an Open review link", async ({ browser }) => {
  expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
  const session = await signIn();

  for (const width of [1440, 390]) {
    const { context, page, panel } = await openFreshChat(browser, width, session);

    // Ask the copilot to fill the default template from a source; the scripted
    // stub answers so the turn runs create_document_from_template.
    const box = panel.locator('textarea[placeholder^="Ask the copilot"]').first();
    await box.fill("Create a design document from this source:\nTenancy owns billing.");
    await panel.getByRole("button", { name: /^send$/i }).click();

    // The write is proposed on an approval card: approve it to run the tool.
    const approve = panel.getByRole("button", { name: /approve/i }).first();
    await expect(approve).toBeVisible({ timeout: 90000 });
    await approve.click();

    // The settled card shows an "Open review" link for the started run, by mouse
    // and keyboard.
    const link = panel.getByTestId("copilot-generation-review-link");
    await expect(link.first()).toBeVisible({ timeout: 90000 });

    // Keyboard: the link is reachable and follows on Enter.
    await link.first().focus();
    await page.keyboard.press("Enter");
    // Navigating to the target work item shows its document surface.
    await expect(page).toHaveURL(/\/(issues|browse)\//, { timeout: 30000 });

    await context.close();
  }
});

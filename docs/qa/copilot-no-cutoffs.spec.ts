/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * N1 · Copilot: no cutoffs, anywhere — against the REAL app (no harness).
 *
 * Proves, in the running product:
 *
 *  - a long message (12,000 characters) is sent whole: the composer shows a
 *    character count and the model's budget readout, and the message is not
 *    truncated in the transcript;
 *  - an oversized paste (200,000 characters) becomes a chat attachment and the
 *    "Pasted text, N characters" chip appears in the files list;
 *  - the character count and budget readout appear once the message is long.
 *
 * Prereqs: the API and web are running with a stub provider
 * (docs/qa/stub_provider.py on :9099, model "stub-model"). Sign-in is password
 * auth against the API, exactly like page-open-lock.spec.ts.
 *
 *   PLAPP_WEB_URL=http://localhost:3002 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/copilot-no-cutoffs.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";

type Session = { cookie: string; csrf: string };

// Sign in ONCE for the whole spec and reuse the session cookie. The sign-in
// endpoint is rate-limited (10/minute per IP), so signing in per test would
// exhaust the budget when the copilot spec and page-open-lock run together.
let cachedSession: Session | null = null;

async function authSession(): Promise<Session> {
  if (!cachedSession) cachedSession = await signIn();
  return cachedSession;
}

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

async function openCopilot(browser: Browser, auth: Session, viewport: { width: number; height: number }) {
  const context = await browser.newContext({ viewport });
  await context.addCookies([
    {
      name: "session-id",
      value: auth.cookie.split(";")[0].slice("session-id=".length),
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  const page = await context.newPage();
  await page.goto(`${WEB}/${WORKSPACE}/projects/`, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 20000 });
  return { context, page, panel };
}

/** The composer textarea inside the open panel. */
const composer = (page: Page) => page.locator('textarea[placeholder^="Ask the copilot"]').first();

test.describe("copilot no cutoffs @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a long message shows a character count and budget readout", async ({ browser }) => {
    const s = await authSession();
    const { context, page } = await openCopilot(browser, s, { width: 1440, height: 900 });
    try {
      const input = composer(page);
      await input.waitFor({ timeout: 20000 });

      // A short message shows no count.
      await input.fill("hi");
      await expect(page.getByTestId("copilot-char-count")).toBeHidden();

      // A long message (12,000 characters) shows the count and budget readout.
      const long = "x".repeat(12_000);
      await input.fill(long);
      const count = page.getByTestId("copilot-char-count");
      await expect(count).toBeVisible();
      await expect(count).toContainText("12,000");
      // The budget readout names the model's budget.
      await expect(count).toContainText("model budget");
    } finally {
      await context.close();
    }
  });

  test("a 12,000-character message is sent whole, not truncated", async ({ browser }) => {
    const s = await authSession();
    const { context, page } = await openCopilot(browser, s, { width: 1440, height: 900 });
    try {
      const input = composer(page);
      await input.waitFor({ timeout: 20000 });

      const lastLine = "THE VERY LAST LINE OF THE MESSAGE";
      const message = "x".repeat(12_000) + "\n" + lastLine;
      await input.fill(message);
      await input.press("Enter");

      // The user's own message is echoed back whole in the transcript, in the
      // user bubble (a `whitespace-pre-wrap` span, not the assistant's prose).
      const userTurn = page
        .getByTestId("copilot-panel")
        .locator("span.whitespace-pre-wrap")
        .filter({ hasText: "THE VERY LAST LINE" })
        .first();
      await expect(userTurn).toContainText(lastLine, { timeout: 30000 });
    } finally {
      await context.close();
    }
  });

  test("a 200,000-character paste becomes a 'Pasted text' chip", async ({ browser }) => {
    const s = await authSession();
    const { context, page } = await openCopilot(browser, s, { width: 1440, height: 900 });
    try {
      const input = composer(page);
      await input.waitFor({ timeout: 20000 });

      const paste = "y".repeat(200_000);
      await input.fill(paste);
      await input.press("Enter");

      // The oversized paste became a chat attachment, surfaced as a chip in the
      // files list (opened with the files toggle).
      await page.getByTestId("copilot-files-toggle").click();
      const filesList = page.getByTestId("copilot-files-list");
      await expect(filesList).toContainText("Pasted text", { timeout: 30000 });
      await expect(filesList).toContainText("200,000");
    } finally {
      await context.close();
    }
  });
});

test.describe("copilot no cutoffs @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the character count and budget readout show on a phone", async ({ browser }) => {
    const s = await authSession();
    const { context, page } = await openCopilot(browser, s, { width: 390, height: 844 });
    try {
      const input = composer(page);
      await input.waitFor({ timeout: 20000 });

      const long = "x".repeat(12_000);
      await input.fill(long);
      const count = page.getByTestId("copilot-char-count");
      await expect(count).toBeVisible();
      await expect(count).toContainText("12,000");
    } finally {
      await context.close();
    }
  });

  test("a 12,000-character message is sent whole on a phone", async ({ browser }) => {
    const s = await authSession();
    const { context, page } = await openCopilot(browser, s, { width: 390, height: 844 });
    try {
      const input = composer(page);
      await input.waitFor({ timeout: 20000 });

      const lastLine = "THE VERY LAST LINE OF THE MESSAGE";
      const message = "x".repeat(12_000) + "\n" + lastLine;
      await input.fill(message);
      await input.press("Enter");

      const userTurn = page
        .getByTestId("copilot-panel")
        .locator("span.whitespace-pre-wrap")
        .filter({ hasText: "THE VERY LAST LINE" })
        .first();
      await expect(userTurn).toContainText(lastLine, { timeout: 30000 });
    } finally {
      await context.close();
    }
  });

  test("a 200,000-character paste becomes a 'Pasted text' chip on a phone", async ({ browser }) => {
    const s = await authSession();
    const { context, page } = await openCopilot(browser, s, { width: 390, height: 844 });
    try {
      const input = composer(page);
      await input.waitFor({ timeout: 20000 });

      const paste = "y".repeat(200_000);
      await input.fill(paste);
      await input.press("Enter");

      await page.getByTestId("copilot-files-toggle").click();
      const filesList = page.getByTestId("copilot-files-list");
      await expect(filesList).toContainText("Pasted text", { timeout: 30000 });
      await expect(filesList).toContainText("200,000");
    } finally {
      await context.close();
    }
  });
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * A message sent while the copilot session is still LOADING must survive: it
 * appears as soon as the older conversation arrives, is sent with that history,
 * and is still there — once, in order — after a reload. This guards the
 * load-replaces-turns race in copilot.store.ts.
 *
 * Prereqs: API, web and a worker on the `copilot` queue with a stub provider
 * (docs/qa/stub_provider.py). Sign-in is password auth, like page-open-lock.spec.ts.
 *
 *   PLAPP_WEB_URL=http://localhost:3002 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/copilot-send-during-load.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";

type Session = { cookie: string; csrf: string };

// Sign in once per spec run and reuse the cookie: the sign-in endpoint is
// rate-limited, so per-test sign-ins would exhaust the budget when companion
// specs run together.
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
  const list = (res.headers.getSetCookie?.() ?? []).map((cookie) => cookie.split(";")[0]);
  const session = list.find((cookie) => cookie.startsWith("session-id="));
  const csrf = list.find((cookie) => cookie.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${session}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

const composer = (page: Page) => page.locator('textarea[placeholder^="Ask the copilot"]').first();

/** The transcript's message bubbles, in document order (user and assistant). */
const messages = (page: Page) => page.getByTestId("copilot-panel").locator("span.whitespace-pre-wrap");

/**
 * Open the copilot panel on the projects screen. When ``delayLoad`` is set, the
 * session GET is held back two seconds so a message can be sent mid-load.
 */
async function openCopilot(page: Page, options: { delayLoad?: boolean } = {}): Promise<void> {
  if (options.delayLoad) {
    await page.route("**/ai/copilot/session/", async (route) => {
      if (route.request().method() === "GET") await page.waitForTimeout(2000);
      await route.continue();
    });
  }
  await page.goto(`${WEB}/${WORKSPACE}/projects/`, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  await page.getByTestId("copilot-panel").waitFor({ timeout: 20000 });
}

/** Send ``text`` and wait until the settle-time save has reached the server. */
async function sendAndWaitForSave(page: Page, text: string): Promise<void> {
  const input = composer(page);
  await input.waitFor({ timeout: 20000 });
  const saved = page.waitForResponse(
    (response) => response.request().method() === "PUT" && response.url().includes("/ai/copilot/session/"),
    { timeout: 30000 }
  );
  await input.fill(text);
  await input.press("Enter");
  await saved;
}

async function runScenario(browser: Browser, viewport: { width: number; height: number }): Promise<void> {
  const auth = await authSession();
  const stamp = Date.now();
  const seed = `seed before load ${stamp}`;
  const sent = `sent during load ${stamp}`;

  // Seed one older message so "in order" has a fixed earlier row to compare.
  const seedContext = await browser.newContext({ viewport });
  await seedContext.addCookies([
    {
      name: "session-id",
      value: auth.cookie.split(";")[0].slice("session-id=".length),
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  const seedPage = await seedContext.newPage();
  await openCopilot(seedPage);
  await sendAndWaitForSave(seedPage, seed);
  await seedContext.close();

  // Reopen a fresh page with the session GET held back, and send immediately.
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
  await openCopilot(page, { delayLoad: true });
  await sendAndWaitForSave(page, sent);
  await context.close();

  // Reload once more and confirm both messages are intact, once each, in order.
  const verifyContext = await browser.newContext({ viewport });
  await verifyContext.addCookies([
    {
      name: "session-id",
      value: auth.cookie.split(";")[0].slice("session-id=".length),
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  const verifyPage = await verifyContext.newPage();
  await openCopilot(verifyPage);
  try {
    await expect(messages(verifyPage).filter({ hasText: sent }).first()).toBeVisible({ timeout: 30000 });
    const texts = await messages(verifyPage).allTextContents();
    const seedIndex = texts.indexOf(seed);
    const sentIndex = texts.indexOf(sent);
    expect(texts.filter((text) => text === sent)).toHaveLength(1);
    expect(seedIndex).toBeGreaterThanOrEqual(0);
    expect(sentIndex).toBeGreaterThan(seedIndex);
  } finally {
    await verifyContext.close();
  }
}

test.describe("send during a pending load @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a message sent while the session loads survives a reload, once, in order", async ({ browser }) => {
    await runScenario(browser, { width: 1440, height: 900 });
  });
});

test.describe("send during a pending load @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("a message sent while the session loads survives a reload, once, in order", async ({ browser }) => {
    await runScenario(browser, { width: 390, height: 844 });
  });
});

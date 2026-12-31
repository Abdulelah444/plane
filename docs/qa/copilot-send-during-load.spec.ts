/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Messages sent while the copilot session is still LOADING or while a chat
 * switch is pending must survive: they appear at once, go to the chat the user
 * is switching to (with that chat's history), cannot run two turns at once, and
 * are still there — once, in order — after a reload. This guards the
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

/** The composer's stop button — shown while a turn is running (or waiting on a switch). */
const stopButton = (page: Page) => page.getByTestId("copilot-panel").getByRole("button", { name: "Stop", exact: true });

/** The composer's Send button — shown (and enabled with text) when idle. */
const sendButton = (page: Page) => page.getByTestId("copilot-panel").getByRole("button", { name: "Send", exact: true });

/** The header button that starts a fresh chat. */
const newChatButton = (page: Page) =>
  page.getByTestId("copilot-panel").getByRole("button", { name: "New chat", exact: true });

/**
 * Open the copilot panel on the projects screen. ``delayLoadMs`` holds the
 * session GET back so a message can be sent mid-load.
 */
async function openCopilot(page: Page, options: { delayLoadMs?: number } = {}): Promise<void> {
  if (options.delayLoadMs) {
    await page.route("**/ai/copilot/session/", async (route) => {
      if (route.request().method() === "GET") await page.waitForTimeout(options.delayLoadMs);
      await route.continue();
    });
  }
  await page.goto(`${WEB}/${WORKSPACE}/projects/`, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  await page.getByTestId("copilot-panel").waitFor({ timeout: 20000 });
}

/** How many session saves (PUT /ai/copilot/session/) this page has made so far. */
const sessionPuts = new WeakMap<Page, number>();

function countSessionPuts(page: Page): Promise<number> {
  if (!sessionPuts.has(page)) {
    sessionPuts.set(page, 0);
    page.on("request", (request) => {
      if (request.method() === "PUT" && request.url().includes("/ai/copilot/session/")) {
        sessionPuts.set(page, (sessionPuts.get(page) ?? 0) + 1);
      }
    });
  }
  return Promise.resolve(sessionPuts.get(page) ?? 0);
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

async function newPageWithAuth(browser: Browser, viewport: { width: number; height: number }): Promise<Page> {
  const auth = await authSession();
  const context = await browser.newContext({ viewport });
  await context.addCookies([
    {
      name: "session-id",
      value: auth.cookie.split(";")[0].slice("session-id=".length),
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  return context.newPage();
}

/** Read the transcript after a fresh reload of the active chat. */
async function reloadAndRead(browser: Browser, viewport: { width: number; height: number }): Promise<string[]> {
  const page = await newPageWithAuth(browser, viewport);
  await openCopilot(page);
  await messages(page)
    .first()
    .waitFor({ timeout: 30000 })
    .catch(() => {});
  const texts = await messages(page).allTextContents();
  await page.context().close();
  return texts;
}

/** The logged-in browser page opens the panel; the caller closes ``page.context()``. */
async function requirePage(browser: Browser, viewport: { width: number; height: number }): Promise<Page> {
  const page = await newPageWithAuth(browser, viewport);
  await openCopilot(page);
  return page;
}

async function runScenario(browser: Browser, viewport: { width: number; height: number }): Promise<void> {
  const stamp = Date.now();
  const seed = `seed before load ${stamp}`;
  const sent = `sent during load ${stamp}`;

  // Seed one older message so "in order" has a fixed earlier row to compare.
  const seedPage = await requirePage(browser, viewport);
  await sendAndWaitForSave(seedPage, seed);
  await seedPage.context().close();

  // Reopen a fresh page with the session GET held back, and send immediately.
  const page = await newPageWithAuth(browser, viewport);
  await openCopilot(page, { delayLoadMs: 2000 });
  await sendAndWaitForSave(page, sent);
  await page.context().close();

  // Reload once more and confirm both messages are intact, once each, in order.
  const texts = await reloadAndRead(browser, viewport);
  expect(texts.filter((text) => text === sent)).toHaveLength(1);
  expect(texts.indexOf(sent)).toBeGreaterThan(texts.indexOf(seed));
  expect(texts.indexOf(seed)).toBeGreaterThanOrEqual(0);
}

/**
 * Two quick messages sent while the session loads: the first is accepted, the
 * second is refused (the composer is busy — Stop is showing, no second send),
 * and only one turn reaches the server.
 */
async function runTwoQuickSends(browser: Browser, viewport: { width: number; height: number }): Promise<void> {
  const stamp = Date.now();
  const first = `first during load ${stamp}`;
  const second = `second during load ${stamp}`;

  const page = await newPageWithAuth(browser, viewport);
  let streamPosts = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().includes("/ai/copilot/stream/")) streamPosts++;
  });
  await openCopilot(page, { delayLoadMs: 4000 });
  const input = composer(page);
  await input.waitFor({ timeout: 20000 });
  const savesBefore = await countSessionPuts(page);

  await input.fill(first);
  await input.press("Enter");
  // While the load is still pending the composer is busy: Stop shows, Send does not.
  await expect(stopButton(page)).toBeVisible({ timeout: 5000 });
  // A second Enter while busy does nothing (the send gate refuses it).
  await input.fill(second);
  await input.press("Enter");
  await expect(sendButton(page)).toHaveCount(0);

  await expect(stopButton(page)).toHaveCount(0, { timeout: 60000 });
  await expect.poll(() => countSessionPuts(page), { timeout: 30000 }).toBeGreaterThan(savesBefore);
  await page.context().close();

  expect(streamPosts).toBe(1);
  const texts = await reloadAndRead(browser, viewport);
  expect(texts.filter((text) => text === first)).toHaveLength(1);
  expect(texts.filter((text) => text === second)).toHaveLength(0);
}

/**
 * A message sent while a delayed New chat is pending: it lands in the fresh
 * chat and is still there after a reload.
 */
async function runSendDuringNewChat(browser: Browser, viewport: { width: number; height: number }): Promise<void> {
  const stamp = Date.now();
  const sent = `sent during new chat ${stamp}`;

  const page = await newPageWithAuth(browser, viewport);
  await openCopilot(page);
  await page.route("**/ai/copilot/sessions/", async (route) => {
    if (route.request().method() === "POST") await page.waitForTimeout(2500);
    await route.continue();
  });

  const savesBefore = await countSessionPuts(page);
  await newChatButton(page).click();
  const input = composer(page);
  await input.waitFor({ timeout: 20000 });
  await input.fill(sent);
  await input.press("Enter");
  // While the new-chat request is pending the composer is busy: Stop shows.
  await expect(stopButton(page)).toBeVisible({ timeout: 5000 });

  await expect(stopButton(page)).toHaveCount(0, { timeout: 60000 });
  await expect.poll(() => countSessionPuts(page), { timeout: 30000 }).toBeGreaterThan(savesBefore);
  await page.context().close();

  const texts = await reloadAndRead(browser, viewport);
  expect(texts.filter((text) => text === sent)).toHaveLength(1);
}

/**
 * Stop while a send is still waiting on the delayed session load: the turn is
 * refused at once (no stream POST), the message stays in the chat and survives
 * a reload as a stopped turn.
 */
async function runStopDuringLoad(browser: Browser, viewport: { width: number; height: number }): Promise<void> {
  const stamp = Date.now();
  const sent = `stopped during load ${stamp}`;

  const page = await newPageWithAuth(browser, viewport);
  let streamPosts = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().includes("/ai/copilot/stream/")) streamPosts++;
  });
  await openCopilot(page, { delayLoadMs: 3000 });
  const input = composer(page);
  await input.waitFor({ timeout: 20000 });
  const savesBefore = await countSessionPuts(page);

  await input.fill(sent);
  await input.press("Enter");
  // While the load is pending the composer is busy: Stop shows.
  await expect(stopButton(page)).toBeVisible({ timeout: 5000 });
  await stopButton(page).click();
  // Stop settles the send at once: the composer is free before the load lands.
  await expect(stopButton(page)).toHaveCount(0, { timeout: 5000 });
  await expect.poll(() => countSessionPuts(page), { timeout: 30000 }).toBeGreaterThan(savesBefore);
  await page.context().close();

  // The stopped turn was never sent to the model, and the message is still
  // there after a reload.
  expect(streamPosts).toBe(0);
  const texts = await reloadAndRead(browser, viewport);
  expect(texts.filter((text) => text === sent)).toHaveLength(1);
}

/**
 * New chat clicked while the session load is still pending: the skeleton must
 * go away (the new chat replaces it) and a message can be sent straight away.
 */
async function runNewChatDuringLoad(browser: Browser, viewport: { width: number; height: number }): Promise<void> {
  const stamp = Date.now();
  const sent = `after new chat during load ${stamp}`;

  const page = await newPageWithAuth(browser, viewport);
  await openCopilot(page, { delayLoadMs: 3000 });
  const input = composer(page);
  await input.waitFor({ timeout: 20000 });

  // Start a fresh chat while the load is still pending.
  await newChatButton(page).click();
  // The skeleton must go away once the new chat lands.
  await expect(page.getByTestId("copilot-session-skeleton")).toHaveCount(0, { timeout: 15000 });
  await expect(sendButton(page)).toBeVisible({ timeout: 15000 });

  // A message can be sent right away and is saved in the fresh chat.
  const savesBefore = await countSessionPuts(page);
  await input.fill(sent);
  await input.press("Enter");
  await expect.poll(() => countSessionPuts(page), { timeout: 30000 }).toBeGreaterThan(savesBefore);
  await expect(stopButton(page)).toHaveCount(0, { timeout: 60000 });
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await page.context().close();

  const texts = await reloadAndRead(browser, viewport);
  expect(texts.filter((text) => text === sent)).toHaveLength(1);
}

test.describe("send during a pending load @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a message sent while the session loads survives a reload, once, in order", async ({ browser }) => {
    await runScenario(browser, { width: 1440, height: 900 });
  });

  test("two quick sends while the session loads make one turn and keep the first message only", async ({ browser }) => {
    await runTwoQuickSends(browser, { width: 1440, height: 900 });
  });

  test("a message sent during a delayed New chat lands in the fresh chat and survives a reload", async ({
    browser,
  }) => {
    await runSendDuringNewChat(browser, { width: 1440, height: 900 });
  });

  test("Stop during a delayed load settles the send without a model call, and the message stays", async ({
    browser,
  }) => {
    await runStopDuringLoad(browser, { width: 1440, height: 900 });
  });

  test("New chat clicked during a delayed load clears the skeleton and a message can be sent", async ({ browser }) => {
    await runNewChatDuringLoad(browser, { width: 1440, height: 900 });
  });
});

test.describe("send during a pending load @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("a message sent while the session loads survives a reload, once, in order", async ({ browser }) => {
    await runScenario(browser, { width: 390, height: 844 });
  });

  test("two quick sends while the session loads make one turn and keep the first message only", async ({ browser }) => {
    await runTwoQuickSends(browser, { width: 390, height: 844 });
  });

  test("a message sent during a delayed New chat lands in the fresh chat and survives a reload", async ({
    browser,
  }) => {
    await runSendDuringNewChat(browser, { width: 390, height: 844 });
  });

  test("Stop during a delayed load settles the send without a model call, and the message stays", async ({
    browser,
  }) => {
    await runStopDuringLoad(browser, { width: 390, height: 844 });
  });

  test("New chat clicked during a delayed load clears the skeleton and a message can be sent", async ({ browser }) => {
    await runNewChatDuringLoad(browser, { width: 390, height: 844 });
  });
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The Copilot in a comment thread (C7), against the REAL app (web + API + live
 * + DB + a worker on the `copilot` queue + the stub provider on :9099).
 *
 * A comment that names @copilot in a thread makes the Copilot reply inside
 * that thread as its own bot author: the reply row appears empty as the
 * thinking state, then fills with the answer, and a change the model proposes
 * is an approval card inside the thread (never an edit). One reply per mention.
 *
 * Prereqs: the API, web and live server are running, a worker consumes the
 * `copilot` queue, and `docs/qa/stub_provider.py` serves :9099 with a script
 * whose "mentioned you (@copilot)" entry answers with an `update_page` tool
 * call (see docs/qa/README.md). Sign-in is password auth.
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/copilot-thread-mention.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "03d851bd-3d80-4354-b2c5-b08639af52dc";
const PAGE_PATH = `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;
const COMMENTS_API = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;

const PARAGRAPH = "The Tenancy module owns who belongs to which workspace and what they may do.";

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

async function api(session: Session, method: string, suffix: string, body?: unknown): Promise<Response> {
  return fetch(`${COMMENTS_API}${suffix}`, {
    method,
    headers: {
      Cookie: session.cookie,
      "X-CSRFTOKEN": session.csrf,
      "Content-Type": "application/json",
      Origin: WEB,
      Referer: `${WEB}${PAGE_PATH}`,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function deleteThread(session: Session, threadId: string): Promise<void> {
  await api(session, "DELETE", `/comment-threads/${threadId}/`).catch(() => undefined);
}

async function openPage(
  browser: Browser,
  session: Session,
  viewport: { width: number; height: number }
): Promise<{ context: Awaited<ReturnType<Browser["newContext"]>>; page: Page }> {
  const context = await browser.newContext({ viewport });
  await context.addCookies([
    {
      name: "session-id",
      value: session.cookie.split(";")[0].slice("session-id=".length),
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  const page = await context.newPage();
  await page.goto(`${WEB}${PAGE_PATH}`, { waitUntil: "domcontentloaded" });
  await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  return { context, page };
}

const bubble = (page: Page, threadId: string) =>
  page.locator(`[data-testid="comment-gutter-bubble"][data-thread-id="${threadId}"]`);

/** Select a paragraph line, click Comment, type and press Enter: a range thread. */
async function createRangeThread(page: Page, comment: string): Promise<string> {
  const body = page.locator(".ProseMirror").nth(1);
  const paragraph = body.locator("p", { hasText: PARAGRAPH }).first();
  await paragraph.waitFor({ timeout: 20_000 });
  await paragraph.click();
  await page.keyboard.press("Home");
  await page.keyboard.press("Shift+End");
  const commentButton = page.getByTestId("editor-selection-comment");
  await expect(commentButton).toBeVisible({ timeout: 10_000 });
  await commentButton.click();
  const draft = page.getByTestId("comment-gutter-draft-card");
  await expect(draft).toBeVisible({ timeout: 15_000 });
  const threadId = await page
    .locator('[data-testid="comment-gutter-bubble"][data-draft="true"]')
    .getAttribute("data-thread-id");
  expect(threadId).toBeTruthy();
  await page.keyboard.type(comment, { delay: 10 });
  await page.keyboard.press("Enter");
  await expect(draft).toHaveCount(0, { timeout: 15_000 });
  await bubble(page, threadId as string).waitFor({ timeout: 15_000 });
  return threadId as string;
}

/** Type the mention in the card's reply composer and send it. */
async function sendMentionInCard(page: Page, threadId: string): Promise<void> {
  const composer = bubble(page, threadId).getByTestId("comment-gutter-card-composer").locator(".ProseMirror").first();
  await composer.click();
  await page.keyboard.type("@copilot can you check the Rollback section and suggest the change?", { delay: 15 });
  await page.keyboard.press("Enter");
}

/** Type the mention in the docked pane's reply composer and send it. */
async function sendMentionInPane(page: Page): Promise<void> {
  const composer = page.getByTestId("page-thread-panel-composer").locator(".ProseMirror").first();
  await composer.click();
  await page.keyboard.type("@copilot can you check the Rollback section and suggest the change?", { delay: 15 });
  await page.keyboard.press("Enter");
}

/** Wait for the bot's thinking row, then its reply and the approval card. */
async function expectReplyAndCard(page: Page, threadId: string): Promise<void> {
  const card = bubble(page, threadId);
  // The bot's empty reply row is the thinking state.
  await expect(card.getByTestId("page-thread-copilot-thinking")).toBeVisible({ timeout: 30_000 });
  // The reply fills in, and the proposed change is a card inside the thread.
  await expect(card.getByTestId("page-thread-copilot-thinking")).toHaveCount(0, { timeout: 60_000 });
  await expect(card.getByTestId("page-thread-comment").last()).toContainText("Rollback section", { timeout: 30_000 });
  const approval = card.getByTestId("thread-copilot-card");
  await expect(approval).toBeVisible({ timeout: 30_000 });
  await expect(approval.getByTestId("thread-copilot-card-status")).toHaveText("Waiting");
}

test.describe("copilot in a comment thread @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("a mention makes the Copilot reply in the thread and offer a change as a card", async ({ browser }) => {
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    let threadId: string | undefined;
    try {
      threadId = await createRangeThread(page, "Should the canary gate the release?");
      await sendMentionInCard(page, threadId);
      await expectReplyAndCard(page, threadId);

      // The reply is authored by the Copilot bot, not the person who mentioned it.
      const reply = bubble(page, threadId).getByTestId("page-thread-comment").last();
      await expect(reply).toContainText("Copilot");

      // Rejecting the card leaves the document alone (the page keeps its name).
      await bubble(page, threadId).getByTestId("thread-copilot-reject").click();
      await expect(bubble(page, threadId).getByTestId("thread-copilot-card-status")).toHaveText("Rejected", {
        timeout: 15_000,
      });
    } finally {
      if (threadId) await deleteThread(session, threadId);
      await context.close();
    }
  });
});

test.describe("copilot in a comment thread @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("a mention replies in the thread opened in the sheet", async ({ browser }) => {
    // Make the thread at desktop width, then open it on the phone.
    const desktop = await openPage(browser, session, { width: 1440, height: 900 });
    let threadId: string | undefined;
    try {
      threadId = await createRangeThread(desktop.page, "Phone mention thread");
      // Let the live server converge the mark so the phone sees the marker.
      await expect(
        desktop.page.locator(`.ProseMirror mark[data-comment-thread-id="${threadId}"]`).first()
      ).toBeAttached({ timeout: 20_000 });
    } finally {
      await desktop.context.close();
    }

    const { context, page } = await openPage(browser, session, { width: 390, height: 844 });
    try {
      // The phone opens the thread from its deep link (the same link the
      // notification and copy-link use), which opens the bottom sheet.
      await page.goto(`${WEB}${PAGE_PATH}?thread=${threadId}`, { waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      const sheet = page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]');
      await expect(sheet).toBeVisible({ timeout: 20_000 });
      await sendMentionInPane(page);
      await expect(sheet.getByTestId("page-thread-copilot-thinking")).toBeVisible({ timeout: 30_000 });
      await expect(sheet.getByTestId("page-thread-copilot-thinking")).toHaveCount(0, { timeout: 60_000 });
      await expect(sheet.getByTestId("thread-copilot-card")).toBeVisible({ timeout: 30_000 });
      await expect(sheet.getByTestId("thread-copilot-card-status")).toHaveText("Waiting");
    } finally {
      if (threadId) await deleteThread(session, threadId);
      await context.close();
    }
  });
});

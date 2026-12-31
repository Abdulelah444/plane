/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Comments: the per-thread unread dot on the MARGIN CARD, driven against the
 * real app (API :8000, web, live :3100) at 1440, on the seeded "Tenancy module"
 * page. The pane list row already carried this dot; this spec proves the card
 * header (collapsed and expanded) shows the same dot and that opening the
 * thread clears it on both the card and the pane row.
 *
 * A thread is created the way a reader does (select a line, Comment, type and
 * press Enter), marked unread from its "..." menu, then opened again by
 * clicking its card.
 *
 * Prereqs: the API (:8000), the web app and the live server (:3100) are running
 * and the QA seed exists (`seed_vault_local`, then `seed_selection_qa`).
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/comment-thread-unread.spec.ts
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

const PARAGRAPHS = {
  what: "The Tenancy module owns who belongs to which workspace and what they may do.",
  // A line on the seeded page that no other thread is anchored to, so its marker
  // stands alone at phone width (markers sharing a line are grouped behind one id).
  only: "It is the only module that knows the difference between an invitation",
} as const;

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
  await api(session, "DELETE", `/comment-threads/${threadId}/`);
}

/** Open the seeded page signed in at the given viewport. */
async function openPage(
  browser: Browser,
  session: Session,
  viewport: { width: number; height: number } = { width: 1440, height: 900 }
): Promise<{ context: Awaited<ReturnType<Browser["newContext"]>>; page: Page }> {
  const context = await browser.newContext({ viewport, permissions: ["clipboard-read", "clipboard-write"] });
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

/** Select a paragraph's line, click Comment, type and press Enter: a range thread. */
async function createRangeThread(page: Page, paragraphText: string, comment: string): Promise<string> {
  const body = page.locator(".ProseMirror").nth(1);
  const paragraph = body.locator("p", { hasText: paragraphText }).first();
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

test.describe("comment thread unread dot @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("a thread marked unread shows the dot on its card; opening it clears card and pane", async ({ browser }) => {
    const { context, page } = await openPage(browser, session);
    const created: string[] = [];
    try {
      const threadId = await createRangeThread(page, PARAGRAPHS.what, "Unread me");
      created.push(threadId);
      const card = bubble(page, threadId);
      await expect(card).toHaveAttribute("data-expanded", "true");

      // Mark unread from the card's "..." menu: the card collapses to its header,
      // now carrying the unread dot.
      await card.getByTestId("page-thread-menu").click();
      await page.getByRole("menuitem", { name: "Mark unread" }).click();
      await expect(card).toHaveAttribute("data-expanded", "false");
      await expect(card.getByTestId("page-thread-unread-dot")).toBeVisible({ timeout: 10_000 });

      // The pane lists the same thread with the same dot.
      await page.getByTestId("page-comments-toggle").click();
      const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
      await expect(row.getByTestId("page-thread-unread-dot")).toBeVisible({ timeout: 10_000 });
      await page.getByTestId("page-thread-panel-close").click();
      await expect(card.getByTestId("page-thread-unread-dot")).toBeVisible({ timeout: 10_000 });

      // Opening the thread (click its card) clears the dot on the card, once the
      // docked pane closes and the card returns.
      await card.click();
      await page.getByTestId("page-thread-panel-close").click();
      await expect(card.getByTestId("page-thread-unread-dot")).toHaveCount(0, { timeout: 10_000 });

      // And on the pane row too.
      await page.getByTestId("page-comments-toggle").click();
      await expect(row.getByTestId("page-thread-unread-dot")).toHaveCount(0, { timeout: 10_000 });
      await page.getByTestId("page-thread-panel-close").click();
    } finally {
      await Promise.all(created.map((id) => deleteThread(session, id).catch(() => undefined)));
      await context.close();
    }
  });
});

test.describe("comment thread unread dot @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("opening an unread thread still works at phone width", async ({ browser }) => {
    // Seed a thread via the API (the reactions spec's pattern): the ?thread= deep
    // link then opens it in the bottom sheet at any width.
    const threadId = crypto.randomUUID();
    const seeded = await api(session, "POST", "/comments/", {
      comment_html: "<p>Phone unread</p>",
      anchor: {
        thread_id: threadId,
        quoted_text: "It is the only module that knows the difference between an invitation",
        prefix: "",
        suffix: " that has been sent and a person who has actually joined.",
      },
    });
    expect(seeded.status, await seeded.text()).toBe(201);

    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
    });
    await context.addCookies([
      {
        name: "session-id",
        value: session.cookie.split(";")[0].slice("session-id=".length),
        domain: new URL(WEB).hostname,
        path: "/",
      },
    ]);
    const page = await context.newPage();
    const sheet = page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]');
    try {
      // Open it, mark it unread from the sheet's own menu; the sheet closes.
      await page.goto(`${WEB}${PAGE_PATH}?thread=${threadId}`, { waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      await expect(sheet).toBeVisible({ timeout: 15_000 });
      await expect(sheet.getByTestId("page-thread-comment").first()).toBeVisible({ timeout: 15_000 });
      await sheet.getByTestId("page-thread-menu").click();
      await page.getByRole("menuitem", { name: "Mark unread" }).click();
      await expect(sheet).toHaveCount(0, { timeout: 10_000 });

      // Leaving and reopening the thread (the ?thread= link a reader follows)
      // still opens it in the sheet.
      await page.goto(`${WEB}${PAGE_PATH}`, { waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(1500);
      await page.goto(`${WEB}${PAGE_PATH}?thread=${threadId}`, { waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      await expect(sheet).toBeVisible({ timeout: 15_000 });
      await expect(sheet.getByTestId("page-thread-comment").first()).toBeVisible({ timeout: 15_000 });
    } finally {
      await deleteThread(session, threadId).catch(() => undefined);
      await context.close();
    }
  });
});

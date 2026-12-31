/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * F3 — Comments: hover and click on a highlight. Driven against the REAL app
 * (API :8000, web, live :3100) at 1440 and 390, on the seeded "Tenancy module"
 * page:
 *
 *  1. hovering a highlight for 300 ms shows a popover with avatar, name, time,
 *     the first comment, the reply count and Reply + Resolve;
 *  2. clicking the highlight opens the thread (margin card / side panel);
 *  3. Reply in the popover turns it into a compact thread with a reply box;
 *  4. the popover stays inside the viewport.
 *
 * A thread is created the way a reader does — select a paragraph, click
 * Comment, type and press Enter — so the highlight is emitted into the live
 * document.
 *
 * Prereqs: the API (:8000), the web app and the live server (:3100) are running
 * and the QA seed exists. Sign-in is password auth (PLAPP_PASSWORD).
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/comment-hover-popover.spec.ts
 */

/* oxlint-disable no-await-in-loop -- one thread at a time, in document order */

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
  customer: "Customer admins use it to invite people and change their roles",
  difference: "It is the only module that knows the difference between an invitation",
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

async function addReply(session: Session, threadId: string, text: string): Promise<void> {
  const reply = await api(session, "POST", "/comments/", { comment_html: `<p>${text}</p>`, thread_id: threadId });
  expect(reply.status, await reply.text()).toBe(201);
}

async function commentsOf(session: Session, threadId: string): Promise<Array<{ id: string; thread_id: string }>> {
  const res = await api(session, "GET", "/comments/");
  const rows = (await res.json()) as Array<{ id: string; thread_id: string }>;
  return rows.filter((row) => row.thread_id === threadId);
}

async function deleteThread(session: Session, threadId: string): Promise<void> {
  await api(session, "DELETE", `/comment-threads/${threadId}/`);
}

async function openPage(
  browser: Browser,
  session: Session,
  viewport: { width: number; height: number } = { width: 1440, height: 900 }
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

test.describe("comment highlight hover popover @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("hovering a highlight shows the popover; Reply turns it into a compact thread", async ({ browser }) => {
    const { context, page } = await openPage(browser, session);
    const created: string[] = [];
    try {
      const threadId = await createRangeThread(page, PARAGRAPHS.what, "First note");
      created.push(threadId);
      await addReply(session, threadId, "Reply one");

      const mark = page.locator(`.ProseMirror mark[data-comment-thread-id="${threadId}"]`).first();
      await expect(mark).toBeAttached({ timeout: 20_000 });

      // Hover the highlight: the popover appears with the thread summary.
      await mark.hover();
      const popover = page.getByTestId("comment-hover-popover");
      await expect(popover).toBeVisible({ timeout: 5_000 });
      await expect(popover.getByTestId("comment-hover-header")).toContainText(/qa/i);
      await expect(popover.getByTestId("comment-hover-first-comment")).toContainText("First note");
      // One reply after the first comment → "1 reply".
      await expect(popover.getByTestId("comment-hover-reply-count")).toContainText("1 reply");
      await expect(popover.getByTestId("comment-hover-reply")).toBeVisible();
      await expect(popover.getByTestId("comment-hover-resolve")).toBeVisible();

      // The popover stays inside the viewport.
      const box = await popover.boundingBox();
      expect(box).not.toBeNull();
      expect(box!.x).toBeGreaterThanOrEqual(0);
      expect(box!.y).toBeGreaterThanOrEqual(0);
      expect(box!.x + box!.width).toBeLessThanOrEqual(1440);
      expect(box!.y + box!.height).toBeLessThanOrEqual(900);

      // Reply turns the popover into a compact thread with a reply box.
      await popover.getByTestId("comment-hover-reply").click();
      const replyBox = popover.getByTestId("comment-hover-reply-box");
      await expect(replyBox).toBeVisible();
      await replyBox.locator(".ProseMirror").click();
      await page.keyboard.type("From the popover", { delay: 10 });
      await replyBox.getByRole("button", { name: "Comment" }).click();
      // The reply lands on the thread: 3 comments (first + reply one + from the popover)
      // and the popover's reply count goes from 1 to 2.
      await expect.poll(async () => (await commentsOf(session, threadId)).length, { timeout: 15_000 }).toBe(3);
      await expect(popover.getByTestId("comment-hover-reply-count")).toContainText("2 replies", { timeout: 15_000 });
    } finally {
      await cleanupThreads(page, session, created);
      await context.close();
    }
  });

  test("clicking the highlight opens the thread in the side panel, and never closes it", async ({ browser }) => {
    const { context, page } = await openPage(browser, session);
    const created: string[] = [];
    try {
      const threadId = await createRangeThread(page, PARAGRAPHS.customer, "Click me");
      created.push(threadId);

      const mark = page.locator(`.ProseMirror mark[data-comment-thread-id="${threadId}"]`).first();
      await expect(mark).toBeAttached({ timeout: 20_000 });
      // Click near the left edge of the highlight, clear of the selection bar.
      await mark.click({ position: { x: 8, y: 10 } });
      // The thread opens in the docked panel with its first comment.
      const panel = page.locator('[data-testid="page-thread-panel"][data-variant="docked"]');
      await expect(panel).toBeVisible({ timeout: 10_000 });
      await expect(panel.getByTestId("page-thread-comment").first()).toContainText("Click me");

      // Clicking the highlight again (panel already open) keeps the panel open.
      await mark.click({ position: { x: 8, y: 10 } });
      await expect(panel).toBeVisible({ timeout: 5_000 });
    } finally {
      await cleanupThreads(page, session, created);
      await context.close();
    }
  });
});

test.describe("comment highlight hover popover @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("a tap on the highlight opens the thread in the sheet", async ({ browser }) => {
    const desktop = await openPage(browser, session);
    let threadId: string;
    try {
      threadId = await createRangeThread(desktop.page, PARAGRAPHS.difference, "Phone hover");
    } finally {
      await desktop.context.close();
    }

    const { context, page } = await openPage(browser, session, { width: 390, height: 844 });
    try {
      const marker = bubble(page, threadId);
      await expect(marker).toHaveAttribute("data-layout", "marker", { timeout: 20_000 });
      await marker.tap();
      const sheet = page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]');
      await expect(sheet).toBeVisible({ timeout: 10_000 });
      await expect(sheet.getByTestId("page-thread-comment").first()).toBeVisible();
    } finally {
      await context.close();
      await deleteThread(session, threadId);
    }
  });
});

async function cleanupThreads(page: Page, session: Session, ids: string[]): Promise<void> {
  // Close any open surface so the next step sees the page cleanly, then delete
  // the thread through the API (the UI delete path is blocked while the panel
  // hides the gutter). Each test anchors on its own paragraph, so a leftover
  // mark from an API delete never collides with the next test.
  const closePanel = page.getByTestId("page-thread-panel-close");
  if (await closePanel.isVisible().catch(() => false)) await closePanel.click().catch(() => undefined);
  await page
    .getByTestId("comment-hover-close")
    .click({ timeout: 500 })
    .catch(() => undefined);
  for (const id of ids) {
    await deleteThread(session, id).catch(() => undefined);
  }
}

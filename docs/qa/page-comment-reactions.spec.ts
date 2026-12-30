/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Emoji reactions on a page comment, driven against the REAL app (API, web,
 * live) at 1440 on the seeded "Tenancy module" page:
 *
 *  1. add a reaction to a page comment through the picker; it shows on the
 *     comment row with the current user's reacted state;
 *  2. reload the page: the reaction is still there;
 *  3. click the reaction again: it is removed.
 *
 * A thread is seeded through the API on the paragraph used for the anchor, then
 * opened in the docked comment pane.
 *
 * Prereqs: the API, the web app and the live server are running and the QA
 * seed exists (`seed_vault_local`). Sign-in is password auth
 * (`PLAPP_PASSWORD`); the page and project default to the seeded QA ones and
 * can be overridden with PLAPP_PROJECT_ID / PLAPP_PAGE_ID.
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/page-comment-reactions.spec.ts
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

/** The paragraph the seeded thread is anchored to. */
const ANCHOR = {
  quoted_text: "The Tenancy module owns who belongs to which workspace",
  prefix: "",
  suffix: " and what they may do.",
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

/** Seed a range thread on the page and return its thread id and comment id. */
async function seedThread(session: Session): Promise<{ threadId: string; commentId: string }> {
  const threadId = crypto.randomUUID();
  const res = await api(session, "POST", "/comments/", {
    comment_html: "<p>Reaction target</p>",
    anchor: { thread_id: threadId, ...ANCHOR },
  });
  if (res.status !== 201) throw new Error(`Thread seed failed (HTTP ${res.status}): ${await res.text()}`);
  const comment = (await res.json()) as { id: string };
  return { threadId, commentId: comment.id };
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

/** Open the docked comment pane and a thread's detail in it. */
async function openThreadDetail(page: Page, threadId: string): Promise<void> {
  const toggle = page.getByTestId("page-comments-toggle").first();
  await expect(toggle).toBeVisible({ timeout: 20_000 });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") {
    await toggle.click();
  }
  const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
  await row.waitFor({ timeout: 20_000 });
  await row.click();
  await expect(page.locator('[data-testid="page-thread-panel"][data-variant="docked"]')).toBeVisible({
    timeout: 10_000,
  });
  await page.waitForTimeout(500);
}

test.describe("page comment reactions @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("add a reaction to a page comment, it shows and survives reload, then remove it", async ({ browser }) => {
    const { threadId, commentId } = await seedThread(session);
    const { context, page } = await openPage(browser, session);
    try {
      await openThreadDetail(page, threadId);
      const reactions = page.locator(`[data-testid="page-comment-reactions"][data-comment-id="${commentId}"]`);
      await expect(reactions).toBeVisible({ timeout: 15_000 });
      await expect(reactions.locator("button[aria-pressed]")).toHaveCount(0);

      // Add a 👍 reaction through the picker: search for it, then pick the result.
      await reactions.getByRole("button", { name: "Add reaction" }).click();
      const search = page.locator('[data-slot="emoji-picker-search-wrapper"] input');
      await search.waitFor({ timeout: 20_000 });
      await search.fill("thumbs up");
      const thumbsUp = page.locator('[data-slot="emoji-picker-list-emoji"]:visible', { hasText: "👍" }).first();
      await thumbsUp.waitFor({ timeout: 20_000 });
      await thumbsUp.click();

      const reacted = reactions.locator('button[aria-pressed="true"]');
      await expect(reacted).toHaveCount(1, { timeout: 10_000 });
      await expect(reacted).toContainText("👍");
      await expect(reacted).toContainText("1");

      // Reload: the reaction is read back from the server and still shows.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      await openThreadDetail(page, threadId);
      const afterReload = page.locator(`[data-testid="page-comment-reactions"][data-comment-id="${commentId}"]`);
      const persisted = afterReload.locator('button[aria-pressed="true"]');
      await expect(persisted).toHaveCount(1, { timeout: 15_000 });
      await expect(persisted).toContainText("👍");

      // Click the reaction again: it is removed.
      await persisted.click();
      await expect(afterReload.locator("button[aria-pressed]")).toHaveCount(0, { timeout: 10_000 });
    } finally {
      await deleteThread(session, threadId).catch(() => undefined);
      await context.close();
    }
  });
});

test.describe("page comment reactions @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("the reaction row works in the mobile thread sheet", async ({ browser }) => {
    const { threadId, commentId } = await seedThread(session);
    const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
    await context.addCookies([
      {
        name: "session-id",
        value: session.cookie.split(";")[0].slice("session-id=".length),
        domain: new URL(WEB).hostname,
        path: "/",
      },
    ]);
    const page = await context.newPage();
    try {
      // The ?thread= deep link opens the thread in the bottom sheet at any width.
      await page.goto(`${WEB}${PAGE_PATH}?thread=${threadId}`, { waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      await expect(page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]')).toBeVisible({
        timeout: 15_000,
      });

      const reactions = page.locator(`[data-testid="page-comment-reactions"][data-comment-id="${commentId}"]`);
      await expect(reactions).toBeVisible({ timeout: 15_000 });
      await reactions.getByRole("button", { name: "Add reaction" }).click();
      const search = page.locator('[data-slot="emoji-picker-search-wrapper"] input');
      await search.waitFor({ timeout: 20_000 });
      await search.fill("thumbs up");
      const thumbsUp = page.locator('[data-slot="emoji-picker-list-emoji"]:visible', { hasText: "👍" }).first();
      await thumbsUp.waitFor({ timeout: 20_000 });
      await thumbsUp.click();

      const reacted = reactions.locator('button[aria-pressed="true"]');
      await expect(reacted).toHaveCount(1, { timeout: 10_000 });
      await expect(reacted).toContainText("👍");
      await reacted.click();
      await expect(reactions.locator("button[aria-pressed]")).toHaveCount(0, { timeout: 10_000 });
    } finally {
      await deleteThread(session, threadId).catch(() => undefined);
      await context.close();
    }
  });
});

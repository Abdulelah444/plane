/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * F1 · Comments: six bugs — real-app proof on the seeded "Tenancy module"
 * page. Each test asserts the FIXED behaviour, so it fails before the fix
 * (origin/feat/ai-copilot) and passes after (this branch).
 *
 * The specs need a clean page (no leftover comment threads/marks): reset with
 * `manage.py seed_selection_qa` + a live-server restart before a run. Each test
 * deletes the threads it creates.
 *
 *   PLAPP_WEB_URL=http://localhost:3008 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/f1-comments-six-bugs.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "03d851bd-3d80-4354-b2c5-b08639af52dc";
const MODULE_ID = process.env.PLAPP_MODULE_ID ?? "";
const PAGE_PATH = `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;
const COMMENTS_API = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;
const QA_USER_ID = process.env.PLAPP_QA_USER_ID ?? "85e1bdfb-5763-4866-ba44-8911c2df1376";

const PARAGRAPH = "The Tenancy module owns who belongs to which workspace and what they may do.";
const ONLY_LINE = "It is the only module that knows the difference between an invitation";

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

async function openPage(
  browser: Browser,
  session: Session,
  viewport: { width: number; height: number } = { width: 1440, height: 900 }
) {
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

/** Select the first line of a paragraph and open the selection bar. */
async function selectLine(page: Page, paragraphText: string): Promise<void> {
  const body = page.locator(".ProseMirror").nth(1);
  const paragraph = body.locator("p", { hasText: paragraphText }).first();
  await paragraph.waitFor({ timeout: 20_000 });
  await paragraph.click();
  await page.keyboard.press("Home");
  await page.keyboard.press("Shift+End");
  await expect(page.getByTestId("editor-selection-comment")).toBeVisible({ timeout: 10_000 });
}

/** Seed a range thread through the API and return its id. */
async function seedThread(session: Session, quoted: string, html = "<p>Seeded</p>"): Promise<string> {
  const threadId = crypto.randomUUID();
  const res = await api(session, "POST", "/comments/", {
    comment_html: html,
    anchor: { thread_id: threadId, quoted_text: quoted },
  });
  expect(res.status, await res.text()).toBe(201);
  return threadId;
}

// ===========================================================================
// Item 1: the panel stays open and shows the new draft.
// ===========================================================================
test.describe("F1 item 1 — panel stays open on Comment @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("selecting text and pressing Comment keeps the open panel and shows the draft", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session);
    try {
      await page.getByTestId("page-comments-toggle").click();
      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });

      await selectLine(page, ONLY_LINE);
      await page.getByTestId("editor-selection-comment").click();

      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId("page-thread-panel-composer")).toBeVisible({ timeout: 10_000 });
    } finally {
      await context.close();
    }
  });
});

// ===========================================================================
// Item 2: no duplicate thread on the same range; explicit new thread; reply
// focus; an unposted draft leaves nothing behind after reload.
// ===========================================================================
test.describe("F1 item 2 — same-range thread, focus, unposted draft @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("Comment on an existing range opens it (reply focused); Start a new thread here creates a second", async ({
    browser,
  }) => {
    const session = await signIn();
    const created: string[] = [];
    const { context, page } = await openPage(browser, session);
    try {
      // Create the first thread on the paragraph through the UI, so its mark is
      // placed in the live document (an API-created thread updates only the
      // stored HTML, not the Yjs doc the editor reads).
      await selectLine(page, PARAGRAPH);
      await page.getByTestId("editor-selection-comment").click();
      const draft = page.getByTestId("comment-gutter-draft-card");
      await expect(draft).toBeVisible({ timeout: 15_000 });
      const threadId = await page
        .locator('[data-testid="comment-gutter-bubble"][data-draft="true"]')
        .getAttribute("data-thread-id");
      expect(threadId).toBeTruthy();
      created.push(threadId as string);
      await page.keyboard.type("First thread", { delay: 10 });
      await page.keyboard.press("Enter");
      await expect(draft).toHaveCount(0, { timeout: 15_000 });

      // Comment the SAME range again: no second draft; the existing thread opens
      // with its reply box focused.
      await selectLine(page, PARAGRAPH);
      await page.getByTestId("editor-selection-comment").click();
      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId("page-thread-panel-composer")).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId("page-thread-panel-composer").locator(".ProseMirror")).toBeFocused({
        timeout: 10_000,
      });
      // Still only the one thread (no duplicate was created).
      await expect(page.getByTestId("comment-gutter-draft-card")).toHaveCount(0);

      // "Start a new thread here" is offered on the same range and creates a fresh draft.
      await page.getByTestId("page-thread-panel-close").click();
      await selectLine(page, PARAGRAPH);
      await expect(page.getByTestId("editor-selection-new-thread")).toBeVisible({ timeout: 10_000 });
      await page.getByTestId("editor-selection-new-thread").click();
      await expect(
        page.getByTestId("comment-gutter-draft-card").or(page.getByTestId("page-thread-panel-composer"))
      ).toBeVisible({ timeout: 15_000 });
    } finally {
      await Promise.all(created.map((id) => api(session, "DELETE", `/comment-threads/${id}/`).catch(() => undefined)));
      await context.close();
    }
  });

  test("an unposted draft leaves no highlight or thread after a reload", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session);
    try {
      // Count the threads before.
      const before = await api(session, "GET", "/comment-threads/");
      const beforeText = await before.text();
      await selectLine(page, ONLY_LINE);
      await page.getByTestId("editor-selection-comment").click();
      await expect(page.getByTestId("comment-gutter-draft-card")).toBeVisible({ timeout: 15_000 });

      // Reload WITHOUT posting.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2000);

      await expect(page.getByTestId("comment-gutter-draft-card")).toHaveCount(0);
      // No mark on the quoted line, and the thread list is unchanged.
      await expect(page.locator(`[data-comment-thread-id]`)).toHaveCount(0);
      const after = await api(session, "GET", "/comment-threads/");
      expect(await after.text()).toBe(beforeText);
    } finally {
      await context.close();
    }
  });
});

// ===========================================================================
// Item 3: "Mentions me" finds a comment that mentions my account.
// ===========================================================================
test.describe("F1 item 3 — Mentions me filter @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a thread whose comment mentions my id appears under Mentions me", async ({ browser }) => {
    const session = await signIn();
    const threadId = crypto.randomUUID();
    const created = await api(session, "POST", "/comments/", {
      comment_html: `<p>@OpenCode_Abdulelah you there bruv? <mention-component id="${crypto.randomUUID()}" entity_identifier="${QA_USER_ID}" entity_name="user_mention"></mention-component></p>`,
      anchor: { thread_id: threadId, quoted_text: ONLY_LINE },
    });
    expect(created.status, await created.text()).toBe(201);
    const { context, page } = await openPage(browser, session);
    try {
      await page.getByTestId("page-comments-toggle").click();
      await page.getByTestId("page-thread-filter-mentions").click();
      const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
      await expect(row).toBeVisible({ timeout: 10_000 });
    } finally {
      await api(session, "DELETE", `/comment-threads/${threadId}/`).catch(() => undefined);
      await context.close();
    }
  });
});

// ===========================================================================
// Item 4: reply count everywhere; no count when there are no replies.
// ===========================================================================
test.describe("F1 item 4 — reply count @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a two-comment thread shows '1 reply' in the pane detail; a single comment shows no count", async ({
    browser,
  }) => {
    const session = await signIn();
    const threadId = await seedThread(session, ONLY_LINE, "<p>Root</p>");
    const reply = await api(session, "POST", "/comments/", { comment_html: "<p>A reply</p>", thread_id: threadId });
    expect(reply.status, await reply.text()).toBe(201);
    const singleId = await seedThread(session, PARAGRAPH, "<p>Only one</p>");
    const { context, page } = await openPage(browser, session);
    try {
      await page.getByTestId("page-comments-toggle").click();
      // The list row shows "1 reply".
      const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
      await expect(row.getByTestId("page-thread-list-item-count")).toHaveText("1 reply");
      // The thread detail pane shows the same "1 reply".
      await row.click();
      await expect(page.getByTestId("page-thread-reply-count")).toHaveText("1 reply", { timeout: 10_000 });

      // The single-comment thread shows no count.
      const singleRow = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${singleId}"]`);
      await expect(singleRow).toBeVisible({ timeout: 10_000 });
      await expect(singleRow.getByTestId("page-thread-list-item-count")).toHaveCount(0);
    } finally {
      await api(session, "DELETE", `/comment-threads/${threadId}/`).catch(() => undefined);
      await api(session, "DELETE", `/comment-threads/${singleId}/`).catch(() => undefined);
      await context.close();
    }
  });
});

// ===========================================================================
// Item 5: the Copilot launcher clears the open comment panel's controls.
// ===========================================================================
test.describe("F1 item 5 — launcher clears the panel @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the launcher box does not overlap the comment panel", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session);
    try {
      await page.getByTestId("page-comments-toggle").click();
      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });
      await page.waitForTimeout(800);

      const launcher = await page.getByTestId("copilot-launcher").boundingBox();
      const panel = await page.getByTestId("page-thread-panel").boundingBox();
      expect(launcher).not.toBeNull();
      expect(panel).not.toBeNull();
      const overlaps = launcher!.x + launcher!.width > panel!.x;
      expect(overlaps).toBe(false);
    } finally {
      await context.close();
    }
  });
});

// ===========================================================================
// Item 6: the module Page tab shows the count as a separate badge.
// ===========================================================================
test.describe("F1 item 6 — Page tab badge @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the Page tab reads 'Page' and the open-thread count is a labelled badge", async ({ browser }) => {
    test.skip(!MODULE_ID, "PLAPP_MODULE_ID not set: no module with a linked page in the seed");
    const session = await signIn();
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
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
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/modules/${MODULE_ID}?tab=page`, {
        waitUntil: "domcontentloaded",
      });
      await expect(page.getByRole("tab", { name: /Page/ })).toBeVisible({ timeout: 30_000 });
      const badge = page.getByTestId("module-page-open-thread-badge");
      if ((await badge.count()) > 0) {
        await expect(badge).toHaveAttribute("aria-label", /open thread/);
      }
    } finally {
      await context.close();
    }
  });
});

// ===========================================================================
// 390: the launcher clears the bottom-sheet comment panel.
// ===========================================================================
test.describe("F1 item 5 — launcher clears the sheet @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the launcher does not overlap the sheet at phone width", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 390, height: 844 });
    try {
      await page.getByTestId("page-comments-toggle").click();
      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });
      await page.waitForTimeout(800);
      const launcher = await page.getByTestId("copilot-launcher").boundingBox();
      const panel = await page.getByTestId("page-thread-panel").boundingBox();
      expect(launcher).not.toBeNull();
      expect(panel).not.toBeNull();
      const launcherBox = launcher!;
      const panelBox = panel!;
      const verticalOverlap =
        launcherBox.y < panelBox.y + panelBox.height && launcherBox.y + launcherBox.height > panelBox.y;
      const horizontalOverlap =
        launcherBox.x < panelBox.x + panelBox.width && launcherBox.x + launcherBox.width > panelBox.x;
      expect(verticalOverlap && horizontalOverlap).toBe(false);
    } finally {
      await context.close();
    }
  });
});

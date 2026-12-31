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

/** A page of this test's own (its own body, so no other run's marks can leak in). */
const OWN_PAGE_HTML =
  "<h1>F1 own page</h1>" +
  "<p>The Tenancy module owns who belongs to which workspace and what they may do.</p>" +
  "<p>It is the only module that knows the difference between an invitation that has been sent and a person who has actually joined.</p>" +
  "<p>The release train leaves at noon. The release train leaves at noon.</p>";

async function createOwnPage(session: Session, name: string): Promise<{ id: string; path: string }> {
  const res = await fetch(`${PROJECT_API}/pages/`, {
    method: "POST",
    headers: {
      Cookie: session.cookie,
      "X-CSRFTOKEN": session.csrf,
      "Content-Type": "application/json",
      Origin: WEB,
      Referer: `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/`,
    },
    body: JSON.stringify({ name, description_html: OWN_PAGE_HTML }),
  });
  const text = await res.text();
  expect(res.status, text).toBe(201);
  const id = (JSON.parse(text) as { id: string }).id;
  return { id, path: `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${id}` };
}

async function deleteOwnPage(session: Session, pageId: string): Promise<void> {
  await fetch(`${PROJECT_API}/pages/${pageId}/`, {
    method: "DELETE",
    headers: {
      Cookie: session.cookie,
      "X-CSRFTOKEN": session.csrf,
      Origin: WEB,
      Referer: `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/`,
    },
  }).catch(() => undefined);
}

/**
 * Select exactly `needle`'s first occurrence in the page body with a DOM Range (no
 * soft-wrap keyboard guesswork), then open the selection bar.
 */
async function selectExactWords(page: Page, needle: string): Promise<string> {
  const body = page.locator(".ProseMirror").nth(1);
  await body.waitFor({ timeout: 20_000 });
  const selected = await body.evaluate((element, text) => {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let node: Node | null = walker.nextNode();
    while (node) {
      const value = node.textContent ?? "";
      const at = value.indexOf(text);
      if (at >= 0) {
        const range = document.createRange();
        range.setStart(node, at);
        range.setEnd(node, at + text.length);
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
        return selection?.toString() ?? "";
      }
      node = walker.nextNode();
    }
    return "";
  }, needle);
  expect(selected).toBe(needle);
  await body.dispatchEvent("mouseup");
  await expect(page.getByTestId("editor-selection-comment")).toBeVisible({ timeout: 10_000 });
  return selected;
}

/** Open the OWN page at `pagePath` for a session and wait for the body editor. */
async function openOwnPage(browser: Browser, session: Session, pagePath: string) {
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
  await page.goto(`${WEB}${pagePath}`, { waitUntil: "domcontentloaded" });
  await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  return { context, page };
}

const PROJECT_API = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}`;
const QA_USER_ID = process.env.PLAPP_QA_USER_ID ?? "85e1bdfb-5763-4866-ba44-8911c2df1376";

const PARAGRAPH = "The Tenancy module owns who belongs to which workspace and what they may do.";
const ONLY_LINE = "It is the only module that knows the difference between an invitation";

type Session = { cookie: string; csrf: string };

async function signIn(email = EMAIL, password = PASSWORD): Promise<Session> {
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
    body: new URLSearchParams({ email, password }),
    redirect: "manual",
  });
  const list = (res.headers.getSetCookie?.() ?? []).map((c) => c.split(";")[0]);
  const session = list.find((c) => c.startsWith("session-id="));
  const csrf = list.find((c) => c.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${session}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

/** Project-scoped API (modules, and the pages/modules the specs create). */
async function projectApi(session: Session, method: string, suffix: string, body?: unknown): Promise<Response> {
  return fetch(`${PROJECT_API}${suffix}`, {
    method,
    headers: {
      Cookie: session.cookie,
      "X-CSRFTOKEN": session.csrf,
      "Content-Type": "application/json",
      Origin: WEB,
      Referer: `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/`,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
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

/** Comments API for one own page (same shape as `api`, for a page the test created). */
function apiForPage(session: Session, pageId: string, pagePath: string) {
  const base = `${PROJECT_API}/pages/${pageId}`;
  return (method: string, suffix: string, body?: unknown): Promise<Response> =>
    fetch(`${base}${suffix}`, {
      method,
      headers: {
        Cookie: session.cookie,
        "X-CSRFTOKEN": session.csrf,
        "Content-Type": "application/json",
        Origin: WEB,
        Referer: `${WEB}${pagePath}`,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
}

// ===========================================================================
// Item 1: the panel stays open and shows the new draft.
// ===========================================================================
test.describe("F1 item 1 — panel stays open on Comment @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("selecting text and pressing Comment keeps the open panel and shows the draft", async ({ browser }) => {
    const session = await signIn();
    const own = await createOwnPage(session, `F1 item 1 ${Date.now()}`);
    const { context, page } = await openOwnPage(browser, session, own.path);
    try {
      await page.getByTestId("page-comments-toggle").click();
      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });

      await selectLine(page, ONLY_LINE);
      await page.getByTestId("editor-selection-comment").click();

      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId("page-thread-panel-composer")).toBeVisible({ timeout: 10_000 });
    } finally {
      await context.close();
      await deleteOwnPage(session, own.id);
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
    const own = await createOwnPage(session, `F1 item 2a ${Date.now()}`);
    const ownApi = apiForPage(session, own.id, own.path);
    const { context, page } = await openOwnPage(browser, session, own.path);
    try {
      // Create the first thread on the paragraph through the UI, so its mark is
      // placed in the live document.
      await selectExactWords(page, PARAGRAPH);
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
      await selectExactWords(page, PARAGRAPH);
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
      await selectExactWords(page, PARAGRAPH);
      await expect(page.getByTestId("editor-selection-new-thread")).toBeVisible({ timeout: 10_000 });
      await page.getByTestId("editor-selection-new-thread").click();
      await expect(
        page.getByTestId("comment-gutter-draft-card").or(page.getByTestId("page-thread-panel-composer"))
      ).toBeVisible({ timeout: 15_000 });
    } finally {
      await Promise.all(created.map((id) => ownApi("DELETE", `/comment-threads/${id}/`).catch(() => undefined)));
      await context.close();
      await deleteOwnPage(session, own.id);
    }
  });

  test("an unposted draft leaves no highlight or thread after a reload", async ({ browser }) => {
    const session = await signIn();
    const own = await createOwnPage(session, `F1 item 2b ${Date.now()}`);
    const ownApi = apiForPage(session, own.id, own.path);
    const { context, page } = await openOwnPage(browser, session, own.path);
    try {
      // Count the threads before (the comments list is the page's thread list).
      const threadIds = async (): Promise<string[]> => {
        const res = await ownApi("GET", "/comments/");
        const body = (await res.json()) as Array<{ thread_id?: string; id?: string }>;
        return [...new Set(body.map((row) => row.thread_id ?? row.id ?? "").filter(Boolean))].toSorted();
      };
      const before = await threadIds();
      await selectExactWords(page, ONLY_LINE);
      await page.getByTestId("editor-selection-comment").click();
      await expect(page.getByTestId("comment-gutter-draft-card")).toBeVisible({ timeout: 15_000 });

      // Reload WITHOUT posting.
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2000);

      await expect(page.getByTestId("comment-gutter-draft-card")).toHaveCount(0);
      // No mark on the line the draft covered, and the thread list is unchanged.
      const quotedLine = page.locator(".ProseMirror").nth(1).locator("p", { hasText: ONLY_LINE }).first();
      await expect(quotedLine.locator("[data-comment-thread-id]")).toHaveCount(0);
      expect(await threadIds()).toEqual(before);
    } finally {
      await context.close();
      await deleteOwnPage(session, own.id);
    }
  });
});

// ===========================================================================
// B1 (requirement a): opening a page with a slow or failed comments fetch
// never removes a posted thread's highlight from the shared document.
// ===========================================================================
test.describe("F1 B1 — highlights survive delayed/failed comments fetch @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a delayed then failed comments request keeps highlights, including after a reload", async ({ browser }) => {
    const session = await signIn();
    const own = await createOwnPage(session, `F1 B1 ${Date.now()}`);
    let threadId = "";
    try {
      // A posted thread seeded on this test's own page (the mark goes into the
      // stored body and the live document when the page loads).
      const ownApi = `${PROJECT_API}/pages/${own.id}`;
      const seeded = await fetch(`${ownApi}/comments/`, {
        method: "POST",
        headers: {
          Cookie: session.cookie,
          "X-CSRFTOKEN": session.csrf,
          "Content-Type": "application/json",
          Origin: WEB,
          Referer: `${WEB}${own.path}`,
        },
        body: JSON.stringify({
          comment_html: "<p>Keep my highlight</p>",
          anchor: { thread_id: crypto.randomUUID(), quoted_text: ONLY_LINE },
        }),
      });
      const seededText = await seeded.text();
      expect(seeded.status, seededText).toBe(201);
      threadId = (JSON.parse(seededText) as { thread_id: string }).thread_id;

      // Warm load with comments working, so the mark is in the live document.
      const { context: warm, page: warmPage } = await openOwnPage(browser, session, own.path);
      await expect(
        warmPage.locator(".ProseMirror").nth(1).locator(`mark[data-comment-thread-id="${threadId}"]`)
      ).toBeVisible({ timeout: 20_000 });
      await warm.close();

      // (1) Delayed comments request: the highlight is there before and after the response.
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
      await page.route("**/comments/?", async (route) => {
        if (route.request().method() === "GET") await page.waitForTimeout(4000);
        await route.continue();
      });
      await page.goto(`${WEB}${own.path}`, { waitUntil: "domcontentloaded" });
      const editor = page.locator(".ProseMirror").nth(1);
      await editor.waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      const markOnLoad = editor.locator(`mark[data-comment-thread-id="${threadId}"]`);
      await expect(markOnLoad).toBeVisible({ timeout: 20_000 });
      await page.waitForTimeout(3000);
      await expect(markOnLoad).toBeVisible({ timeout: 10_000 });
      await context.close();

      // (2) Failed comments request: the highlight remains after the 500 too.
      const failContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      await failContext.addCookies([
        {
          name: "session-id",
          value: session.cookie.split(";")[0].slice("session-id=".length),
          domain: new URL(WEB).hostname,
          path: "/",
        },
      ]);
      const failPage = await failContext.newPage();
      await failPage.route("**/comments/?", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({ status: 500, body: "boom" });
          return;
        }
        await route.continue();
      });
      await failPage.goto(`${WEB}${own.path}`, { waitUntil: "domcontentloaded" });
      const failEditor = failPage.locator(".ProseMirror").nth(1);
      await failEditor.waitFor({ timeout: 60_000 });
      await failPage.waitForTimeout(3500);
      await expect(failEditor.locator(`mark[data-comment-thread-id="${threadId}"]`)).toBeVisible({ timeout: 10_000 });
      await failContext.close();

      // (3) Reload with comments working again: the highlight is still there.
      const okContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      await okContext.addCookies([
        {
          name: "session-id",
          value: session.cookie.split(";")[0].slice("session-id=".length),
          domain: new URL(WEB).hostname,
          path: "/",
        },
      ]);
      const okPage = await okContext.newPage();
      await okPage.goto(`${WEB}${own.path}`, { waitUntil: "domcontentloaded" });
      const okEditor = okPage.locator(".ProseMirror").nth(1);
      await okEditor.waitFor({ timeout: 60_000 });
      await okPage.waitForTimeout(3000);
      await expect(okEditor.locator(`mark[data-comment-thread-id="${threadId}"]`)).toBeVisible({ timeout: 15_000 });
      await okContext.close();
    } finally {
      await deleteOwnPage(session, own.id);
    }
  });
});

// ===========================================================================
// B2 (requirement b): two users on the same page; one has an open draft and
// the other edits; the draft stays on its words and posts there.
// ===========================================================================
test.describe("F1 B2 — two users: a draft survives the other person's typing @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("one user's open draft stays on its words after another user edits before it, and posts there", async ({
    browser,
  }) => {
    const session = await signIn();
    const second = await signIn("f1-second@example.com", "QaPass123!");
    const own = await createOwnPage(session, `F1 B2 ${Date.now()}`);
    const { context: contextA, page: pageA } = await openOwnPage(browser, session, own.path);
    const contextB = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await contextB.addCookies([
      {
        name: "session-id",
        value: second.cookie.split(";")[0].slice("session-id=".length),
        domain: new URL(WEB).hostname,
        path: "/",
      },
    ]);
    const pageB = await contextB.newPage();
    let threadId = "";
    try {
      await pageB.goto(`${WEB}${own.path}`, { waitUntil: "domcontentloaded" });
      await pageB.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await pageB.waitForTimeout(2500);

      // A selects exactly ONLY_LINE and has an open draft (not posted).
      await selectExactWords(pageA, ONLY_LINE);
      await pageA.getByTestId("editor-selection-comment").click();
      await expect(pageA.getByTestId("comment-gutter-draft-card")).toBeVisible({ timeout: 15_000 });
      threadId = (await pageA
        .locator('[data-testid="comment-gutter-bubble"][data-draft="true"]')
        .getAttribute("data-thread-id")) as string;
      expect(threadId).toBeTruthy();
      // Before B types: the draft must already cover the selected words.
      const draftTextBefore = await pageA.evaluate(
        () => document.querySelector(".comment-thread-draft")?.textContent ?? ""
      );
      expect(draftTextBefore).toBe(ONLY_LINE);

      // B types at the very start of the page (an edit BEFORE A's draft).
      const editorB = pageB.locator(".ProseMirror").nth(1);
      const heading = editorB.locator("h1").first();
      await heading.click();
      await pageB.keyboard.press("Home");
      await pageB.keyboard.type("TWOUSER ", { delay: 15 });
      await expect(editorB.locator("h1").first()).toContainText("TWOUSER", { timeout: 15_000 });
      // A receives B's edit; the draft is still there, on the same words.
      await expect(pageA.locator(".ProseMirror").nth(1).locator("h1").first()).toContainText("TWOUSER", {
        timeout: 20_000,
      });
      await expect(pageA.getByTestId("comment-gutter-draft-card")).toBeVisible({ timeout: 15_000 });
      const draftTextAfter = await pageA.evaluate(
        () => document.querySelector(".comment-thread-draft")?.textContent ?? ""
      );
      expect(draftTextAfter).toBe(ONLY_LINE);

      // A posts: the mark lands on its words (the draft's range), not somewhere else.
      // The draft card's composer is auto-focused when the draft is created (and
      // stays the focused element), so typing goes into the draft, not the body.
      const draftComposer = pageA.getByTestId("comment-gutter-draft-card").locator(".ProseMirror");
      await expect(draftComposer).toBeFocused({ timeout: 10_000 });
      await pageA.keyboard.type("Two-user draft comment", { delay: 10 });
      await pageA.keyboard.press("Enter");
      await expect(pageA.getByTestId("comment-gutter-draft-card")).toHaveCount(0, { timeout: 15_000 });
      await pageA.waitForTimeout(2500);

      // The posted mark in A's document covers the draft's words on the edited document.
      const markedText = await pageA.evaluate((id) => {
        const marks = Array.from(document.querySelectorAll(`.ProseMirror mark[data-comment-thread-id="${id}"]`));
        return marks.map((m) => (m.textContent ?? "").trim());
      }, threadId);
      expect(markedText.join(" ")).toContain(ONLY_LINE);

      // And B sees the posted highlight (synced through the shared document).
      await expect(pageB.locator(`.ProseMirror mark[data-comment-thread-id="${threadId}"]`).first()).toBeVisible({
        timeout: 20_000,
      });
    } finally {
      await contextA.close();
      await contextB.close();
      await deleteOwnPage(session, own.id);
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
    const own = await createOwnPage(session, `F1 item 3 ${Date.now()}`);
    const ownApi = apiForPage(session, own.id, own.path);
    const threadId = crypto.randomUUID();
    const created = await ownApi("POST", "/comments/", {
      comment_html: `<p>@OpenCode_Abdulelah you there bruv? <mention-component id="${crypto.randomUUID()}" entity_identifier="${QA_USER_ID}" entity_name="user_mention"></mention-component></p>`,
      anchor: { thread_id: threadId, quoted_text: ONLY_LINE },
    });
    expect(created.status, await created.text()).toBe(201);
    const { context, page } = await openOwnPage(browser, session, own.path);
    try {
      await page.getByTestId("page-comments-toggle").click();
      await page.getByTestId("page-thread-filter-mentions").click();
      const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
      await expect(row).toBeVisible({ timeout: 10_000 });
    } finally {
      await ownApi("DELETE", `/comment-threads/${threadId}/`).catch(() => undefined);
      await context.close();
      await deleteOwnPage(session, own.id);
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
    const own = await createOwnPage(session, `F1 item 4 ${Date.now()}`);
    const ownApi = apiForPage(session, own.id, own.path);
    const threadId = crypto.randomUUID();
    const createdRoot = await ownApi("POST", "/comments/", {
      comment_html: "<p>Root</p>",
      anchor: { thread_id: threadId, quoted_text: ONLY_LINE },
    });
    expect(createdRoot.status, await createdRoot.text()).toBe(201);
    const reply = await ownApi("POST", "/comments/", { comment_html: "<p>A reply</p>", thread_id: threadId });
    expect(reply.status, await reply.text()).toBe(201);
    const singleId = crypto.randomUUID();
    const single = await ownApi("POST", "/comments/", {
      comment_html: "<p>Only one</p>",
      anchor: { thread_id: singleId, quoted_text: PARAGRAPH },
    });
    expect(single.status, await single.text()).toBe(201);
    const { context, page } = await openOwnPage(browser, session, own.path);
    try {
      await page.getByTestId("page-comments-toggle").click();
      // The list row shows "1 reply".
      const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
      await expect(row.getByTestId("page-thread-list-item-count")).toHaveText("1 reply");
      // The single-comment thread shows no count in the list.
      const singleRow = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${singleId}"]`);
      await expect(singleRow).toBeVisible({ timeout: 10_000 });
      await expect(singleRow.getByTestId("page-thread-list-item-count")).toHaveCount(0);

      // The thread detail pane shows the same "1 reply".
      await row.click();
      await expect(page.getByTestId("page-thread-reply-count")).toHaveText("1 reply", { timeout: 10_000 });
    } finally {
      await ownApi("DELETE", `/comment-threads/${threadId}/`).catch(() => undefined);
      await ownApi("DELETE", `/comment-threads/${singleId}/`).catch(() => undefined);
      await context.close();
      await deleteOwnPage(session, own.id);
    }
  });
});

// ===========================================================================
// A4: work item description — repeated words, one mark (no text re-finding).
// ===========================================================================
test.describe("F1 A4 — work item description marks at the selected range @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("commenting on the second of two identical phrases highlights only that range and survives save + reload", async ({
    browser,
  }) => {
    const session = await signIn();
    // A fresh work item of this test's own (deleted in finally) with one repeated phrase.
    const created = await projectApi(session, "POST", "/issues/", {
      name: `F1 repeated words ${Date.now()}`,
      description_html: "<p>first half, the same words, middle, the same words, last</p>",
      priority: "none",
    });
    const createdText = await created.text();
    expect(created.status, createdText).toBe(201);
    const issueId = (JSON.parse(createdText) as { id: string }).id;
    const issueApi = `${PROJECT_API}/issues/${issueId}`;
    const issueComments = async (): Promise<Array<{ thread_id?: string }>> => {
      const res = await fetch(`${issueApi}/description-comments/`, {
        headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf, Origin: WEB, Referer: `${WEB}/` },
      });
      return (await res.json()) as Array<{ thread_id?: string }>;
    };
    try {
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
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/issues/${issueId}`, {
        waitUntil: "domcontentloaded",
      });
      const editor = page.locator(".ProseMirror").filter({ hasText: "first half, the same words" }).first();
      await editor.waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);

      // Select the SECOND "the same words" and press Comment.
      const selected = await editor.evaluate((element) => {
        const paragraph = element.querySelector("p") ?? element;
        const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
        const node = walker.nextNode();
        const text = node?.textContent ?? "";
        const needle = "the same words";
        const first = text.indexOf(needle);
        const at = text.indexOf(needle, first + needle.length);
        const range = document.createRange();
        range.setStart(node as Node, at);
        range.setEnd(node as Node, at + needle.length);
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
        return selection?.toString() ?? "";
      });
      expect(selected).toBe("the same words");
      await editor.dispatchEvent("mouseup");
      await page.getByTestId("editor-selection-comment").click();
      const draftCard = page.getByTestId("comment-gutter-draft").first();
      await draftCard.waitFor({ timeout: 15_000 });
      await page.keyboard.type("Second copy", { delay: 10 });
      await page.keyboard.press("Enter");
      await page.waitForTimeout(2500);

      const comments = await issueComments();
      const threadId = comments[0]?.thread_id;
      expect(threadId).toBeTruthy();

      const readIssue = async (): Promise<string> => {
        const res = await fetch(issueApi, {
          headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf, Origin: WEB, Referer: `${WEB}/` },
        });
        return ((await res.json()) as { description_html: string }).description_html;
      };
      const saved = await readIssue();
      // Exactly one mark for this thread, and it is on the SECOND phrase (the one selected).
      expect(saved.split(`data-comment-thread-id="${threadId}"`).length - 1).toBe(1);
      // The marked phrase is the one right before ", last" (the second copy), not the first.
      const markedContext = saved.match(
        new RegExp(`<mark[^>]*data-comment-thread-id="${threadId}"[^>]*>([^<]*)</mark>([^<]*)`)
      );
      expect(markedContext?.[1]).toBe("the same words");
      expect(markedContext?.[2]?.startsWith(", last")).toBe(true);

      // Reload: the mark is still there (one, on the second phrase).
      await page.reload({ waitUntil: "domcontentloaded" });
      const editor2 = page.locator(".ProseMirror").filter({ hasText: "first half, the same words" }).first();
      await editor2.waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      const marksOnReload = await editor2.evaluate(
        (element, id) =>
          Array.from(element.querySelectorAll(`[data-comment-thread-id="${id}"]`)).map((m) => m.textContent ?? ""),
        threadId as string
      );
      expect(marksOnReload).toEqual(["the same words"]);
      // After the reload-save cycle the stored HTML has still exactly one mark.
      await page.waitForTimeout(1500);
      const savedAgain = await readIssue();
      expect(savedAgain.split(`data-comment-thread-id="${threadId}"`).length - 1).toBe(1);
      await context.close();
    } finally {
      await fetch(issueApi, {
        method: "DELETE",
        headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf, Origin: WEB, Referer: `${WEB}/` },
      }).catch(() => undefined);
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
    const own = await createOwnPage(session, `F1 item 5 1440 ${Date.now()}`);
    const { context, page } = await openOwnPage(browser, session, own.path);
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
      await deleteOwnPage(session, own.id);
    }
  });
});

// ===========================================================================
// Item 6: the module Page tab shows the count as a separate badge.
// ===========================================================================
test.describe("F1 item 6 — Page tab badge @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the Page tab reads 'Page' and the open-thread count is a separate labelled badge", async ({ browser }) => {
    const session = await signIn();
    const moduleName = `F1 page-badge ${Date.now()}`;
    let moduleId = "";
    let pageId = "";
    let threadId = "";
    const created = await projectApi(session, "POST", "/modules/", {
      name: moduleName,
      description: "",
      status: "backlog",
      lead_id: null,
      member_ids: [],
    });
    const createdText = await created.text();
    expect(created.status, createdText).toBe(201);
    moduleId = (JSON.parse(createdText) as { id: string }).id;
    try {
      // Link a page to the module (blank page), then put one open thread on it.
      const linked = await projectApi(session, "POST", `/modules/${moduleId}/page/`, {});
      const linkedText = await linked.text();
      expect(linked.status, linkedText).toBe(201);
      pageId = (JSON.parse(linkedText) as { id: string }).id;
      threadId = crypto.randomUUID();
      const seeded = await projectApi(session, "POST", `/pages/${pageId}/comments/`, {
        comment_html: "<p>Open</p>",
        anchor: { thread_id: threadId, quoted_text: "Only line" },
      });
      expect(seeded.status, await seeded.text()).toBe(201);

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
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/modules/${moduleId}?tab=page`, {
        waitUntil: "domcontentloaded",
      });
      // The Page tab is reachable and its label is exactly "Page" (not "Page (n)").
      const tab = page.getByRole("tab", { name: /Page/ });
      await expect(tab).toBeVisible({ timeout: 30_000 });
      // The open-thread count is a separate badge with a comment icon and an accessible label.
      const badge = page.getByTestId("module-page-open-thread-badge");
      await expect(badge).toBeVisible({ timeout: 30_000 });
      await expect(badge).toHaveAttribute("aria-label", /open thread/i);
      // The tab's own label text (outside the badge) is just "Page".
      await expect(tab).not.toContainText(/Page\s*\(/);
      await context.close();
    } finally {
      if (pageId && threadId) {
        await projectApi(session, "DELETE", `/pages/${pageId}/comment-threads/${threadId}/`).catch(() => undefined);
      }
      if (pageId) await projectApi(session, "DELETE", `/pages/${pageId}/`).catch(() => undefined);
      if (moduleId) await projectApi(session, "DELETE", `/modules/${moduleId}/`).catch(() => undefined);
    }
  });
});

// ===========================================================================
// 390: the launcher clears the bottom-sheet comment panel.
// ===========================================================================
test.describe("F1 item 5 — launcher clears the sheet @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the launcher does not cover the sheet's controls at phone width", async ({ browser }) => {
    const session = await signIn();
    const own = await createOwnPage(session, `F1 item 5 390 ${Date.now()}`);
    const ownApi = apiForPage(session, own.id, own.path);
    const threadId = crypto.randomUUID();
    // A phone has no visible comments toggle (its toolbar row is md-only), so the
    // sheet is opened through the ?thread= deep link, its own entry point.
    const seeded = await ownApi("POST", "/comments/", {
      comment_html: "<p>Sheet</p>",
      anchor: { thread_id: threadId, quoted_text: PARAGRAPH },
    });
    expect(seeded.status, await seeded.text()).toBe(201);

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
    await page.goto(`${WEB}${own.path}?thread=${threadId}`, { waitUntil: "domcontentloaded" });
    await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
    await page.waitForTimeout(2500);
    try {
      const sheet = page.getByTestId("page-thread-panel");
      await expect(sheet).toBeVisible({ timeout: 15_000 });
      await page.waitForTimeout(600);

      // Type into the reply composer so Send is enabled, then check every control on
      // the sheet is really clickable (never covered by the launcher): the back
      // arrow, the close button, the composer and Send.
      const composer = page.getByTestId("page-thread-panel-composer");
      const replyEditor = composer.locator(".ProseMirror");
      await expect(replyEditor).toBeVisible({ timeout: 10_000 });
      await replyEditor.click();
      await page.keyboard.type("A reply", { delay: 10 });
      const send = composer.locator("button").last();
      await expect(send).toBeEnabled({ timeout: 10_000 });
      // Every control must really be clickable: a trial click fails when anything
      // (the launcher included) covers it. Explicit list (sequential checks only).
      const back = page.getByTestId("page-thread-panel-back");
      const close = page.getByTestId("page-thread-panel-close");
      for (const control of [back, close, replyEditor, send]) {
        // oxlint-disable-next-line no-await-in-loop -- each probe depends on the sheet being settled
        await expect(control).toBeVisible({ timeout: 10_000 });
        // oxlint-disable-next-line no-await-in-loop -- keep probes one at a time, not in parallel
        await control.scrollIntoViewIfNeeded();
        // oxlint-disable-next-line no-await-in-loop -- trial-click probes are sequential
        await control.click({ trial: true, timeout: 8_000 }).catch((error) => {
          throw new Error(`a panel control is covered or not clickable: ${String(error).slice(0, 400)}`);
        });
      }
      // The launcher must not sit over Send: it is really clickable, not shadowed.
      // (The launcher is z-40 under the sheet's z-50 overlay, so a hit test at
      // Send's centre must reach Send, never the launcher.)
      await send.scrollIntoViewIfNeeded();
      const launcherOverSend = await send.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const x = r.x + r.width / 2;
        const y = r.y + r.height / 2;
        const hit = document.elementFromPoint(x, y);
        return {
          reachedSend: Boolean(
            hit && (hit === el || el.contains(hit) || (hit as HTMLElement).closest("button") === el)
          ),
          launcherOnTop: Boolean(hit?.closest?.('[data-testid="copilot-launcher"]')),
        };
      });
      expect(launcherOverSend.launcherOnTop, JSON.stringify(launcherOverSend)).toBe(false);
      expect(launcherOverSend.reachedSend, JSON.stringify(launcherOverSend)).toBe(true);
    } finally {
      await ownApi("DELETE", `/comment-threads/${threadId}/`).catch(() => undefined);
      await context.close();
      await deleteOwnPage(session, own.id);
    }
  });
});

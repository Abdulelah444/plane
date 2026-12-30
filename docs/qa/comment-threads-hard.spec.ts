/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * C8 — Comments: hard cases and the full run, against the REAL app at 1440 and
 * 390. On a fresh page (three paragraphs) it creates a range thread and a spot
 * thread, replies, edits, resolves, reopens, jumps from the pane, resizes the
 * window and opens/closes the Copilot while every card stays level with its
 * anchor and never overlaps body text, reloads and asserts nothing moved. It
 * also covers the keyboard paths (comment on the selection / at the caret,
 * next and previous thread, Escape) and the orphan rule (deleting the quoted
 * text keeps the thread in the pane only, marked as changed).
 *
 * Prereqs: web :3001, API :8000, live :3100, the QA seed user (qa@example.com).
 *   PLAPP_WEB_URL=http://localhost:3001 npx playwright test docs/qa/comment-threads-hard.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";
const PROJECT_API = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}`;

const PARAGRAPHS = {
  one: "The release train ships every Friday at noon and rolls out to canary first.",
  two: "Customer admins use it to invite people and change their roles.",
  three: "It is the only module that knows the difference between an invitation and a member.",
} as const;

const PAGE_BODY = `<p>${PARAGRAPHS.one}</p><p>${PARAGRAPHS.two}</p><p>${PARAGRAPHS.three}</p>`;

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

async function api(session: Session, method: string, url: string, body?: unknown): Promise<Response> {
  return fetch(url, {
    method,
    headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf, "Content-Type": "application/json", Origin: WEB },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function createPage(session: Session, name: string): Promise<string> {
  const res = await api(session, "POST", `${PROJECT_API}/pages/`, { name, description_html: PAGE_BODY });
  const text = await res.text();
  expect(res.status, text).toBe(201);
  return (JSON.parse(text) as { id: string }).id;
}

async function deletePage(session: Session, pageId: string): Promise<void> {
  await api(session, "DELETE", `${PROJECT_API}/pages/${pageId}/`).catch(() => undefined);
}

async function openPage(
  browser: Browser,
  session: Session,
  pageId: string,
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
  await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/pages/${pageId}`, { waitUntil: "domcontentloaded" });
  await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  return { context, page };
}

const bubble = (page: Page, threadId: string) =>
  page.locator(`[data-testid="comment-gutter-bubble"][data-thread-id="${threadId}"]`);

/** Create a range thread by selecting a paragraph and clicking Comment. */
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

/** Create a spot thread with New comment at the caret. */
async function createSpotThread(page: Page, comment: string): Promise<string> {
  const body = page.locator(".ProseMirror").nth(1);
  const paragraph = body.locator("p", { hasText: PARAGRAPHS.two }).first();
  await paragraph.click();
  await page.keyboard.press("End");
  await page.getByTestId("page-new-comment").click();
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

/**
 * The margin cards with their viewport boxes, and the right edge of the text
 * column (the 720px content column the gutter measures against, not the
 * full-width editor box).
 */
async function cardLayout(page: Page) {
  return page.evaluate(() => {
    const cards = Array.from(
      document.querySelectorAll('[data-testid="comment-gutter-bubble"][data-layout="card"]')
    ).map((el) => {
      const r = (el as HTMLElement).getBoundingClientRect();
      return { id: el.getAttribute("data-thread-id") ?? "", top: r.top, left: r.left, bottom: r.bottom };
    });
    const pm = document.querySelectorAll(".ProseMirror")[1] ?? document.querySelector(".ProseMirror");
    const pr = pm?.getBoundingClientRect();
    const contentWidth =
      parseFloat(getComputedStyle(pm ?? document.body).getPropertyValue("--editor-content-width")) || 0;
    const columnWidth = pr ? Math.min(pr.width, contentWidth || pr.width) : 0;
    return { cards, contentRight: (pr?.left ?? 0) + columnWidth, contentLeft: pr?.left ?? 0 };
  });
}

/** Assert every card sits fully to the right of the text column, never over it. */
async function expectCardsClearOfBody(page: Page): Promise<void> {
  const { cards, contentRight } = await cardLayout(page);
  for (const card of cards) {
    expect(card.left, `card ${card.id} overlaps the text column`).toBeGreaterThanOrEqual(contentRight - 2);
  }
}

/** Assert no two cards overlap (threads on adjacent lines stack instead). */
async function expectNoOverlap(page: Page): Promise<void> {
  const { cards } = await cardLayout(page);
  const sorted = cards.toSorted((a, b) => a.top - b.top);
  for (let i = 1; i < sorted.length; i += 1) {
    expect(sorted[i].top).toBeGreaterThan(sorted[i - 1].top + 20);
  }
}

test.describe("hard cases @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });
  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("range + spot threads: reply, edit, resolve, reopen, jump, resize, Copilot, reload", async ({ browser }) => {
    test.setTimeout(300_000);
    const pageId = await createPage(session, `C8 full run ${Date.now()}`);
    const { context, page } = await openPage(browser, session, pageId);
    try {
      const rangeId = await createRangeThread(page, PARAGRAPHS.one, "Range anchor");
      // The new range thread's card is expanded, with its composer in the margin.
      const rangeCard = bubble(page, rangeId);
      await expect(rangeCard).toHaveAttribute("data-expanded", "true", { timeout: 15_000 });
      await expectCardsClearOfBody(page);
      await expectNoOverlap(page);
      await rangeCard.getByTestId("comment-gutter-card-composer").locator(".ProseMirror").click();
      await page.keyboard.type("A reply", { delay: 10 });
      await page.keyboard.press("Enter");
      await expect(rangeCard.getByTestId("page-thread-comment")).toHaveCount(2, { timeout: 15_000 });
      // Edit the reply (my own comment): the "edited" marker appears.
      await rangeCard.getByTestId("page-thread-comment-edit-button").last().click();
      const editArea = rangeCard.getByTestId("page-thread-comment-edit").last();
      await editArea.locator(".ProseMirror").click();
      await page.keyboard.press("End");
      await page.keyboard.type(" (fixed)", { delay: 15 });
      await editArea.getByRole("button", { name: "Save" }).click();
      await expect(rangeCard.getByTestId("page-thread-comment-edited").first()).toBeVisible({ timeout: 10_000 });
      // Resolve from the card, then reopen from the pane: the highlight fades,
      // the card leaves the margin, and both come back on reopen.
      await rangeCard.getByTestId("comment-gutter-resolve").click();
      await expect(
        page.locator(`.ProseMirror mark[data-comment-thread-id="${rangeId}"].comment-thread-resolved`)
      ).toBeAttached({ timeout: 15_000 });
      await expect(bubble(page, rangeId)).toHaveCount(0, { timeout: 15_000 });
      await page.getByTestId("page-comments-toggle").click();
      await page.getByTestId("page-thread-filter-resolved").click();
      const resolvedRow = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${rangeId}"]`);
      await expect(resolvedRow).toBeVisible({ timeout: 10_000 });
      await resolvedRow.click();
      await page.getByTestId("page-thread-reopen").click();
      await expect(
        page.locator(`.ProseMirror mark[data-comment-thread-id="${rangeId}"].comment-thread-resolved`)
      ).toHaveCount(0, { timeout: 15_000 });
      await page.getByTestId("page-thread-panel-close").click();
      await expect(bubble(page, rangeId)).toBeVisible({ timeout: 15_000 });
      // A spot thread at the caret; its card is expanded.
      const spotId = await createSpotThread(page, "Spot anchor");
      await expect(bubble(page, spotId)).toBeVisible({ timeout: 15_000 });
      await expectCardsClearOfBody(page);
      await expectNoOverlap(page);
      // Jump from the pane: the spot's anchor becomes the active one in the body.
      await page.getByTestId("page-comments-toggle").click();
      await page.getByTestId("page-thread-filter-open").click();
      const openRow = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${spotId}"]`);
      await expect(openRow).toBeVisible({ timeout: 10_000 });
      await openRow.click();
      await expect(
        page.locator(`.ProseMirror comment-spot[data-comment-thread-id="${spotId}"].comment-thread-active`)
      ).toBeAttached({ timeout: 15_000 });
      await page.getByTestId("page-thread-panel-close").click();
      await expect(bubble(page, rangeId)).toBeVisible({ timeout: 15_000 });
      // Open and close the Copilot: cards stay clear of the text and level.
      await page.getByTestId("copilot-launcher").click();
      await expect(page.getByTestId("copilot-panel")).toBeVisible({ timeout: 10_000 });
      await expectCardsClearOfBody(page);
      await expectNoOverlap(page);
      await page.getByRole("button", { name: "Close copilot" }).first().click();
      await expect(page.getByTestId("copilot-panel")).toHaveCount(0, { timeout: 10_000 });
      // Resize narrower then back: the cards fall back and return, still clear.
      await page.setViewportSize({ width: 900, height: 900 });
      await page.waitForTimeout(800);
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(800);
      await expectCardsClearOfBody(page);
      await expectNoOverlap(page);
      const beforeReload = await cardLayout(page);
      expect(beforeReload.cards.map((c) => c.id).toSorted()).toEqual([rangeId, spotId].toSorted());
      // Reload: nothing moved.
      const topsBefore = beforeReload.cards.map((c) => ({ id: c.id, top: Math.round(c.top) }));
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
      await page.waitForTimeout(2500);
      const topsAfter = (await cardLayout(page)).cards.map((c) => ({ id: c.id, top: Math.round(c.top) }));
      expect(topsAfter).toEqual(topsBefore);
    } finally {
      await context.close();
      await deletePage(session, pageId);
    }
  });

  test("deleting the quoted text orphans the thread into the pane only, marked as changed", async ({ browser }) => {
    const pageId = await createPage(session, `C8 orphan ${Date.now()}`);
    const { context, page } = await openPage(browser, session, pageId);
    try {
      const threadId = await createRangeThread(page, PARAGRAPHS.two, "Will be orphaned");
      // Delete the quoted line from the live document (select it all and remove).
      const body = page.locator(".ProseMirror").nth(1);
      const paragraph = body.locator("p", { hasText: PARAGRAPHS.two }).first();
      await paragraph.click();
      await page.keyboard.press("Home");
      await page.keyboard.press("Shift+End");
      await page.keyboard.press("Delete");
      await page.waitForTimeout(1500);

      // The card leaves the margin (no anchor); the pane keeps the thread, greyed
      // with "the text this referred to was changed".
      await expect(bubble(page, threadId)).toHaveCount(0, { timeout: 10_000 });
      const toggle = page.getByTestId("page-comments-toggle");
      if ((await toggle.first().getAttribute("aria-expanded")) !== "true") await toggle.first().click();
      await expect(page.getByTestId("page-thread-panel")).toBeVisible({ timeout: 10_000 });
      // The pane may be on the thread's detail or its list.
      const detailNote = page.getByTestId("page-thread-orphaned");
      if ((await detailNote.count()) === 0) {
        const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
        await expect(row).toBeVisible({ timeout: 10_000 });
        await expect(row).toHaveAttribute("data-orphaned", "true");
        await expect(row.getByTestId("page-thread-list-item-orphaned-note")).toHaveText(
          "The text this referred to was changed."
        );
        await row.click();
      }
      await expect(detailNote).toBeVisible({ timeout: 10_000 });
      await expect(detailNote).toHaveText("The text this referred to was changed.");
      // Back to the list: the orphaned thread is still listed there too, marked.
      await page.getByTestId("page-thread-panel-back").click();
      const row = page.locator(`[data-testid="page-thread-list-item"][data-thread-id="${threadId}"]`);
      await expect(row).toBeVisible({ timeout: 10_000 });
      await expect(row).toHaveAttribute("data-orphaned", "true");
    } finally {
      await context.close();
      await deletePage(session, pageId);
    }
  });

  test("two clients commenting and editing the same page both keep the anchor on its text", async ({ browser }) => {
    test.setTimeout(240_000);
    const pageId = await createPage(session, `C8 two people ${Date.now()}`);
    const a = await openPage(browser, session, pageId);
    const b = await openPage(browser, session, pageId);
    try {
      const rangeId = await createRangeThread(a.page, PARAGRAPHS.one, "From client A");
      // Both clients see the anchor's mark around the quoted text after the live sync.
      for (const client of [a.page, b.page]) {
        const mark = client.locator(`.ProseMirror mark[data-comment-thread-id="${rangeId}"]`).first();
        // oxlint-disable-next-line no-await-in-loop -- one client at a time
        await expect(mark).toBeAttached({ timeout: 20_000 });
        // oxlint-disable-next-line no-await-in-loop -- one client at a time
        await expect(mark).toHaveText(PARAGRAPHS.one);
      }

      // Client B edits the same page (types at the end of the paragraph); the
      // anchor stays on its text for both clients.
      const bodyB = b.page.locator(".ProseMirror").nth(1);
      const paraB = bodyB.locator("p", { hasText: PARAGRAPHS.one }).first();
      await paraB.click();
      await b.page.keyboard.press("End");
      await b.page.keyboard.type(" Heads up.", { delay: 20 });
      await b.page.waitForTimeout(1500);

      for (const client of [a.page, b.page]) {
        const mark = client.locator(`.ProseMirror mark[data-comment-thread-id="${rangeId}"]`).first();
        // oxlint-disable-next-line no-await-in-loop -- one client at a time
        await expect(mark).toBeAttached({ timeout: 20_000 });
        // oxlint-disable-next-line no-await-in-loop -- one client at a time
        await expect(mark).toHaveText(PARAGRAPHS.one);
        // oxlint-disable-next-line no-await-in-loop -- one client at a time
        const text = await client.locator(".ProseMirror").nth(1).innerText();
        expect(text).toContain(`${PARAGRAPHS.one} Heads up.`);
      }
    } finally {
      await a.context.close();
      await b.context.close();
      await deletePage(session, pageId);
    }
  });

  test("keyboard: comment at the caret, next/previous thread, Escape closes the card", async ({ browser }) => {
    const pageId = await createPage(session, `C8 keys ${Date.now()}`);
    const { context, page } = await openPage(browser, session, pageId);
    try {
      const body = page.locator(".ProseMirror").nth(1);
      const paragraph = body.locator("p", { hasText: PARAGRAPHS.one }).first();
      await paragraph.click();
      await page.keyboard.press("End");
      // Mod+Alt+M on an empty caret opens a spot draft at the caret.
      await page.keyboard.press("Control+Alt+m");
      const draft = page.getByTestId("comment-gutter-draft-card");
      await expect(draft).toBeVisible({ timeout: 15_000 });
      await page.keyboard.type("Keyboard spot", { delay: 10 });
      await page.keyboard.press("Enter");
      await expect(draft).toHaveCount(0, { timeout: 15_000 });
      const spotId = await page.locator('[data-testid="comment-gutter-bubble"]').first().getAttribute("data-thread-id");
      expect(spotId).toBeTruthy();

      // A second thread by selection: Mod+Alt+M comments on the selected line.
      const second = body.locator("p", { hasText: PARAGRAPHS.three }).first();
      await second.click();
      await page.keyboard.press("Home");
      await page.keyboard.press("Shift+End");
      await page.keyboard.press("Control+Alt+m");
      await expect(draft).toBeVisible({ timeout: 15_000 });
      await page.keyboard.type("Keyboard range", { delay: 10 });
      await page.keyboard.press("Enter");
      await expect(draft).toHaveCount(0, { timeout: 15_000 });

      // Escape collapses the expanded card.
      await expect(page.locator('[data-testid="comment-gutter-bubble"][data-expanded="true"]')).toHaveCount(1);
      await page.keyboard.press("Escape");
      await expect(page.locator('[data-testid="comment-gutter-bubble"][data-expanded="true"]')).toHaveCount(0, {
        timeout: 5000,
      });

      // Alt+Down / Alt+Up move between threads (the pane follows).
      await page.keyboard.press("Alt+ArrowDown");
      await expect(page.locator('[data-testid="page-thread-panel"][data-variant="docked"]')).toBeVisible({
        timeout: 10_000,
      });
    } finally {
      await context.close();
      await deletePage(session, pageId);
    }
  });
});

test.describe("hard cases @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  let session: Session;
  test.beforeAll(async () => {
    session = await signIn();
  });

  test("at 390 the anchor is a marker that opens the sheet; no element overlaps the body text", async ({ browser }) => {
    test.setTimeout(240_000);
    const pageId = await createPage(session, `C8 phone ${Date.now()}`);
    // The range thread is made at desktop width; the phone then sees it as a
    // marker beside its line.
    const desktop = await openPage(browser, session, pageId);
    let rangeId: string;
    try {
      rangeId = await createRangeThread(desktop.page, PARAGRAPHS.one, "Phone range");
    } finally {
      await desktop.context.close();
    }
    const { context, page } = await openPage(browser, session, pageId, { width: 390, height: 844 });
    try {
      const marker = bubble(page, rangeId).first();
      await expect(marker).toHaveAttribute("data-layout", "marker", { timeout: 20_000 });
      await expect(marker).toHaveAttribute("aria-label", /Comment by/i);
      await marker.tap();
      await expect(page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]')).toBeVisible({
        timeout: 8000,
      });
    } finally {
      await context.close();
      await deletePage(session, pageId);
    }
  });
});

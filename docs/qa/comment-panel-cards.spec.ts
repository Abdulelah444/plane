/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * F4 · Comments side panel as expandable cards — real-app proof at 1440 and 390.
 *
 * Each test creates its own page (its own body, so no other run's marks leak in)
 * and seeds three threads on it (one with a reply), then drives the docked
 * comment panel:
 *   - the panel shows thread CARDS, each quote rendered with a coloured left bar;
 *   - clicking a card expands it IN PLACE (comments + reply box inside the card,
 *     the list stays around it, no separate Thread screen / back arrow);
 *   - the reply box grows as you type and Enter sends the reply;
 *   - the filter tabs carry the right counts (Open / Resolved / Mine / Mentions).
 *
 *   PLAPP_WEB_URL=http://localhost:3014 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/comment-panel-cards.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3014";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eabe7b24-0db7-445e-b65c-a46f74a374f0";
const PROJECT_API = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}`;

/** A page of this test's own (its own body, so no other run's marks can leak in). */
const OWN_PAGE_HTML =
  "<h1>F4 side panel</h1>" +
  "<p>The Tenancy module owns who belongs to which workspace and what they may do.</p>" +
  "<p>It is the only module that knows the difference between an invitation that has been sent and a person who has actually joined.</p>" +
  "<p>Customer admins use it to invite people and change their roles.</p>";

const QUOTES = [
  { text: "The Tenancy module owns who belongs to which workspace and what they may do.", body: "Testing this panel." },
  { text: "It is the only module that knows the difference between an invitation", body: "Worth splitting this up." },
  { text: "Customer admins use it to invite people and change their roles.", body: "Do we have a role matrix?" },
];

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

async function createOwnPage(session: Session, name: string): Promise<{ id: string; path: string }> {
  const res = await projectApi(session, "POST", "/pages/", { name, description_html: OWN_PAGE_HTML });
  const text = await res.text();
  expect(res.status, text).toBe(201);
  const id = (JSON.parse(text) as { id: string }).id;
  return { id, path: `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${id}` };
}

async function deleteOwnPage(session: Session, pageId: string): Promise<void> {
  await projectApi(session, "DELETE", `/pages/${pageId}/`).catch(() => undefined);
}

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

/** Seed three range threads on the own page: one with a reply, and return their ids. */
async function seedThreads(api: ReturnType<typeof apiForPage>): Promise<string[]> {
  const ids = QUOTES.map(() => crypto.randomUUID());
  await Promise.all(
    QUOTES.map((quote, index) =>
      api("POST", "/comments/", {
        comment_html: `<p>${quote.body}</p>`,
        anchor: { thread_id: ids[index], quoted_text: quote.text, prefix: "", suffix: "" },
      }).then(async (res) => {
        expect(res.status, await res.text()).toBe(201);
        return res.status;
      })
    )
  );
  // A reply on the first thread so the card shows "1 reply · last from …".
  const reply = await api("POST", "/comments/", {
    comment_html: "<p>Agreed, I will add tests.</p>",
    thread_id: ids[0],
  });
  expect(reply.status, await reply.text()).toBe(201);
  return ids;
}

async function openPage(
  browser: Browser,
  session: Session,
  pagePath: string,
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
  await page.goto(`${WEB}${pagePath}`, { waitUntil: "domcontentloaded" });
  await page.locator(".ProseMirror").nth(1).waitFor({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  return { context, page };
}

/** Open the docked comment panel. */
async function openPanel(page: Page): Promise<void> {
  await page.getByTestId("page-comments-toggle").first().click();
  await expect(page.locator('[data-testid="page-thread-panel"][data-variant="docked"]')).toBeVisible({
    timeout: 10_000,
  });
  await page.waitForTimeout(800);
}

test.describe("F4 comment panel cards @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("cards with a quote bar, expand in place, reply grows+Enter sends, filter counts", async ({ browser }) => {
    const session = await signIn();
    const own = await createOwnPage(session, `F4 panel 1440 ${Date.now()}`);
    const api = apiForPage(session, own.id, own.path);
    try {
      await seedThreads(api);
      const { context, page } = await openPage(browser, session, own.path, { width: 1440, height: 900 });
      try {
        await openPanel(page);

        // --- 1. The list shows three CARDS, each with a styled quote bar. ---
        const cards = page.locator('[data-testid="page-thread-list-item"]');
        expect(await cards.count()).toBe(3);
        const first = cards.first();
        const quote = first.getByTestId("page-thread-list-item-quote");
        await expect(quote).toBeVisible();
        // The quote is a coloured bar on its left (a visible left border), muted text.
        const bar = await quote.evaluate((el) => {
          const cs = getComputedStyle(el);
          return { width: parseFloat(cs.borderLeftWidth), colour: cs.borderLeftColor };
        });
        expect(bar.width).toBeGreaterThan(0);
        expect(bar.width).toBeLessThan(10);

        // --- 4. Filter tabs carry counts. With three open threads: Open 3, Mine 3, Resolved 0. ---
        await expect(page.getByTestId("page-thread-filter-open-count")).toHaveText("3");
        await expect(page.getByTestId("page-thread-filter-resolved-count")).toHaveText("0");
        await expect(page.getByTestId("page-thread-filter-mine-count")).toHaveText("3");
        await expect(page.getByTestId("page-thread-filter-mentions-count")).toHaveText("0");

        // --- 2. Clicking a card expands it IN PLACE (no separate Thread screen / back arrow). ---
        await first.click();
        await expect(first).toHaveAttribute("data-expanded", "true");
        await expect(first.getByTestId("page-thread-list-item-expanded")).toBeVisible();
        await expect(first.getByTestId("page-thread-panel-composer")).toBeVisible();
        // The list stays around it: all three cards still present, only one expanded.
        expect(await cards.count()).toBe(3);
        await expect(page.locator('[data-testid="page-thread-list-item"][data-expanded="true"]')).toHaveCount(1);
        // No back arrow, no separate "Thread" title — the header stays "Comments".
        await expect(page.getByTestId("page-thread-panel-back")).toHaveCount(0);
        await expect(page.getByTestId("page-thread-panel")).toContainText("Comments");
        // Expanding sets the document highlight active.
        await expect(page.locator(".ProseMirror [data-comment-thread-id].comment-thread-active").first()).toBeAttached({
          timeout: 5_000,
        });

        // All comments of the thread are inside the expanded card.
        const threadComments = first.getByTestId("page-thread-comment");
        expect(await threadComments.count()).toBe(2);

        // --- 3. The reply box grows as you type; Shift+Enter adds a line; Enter sends. ---
        const composer = first.getByTestId("page-thread-panel-composer").locator(".ProseMirror");
        await composer.click();
        const heightBefore = (await composer.boundingBox())?.height ?? 0;
        await page.keyboard.type("First reply line", { delay: 10 });
        await page.keyboard.press("Shift+Enter");
        await page.keyboard.type("Second line of the reply", { delay: 10 });
        await page.keyboard.press("Shift+Enter");
        await page.keyboard.type("Third line of the reply, longer to wrap the box", { delay: 10 });
        const heightAfter = (await composer.boundingBox())?.height ?? 0;
        expect(heightAfter).toBeGreaterThan(heightBefore);
        await page.keyboard.press("Enter");
        // The reply lands as a new comment inside the card.
        await expect(threadComments).toHaveCount(3, { timeout: 10_000 });

        // --- 4 (again). Resolve a thread: the Open count drops and a Reopen appears. ---
        const second = cards.nth(1);
        await second.getByTestId("page-thread-list-item-resolve").click();
        await expect(page.getByTestId("page-thread-filter-open-count")).toHaveText("2", { timeout: 10_000 });
        await expect(page.getByTestId("page-thread-filter-resolved-count")).toHaveText("1");
        // Switch to the Resolved tab: the resolved thread is greyed with a Reopen button.
        await page.getByTestId("page-thread-filter-resolved").click();
        const resolvedCard = page.locator('[data-testid="page-thread-list-item"][data-resolved="true"]');
        await expect(resolvedCard).toHaveCount(1);
        await expect(resolvedCard.getByTestId("page-thread-list-item-resolve")).toContainText("Reopen");
      } finally {
        await context.close();
      }
    } finally {
      await deleteOwnPage(session, own.id);
    }
  });
});

test.describe("F4 comment panel cards @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the panel opens as a sheet; cards expand in place and the reply box sends on Enter", async ({ browser }) => {
    const session = await signIn();
    const own = await createOwnPage(session, `F4 panel 390 ${Date.now()}`);
    const api = apiForPage(session, own.id, own.path);
    try {
      await seedThreads(api);
      const { context, page } = await openPage(browser, session, own.path, { width: 390, height: 844 });
      try {
        // At phone width the toolbar is hidden; the gutter falls back to markers,
        // and tapping one opens its thread in the bottom sheet (the card list,
        // that thread expanded in place).
        const marker = page.locator('[data-testid="comment-gutter-bubble"]').first();
        await expect(marker).toBeVisible({ timeout: 10_000 });
        await marker.tap();
        const sheet = page.locator('[data-testid="page-thread-panel"][data-variant="sheet"]');
        await expect(sheet).toBeVisible({ timeout: 10_000 });
        await page.waitForTimeout(600);

        const cards = sheet.locator('[data-testid="page-thread-list-item"]');
        expect(await cards.count()).toBe(3);

        // Expand in place inside the sheet: the tapped thread is open, the rest
        // stay collapsed in the list, and there is no separate Thread screen / back arrow.
        await expect(sheet.locator('[data-testid="page-thread-list-item"][data-expanded="true"]')).toHaveCount(1);
        await expect(sheet.getByTestId("page-thread-panel-back")).toHaveCount(0);

        // Clicking a different (collapsed) card expands it in place, one at a time.
        const expandedCard = sheet.locator('[data-testid="page-thread-list-item"][data-expanded="true"]');
        const expandedId = await expandedCard.getAttribute("data-thread-id");
        const otherCard = sheet
          .locator(`[data-testid="page-thread-list-item"]:not([data-thread-id="${expandedId}"])`)
          .first();
        await otherCard.click();
        await expect(otherCard).toHaveAttribute("data-expanded", "true");
        await expect(sheet.locator('[data-testid="page-thread-list-item"][data-expanded="true"]')).toHaveCount(1);
        expect(await cards.count()).toBe(3);

        // The expanded card carries the quote bar and the reply box.
        const openCard = sheet.locator('[data-testid="page-thread-list-item"][data-expanded="true"]');
        const quote = openCard.getByTestId("page-thread-list-item-quote");
        await expect(quote).toBeVisible();
        const width = await quote.evaluate((el) => parseFloat(getComputedStyle(el).borderLeftWidth));
        expect(width).toBeGreaterThan(0);
        await expect(openCard.getByTestId("page-thread-panel-composer")).toBeVisible();

        // Reply box grows and Enter sends on the phone too.
        const composer = openCard.getByTestId("page-thread-panel-composer").locator(".ProseMirror");
        await composer.click();
        const commentsBefore = await openCard.getByTestId("page-thread-comment").count();
        const before = (await composer.boundingBox())?.height ?? 0;
        await page.keyboard.type("Phone reply", { delay: 10 });
        await page.keyboard.press("Shift+Enter");
        await page.keyboard.type("Second line so the box grows", { delay: 10 });
        const after = (await composer.boundingBox())?.height ?? 0;
        expect(after).toBeGreaterThan(before);
        await page.keyboard.press("Enter");
        await expect(openCard.getByTestId("page-thread-comment")).toHaveCount(commentsBefore + 1, { timeout: 10_000 });
      } finally {
        await context.close();
      }
    } finally {
      await deleteOwnPage(session, own.id);
    }
  });
});

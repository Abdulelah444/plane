/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The PG4 check: in the REAL running app (web + API + live + DB), a long Page
 * scrolls cleanly — exactly one page scroller, the bottom gap after the last
 * line stays within ~40% of the window height, and at a phone width the page
 * content is not crushed into a sliver. A short Page fits on one screen and
 * does not scroll.
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/page-layout.spec.ts
 *
 * The long page and project default to the seeded QA ones (override with
 * PLAPP_WORKSPACE / PLAPP_PROJECT_ID / PLAPP_LONG_PAGE_ID / PLAPP_SHORT_PAGE_ID);
 * sign-in is password auth (PLAPP_EMAIL / PLAPP_PASSWORD).
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "b108dfc8-a57a-4756-8752-504821bb31a3";
const LONG_PAGE_ID = process.env.PLAPP_LONG_PAGE_ID ?? "a4c4b895-a7f0-4508-a277-2f43018cbb77";
const SHORT_PAGE_ID = process.env.PLAPP_SHORT_PAGE_ID ?? "fce0e25e-1c49-4c72-a94f-879a5f6fe36a";

const PAGE_PATH = (pageId: string) =>
  `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${pageId}`;
const LONG_PAGE_PATH = PAGE_PATH(LONG_PAGE_ID);
const SHORT_PAGE_PATH = PAGE_PATH(SHORT_PAGE_ID);

interface Session {
  cookie: string;
  csrf: string;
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
  const list = (res.headers.getSetCookie?.() ?? []).map((c) => c.split(";")[0]);
  const session = list.find((c) => c.startsWith("session-id="));
  const csrf = list.find((c) => c.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${session}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

async function openPage(
  browser: Browser,
  session: Session,
  viewport: { width: number; height: number },
  path = LONG_PAGE_PATH,
  isMobile = false
): Promise<{ context: Awaited<ReturnType<Browser["newContext"]>>; page: Page }> {
  const context = await browser.newContext({
    viewport,
    ...(isMobile ? { isMobile: true, hasTouch: true } : {}),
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
  await page.goto(`${WEB}${path}`, { waitUntil: "domcontentloaded" });
  return { context, page };
}

/** The long page's body editor (the ProseMirror holding the many h2 sections). */
function bodyEditor(page: Page) {
  return page.locator(".ProseMirror").nth(1);
}

/**
 * Page rendering invariants:
 * - contentW: the body editor's text column width (must not be crushed).
 * - scrollables: elements whose overflowY scrolls and that have scrollable
 *   content. Exactly the page's own main scroller should qualify; the hidden
 *   TOC hover preview is allowed to be absent but must never be taller than
 *   the page (it lives in the page-summary overlay, not the document).
 * - gapPct: (scroller.scrollHeight - lastLineBottom) / windowHeight.
 */
interface PageMetrics {
  contentW: number;
  scrollerCount: number;
  mainScrollH: number;
  mainClientH: number;
  gapPx: number;
  gapPct: number;
  windowH: number;
}

async function measurePage(page: Page): Promise<PageMetrics> {
  return page.evaluate(() => {
    const body = [...document.querySelectorAll(".ProseMirror")][1] as HTMLElement | undefined;
    const contentW = body ? Math.round(body.getBoundingClientRect().width) : 0;

    const scrollables = ([...document.querySelectorAll("*")] as HTMLElement[]).filter((e) => {
      const s = getComputedStyle(e);
      return (
        (s.overflowY === "auto" || s.overflowY === "scroll") &&
        e.scrollHeight > e.clientHeight + 2
      );
    });
    // The page body must have exactly one scroller: count only in-flow scroll
    // containers, not the absolutely-positioned TOC hover preview overlay.
    const inFlowScrollables = scrollables.filter((e) => {
      const p = getComputedStyle(e).position;
      return p !== "absolute" && p !== "fixed";
    });
    const main = scrollables.toSorted((a, b) => b.scrollHeight - a.scrollHeight)[0];

    let gapPx = 0;
    if (main && body) {
      const lastEl = [...body.children].pop() as HTMLElement | undefined;
      if (lastEl) {
        main.scrollTop = main.scrollHeight;
        gapPx = Math.round(main.scrollHeight - (lastEl.getBoundingClientRect().bottom + main.scrollTop));
      }
    }
    const windowH = window.innerHeight;
    return {
      contentW,
      scrollerCount: inFlowScrollables.length,
      mainScrollH: main ? main.scrollHeight : 0,
      mainClientH: main ? main.clientHeight : 0,
      gapPx,
      gapPct: Math.round((gapPx / windowH) * 100),
      windowH,
    };
  });
}

// The long seeded page has many h2+p sections; wait until its content renders.
async function waitForLongContent(page: Page): Promise<void> {
  await expect(async () => {
    const h2 = await page
      .locator(".ProseMirror")
      .nth(1)
      .locator("h2")
      .count();
    expect(h2, "long page body should render its sections").toBeGreaterThan(5);
  }).toPass({ timeout: 60_000 });
}

test.describe("Page scroll/layout @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a long page scrolls in one container and ends shortly after its content", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    try {
      await waitForLongContent(page);
      const m = await measurePage(page);
      // The text column is not crushed (sidebar sits beside it on desktop).
      expect(m.contentW).toBeGreaterThan(900);
      // Exactly one real page scroller (the hidden TOC preview never shows as a
      // taller scrollable than the document itself).
      expect(m.scrollerCount).toBe(1);
      // The page actually scrolls (content taller than the window).
      expect(m.mainScrollH).toBeGreaterThan(m.windowH * 1.5);
      // Scrolling ends shortly after the last line (<= ~40% of the window).
      expect(m.gapPct).toBeLessThanOrEqual(40);
    } finally {
      await context.close();
    }
  });

  test("a short page fits one screen and does not scroll", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 }, SHORT_PAGE_PATH);
    try {
      await expect(bodyEditor(page)).toBeVisible({ timeout: 60_000 });
      await expect(bodyEditor(page)).toContainText("Tenancy module", { timeout: 60_000 });
      const m = await measurePage(page);
      // Nothing to scroll: the whole page fits the window.
      expect(m.scrollerCount).toBe(0);
      expect(m.mainScrollH).toBe(0);
    } finally {
      await context.close();
    }
  });
});

test.describe("Page scroll/layout @390 (phone width)", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("a long page is not crushed into a sliver and scrolls in one container", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 390, height: 844 }, LONG_PAGE_PATH, true);
    try {
      await waitForLongContent(page);
      const m = await measurePage(page);
      // The text column keeps a comfortable width on a phone (not crushed to
      // a ~90px sliver by an inline app sidebar).
      expect(m.contentW).toBeGreaterThan(280);
      // Exactly one page scroller.
      expect(m.scrollerCount).toBe(1);
      expect(m.mainScrollH).toBeGreaterThan(m.windowH * 1.5);
      expect(m.gapPct).toBeLessThanOrEqual(40);
    } finally {
      await context.close();
    }
  });
});

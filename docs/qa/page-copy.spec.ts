/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Page copy: selecting all and copying a page that holds every node type must
 * put BOTH readable plain text and rich HTML on the clipboard — never blank
 * space. The regression was a crash in the selection-context walk on a
 * full-document selection over a data block, which the error boundary turned
 * into a destroyed editor and an empty copy.
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/page-copy.spec.ts
 *
 * The page defaults to the seeded "Copy test page" (override with
 * PLAPP_WORKSPACE / PLAPP_PROJECT_ID / PLAPP_PAGE_ID); sign-in is password
 * auth (PLAPP_EMAIL / PLAPP_PASSWORD).
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "bd9323ac-fad3-43ba-8cb9-e58e99bb7a46";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "";
const PAGE_PATH = `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;

/** The first and last lines of the seeded page, and a cell from its table. */
const FIRST_LINE = "Copy test page";
const LAST_LINE = "Last line of the page.";
const TABLE_CELL = "cell1";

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
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const page = await context.newPage();
  await page.goto(`${WEB}${PAGE_PATH}`, { waitUntil: "domcontentloaded" });
  return { context, page };
}

/** The page body editor (the title editor is first). */
function bodyEditor(page: Page) {
  return page.locator(".ProseMirror").nth(1);
}

/** Select the whole document: the first Ctrl+A selects the current node, the second selects all. */
async function selectAll(page: Page) {
  await bodyEditor(page).locator("h1, h2, h3, p").first().click();
  await page.waitForTimeout(300);
  await page.keyboard.press("Control+a");
  await page.waitForTimeout(200);
  await page.keyboard.press("Control+a");
  await page.waitForTimeout(200);
}

async function readClipboard(page: Page): Promise<{ text: string; html: string }> {
  return page.evaluate(async () => {
    const text = await navigator.clipboard.readText();
    let html = "";
    try {
      const items = await navigator.clipboard.read();
      const htmlItem = items.find((item) => item.types.includes("text/html"));
      if (htmlItem) html = await (await htmlItem.getType("text/html")).text();
    } catch {
      html = "";
    }
    return { text, html };
  });
}

async function checkCopy(page: Page): Promise<void> {
  await expect(bodyEditor(page)).toBeVisible({ timeout: 60_000 });
  await expect(bodyEditor(page)).toContainText(FIRST_LINE, { timeout: 60_000 });
  // Let the collaborative document settle before selecting.
  await page.waitForTimeout(3000);

  await selectAll(page);
  await page.keyboard.press("Control+c");
  await page.waitForTimeout(500);

  const { text, html } = await readClipboard(page);

  // Plain text: readable, with the first and last lines and a table cell.
  expect(text.length).toBeGreaterThan(0);
  expect(text).toContain(FIRST_LINE);
  expect(text).toContain(LAST_LINE);
  expect(text).toContain(TABLE_CELL);
  // The comment mark and spot are stripped, not the text they wrapped.
  expect(text).toContain("comment highlight");
  expect(text).toContain("spot here");
  expect(text).not.toContain("data-comment-thread-id");

  // Rich HTML: the same content, with the data block's fallback intact.
  expect(html.length).toBeGreaterThan(0);
  expect(html).toContain(FIRST_LINE);
  expect(html).toContain(LAST_LINE);
  expect(html).toContain(TABLE_CELL);
  expect(html).toContain("data-block");
  expect(html).not.toContain("data-comment-thread-id");

  // The editor must still be alive (the crash used to destroy it).
  await expect(bodyEditor(page)).toBeVisible();
}

test.describe("page copy @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("select-all copy puts text and HTML on the clipboard", async ({ browser }) => {
    test.skip(!PAGE_ID, "PLAPP_PAGE_ID is required");
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    try {
      await checkCopy(page);
    } finally {
      await context.close();
    }
  });
});

test.describe("page copy @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("select-all copy puts text and HTML on the clipboard on a phone", async ({ browser }) => {
    test.skip(!PAGE_ID, "PLAPP_PAGE_ID is required");
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 390, height: 844 });
    try {
      await checkCopy(page);
    } finally {
      await context.close();
    }
  });
});

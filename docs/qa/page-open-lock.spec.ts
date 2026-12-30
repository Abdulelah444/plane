/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The push check: in the REAL running app (web + API + live + DB), a Page
 * opens with its content visible, and Lock and Unlock work — at 1440 and 390.
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/page-open-lock.spec.ts
 *
 * The page and project default to the seeded QA ones (override with
 * PLAPP_WORKSPACE / PLAPP_PROJECT_ID / PLAPP_PAGE_ID); sign-in is password
 * auth (PLAPP_EMAIL / PLAPP_PASSWORD).
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "03d851bd-3d80-4354-b2c5-b08639af52dc";
const PAGE_PATH = `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;
/** A line that is in the seeded page body. */
const CONTENT = "The Tenancy module owns who belongs to which workspace and what they may do.";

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
  const page = await context.newPage();
  await page.goto(`${WEB}${PAGE_PATH}`, { waitUntil: "domcontentloaded" });
  return { context, page };
}

/** The page body editor that holds the page content (the title editor is first). */
function bodyEditor(page: Page) {
  return page.locator(".ProseMirror").nth(1);
}

const lockButton = (page: Page) => page.getByRole("button", { name: "Lock", exact: true });
const lockedButton = (page: Page) => page.getByRole("button", { name: "Locked" });

/** Make sure the page starts unlocked, then lock and unlock it through the UI. */
async function checkLockAndUnlock(page: Page): Promise<void> {
  // The page opens with its content visible.
  await expect(bodyEditor(page)).toBeVisible({ timeout: 60_000 });
  await expect(bodyEditor(page)).toContainText("Tenancy module", { timeout: 60_000 });
  await expect(page.getByText(CONTENT, { exact: false }).first()).toBeVisible({ timeout: 60_000 });

  // Start from unlocked (another check may have left the page locked).
  if (
    await lockedButton(page)
      .isVisible()
      .catch(() => false)
  ) {
    await lockedButton(page).click();
    await expect(lockButton(page)).toBeVisible({ timeout: 15_000 });
  }
  await expect(bodyEditor(page)).toHaveAttribute("contenteditable", "true", { timeout: 15_000 });

  // Lock: the header shows Locked and the editor stops accepting edits.
  await lockButton(page).click();
  await expect(lockedButton(page)).toBeVisible({ timeout: 15_000 });
  await expect(bodyEditor(page)).toHaveAttribute("contenteditable", "false", { timeout: 15_000 });

  // Unlock: the Lock control returns and the editor is editable again.
  await lockedButton(page).click();
  await expect(lockButton(page)).toBeVisible({ timeout: 15_000 });
  await expect(bodyEditor(page)).toHaveAttribute("contenteditable", "true", { timeout: 15_000 });
}

test.describe("page opens, Lock and Unlock @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("the page opens with content visible; Lock and Unlock work", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    try {
      await checkLockAndUnlock(page);
    } finally {
      // Never leave the seeded page locked for the next check.
      if (
        await lockedButton(page)
          .isVisible()
          .catch(() => false)
      ) {
        await lockedButton(page)
          .click()
          .catch(() => undefined);
      }
      await context.close();
    }
  });
});

test.describe("page opens, Lock and Unlock @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the page opens with content visible; Lock and Unlock work on a phone", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openPage(browser, session, { width: 390, height: 844 });
    try {
      await checkLockAndUnlock(page);
    } finally {
      if (
        await lockedButton(page)
          .isVisible()
          .catch(() => false)
      ) {
        await lockedButton(page)
          .click()
          .catch(() => undefined);
      }
      await context.close();
    }
  });
});

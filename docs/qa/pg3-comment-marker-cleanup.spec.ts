/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * PG3 · Comment marker cleanup — real-app proof against the running stack
 * (web + API + live + DB), at 1440 and 390, on a page each test creates.
 *
 * Two things the unit tests cannot see:
 *   - a stored page body seeded with a leftover mark / spot whose thread no
 *     longer exists (old-format marker and a mark-for-deleted-thread) opens with
 *     no marker drawn and the text unchanged, and
 *   - deleting a thread removes its highlight from the document.
 *
 *   PLAPP_WEB_URL=http://localhost:3019 PLAPP_PASSWORD=QaPass123! \
 *     npx playwright test docs/qa/pg3-comment-marker-cleanup.spec.ts
 */

import { expect, test, type Browser } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";

const PROJECT_API = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}`;

const PARAGRAPH = "The Tenancy module owns who belongs to which workspace and what they may do.";
const QUOTED = "The Tenancy module owns who belongs to which workspace";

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

/** A page of this test's own, seeded with the given body HTML. */
async function createOwnPage(
  session: Session,
  name: string,
  descriptionHtml: string
): Promise<{ id: string; path: string }> {
  const res = await projectApi(session, "POST", "/pages/", { name, description_html: descriptionHtml });
  const text = await res.text();
  expect(res.status, text).toBe(201);
  const id = (JSON.parse(text) as { id: string }).id;
  return { id, path: `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${id}` };
}

async function deleteOwnPage(session: Session, pageId: string): Promise<void> {
  await projectApi(session, "DELETE", `/pages/${pageId}/`).catch(() => undefined);
}

async function openOwnPage(
  browser: Browser,
  session: Session,
  pagePath: string,
  viewport: { width: number; height: number }
) {
  const context = await browser.newContext({
    viewport,
    hasTouch: viewport.width < 500,
    isMobile: viewport.width < 500,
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
  await page.goto(`${WEB}${pagePath}`, { waitUntil: "domcontentloaded" });
  const body = page.locator(".ProseMirror").nth(1);
  await body.waitFor({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  return { context, page, body };
}

async function seedThread(session: Session, pageId: string, pagePath: string): Promise<string> {
  const res = await fetch(`${PROJECT_API}/pages/${pageId}/comments/`, {
    method: "POST",
    headers: {
      Cookie: session.cookie,
      "X-CSRFTOKEN": session.csrf,
      "Content-Type": "application/json",
      Origin: WEB,
      Referer: `${WEB}${pagePath}`,
    },
    body: JSON.stringify({
      comment_html: "<p>Remove me</p>",
      anchor: { thread_id: crypto.randomUUID(), quoted_text: QUOTED },
    }),
  });
  const text = await res.text();
  expect(res.status, text).toBe(201);
  return (JSON.parse(text) as { thread_id: string }).thread_id;
}

// ---------------------------------------------------------------------------
// Seeded stale markers load with no marker drawn and the text unchanged.
// ---------------------------------------------------------------------------
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const) {
  test.describe(`PG3 stale markers open clean @${viewport.width}`, () => {
    test.use({ viewport });

    test("an old-format mark and a mark for a deleted thread draw nothing; text unchanged", async ({ browser }) => {
      const session = await signIn();
      const ghostRange = `ghost-range-${Date.now()}`;
      const ghostSpot = `ghost-spot-${Date.now()}`;
      const seeded =
        `<p><mark data-comment-thread-id="${ghostRange}">${QUOTED}</mark>` +
        ` to which workspace and what they may do.<comment-spot data-comment-thread-id="${ghostSpot}"></comment-spot></p>` +
        `<p>${PARAGRAPH}</p>`;
      const own = await createOwnPage(session, `PG3 stale ${viewport.width} ${Date.now()}`, seeded);
      try {
        const { context, body } = await openOwnPage(browser, session, own.path, viewport);

        // No marker for either ghost thread is ever drawn.
        await expect(body.locator(`[data-comment-thread-id="${ghostRange}"]`)).toHaveCount(0);
        await expect(body.locator(`[data-comment-thread-id="${ghostSpot}"]`)).toHaveCount(0);

        // The text is intact: the quoted words stayed, only the wrapper is gone.
        await expect(body).toContainText(PARAGRAPH);
        await expect(body).toContainText(QUOTED);

        await context.close();
      } finally {
        await deleteOwnPage(session, own.id);
      }
    });
  });

  test.describe(`PG3 deleting a thread removes its highlight @${viewport.width}`, () => {
    test.use({ viewport });

    test("a created thread's highlight is present, and deleting the thread removes it", async ({ browser }) => {
      const session = await signIn();
      const own = await createOwnPage(
        session,
        `PG3 delete ${viewport.width} ${Date.now()}`,
        `<p>${PARAGRAPH}</p><p>Second paragraph stays put.</p>`
      );
      let threadId = "";
      try {
        threadId = await seedThread(session, own.id, own.path);

        const { context, page, body } = await openOwnPage(browser, session, own.path, viewport);
        const mark = body.locator(`mark[data-comment-thread-id="${threadId}"]`);
        await expect(mark).toBeVisible({ timeout: 20_000 });

        // Delete the thread through the API — the stored body is cleaned too.
        const del = await fetch(`${PROJECT_API}/pages/${own.id}/comment-threads/${threadId}/`, {
          method: "DELETE",
          headers: {
            Cookie: session.cookie,
            "X-CSRFTOKEN": session.csrf,
            Origin: WEB,
            Referer: `${WEB}${own.path}`,
          },
        });
        expect(del.ok, `DELETE thread HTTP ${del.status}`).toBe(true);

        // Reopen: the highlight is gone, the quoted text is still there.
        await page.reload({ waitUntil: "domcontentloaded" });
        const bodyAfter = page.locator(".ProseMirror").nth(1);
        await bodyAfter.waitFor({ timeout: 60_000 });
        await page.waitForTimeout(2500);
        await expect(bodyAfter.locator(`[data-comment-thread-id="${threadId}"]`)).toHaveCount(0);
        await expect(bodyAfter).toContainText(QUOTED);

        await context.close();
      } finally {
        await deleteOwnPage(session, own.id);
      }
    });
  });
}

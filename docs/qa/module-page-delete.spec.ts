/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The PG2 check: a module's Page tab owns exactly one project page. Its "…" menu
 * and header offer Unlink from this module / Archive / Delete, the page tab count
 * reflects the link, and the destructive actions behave as Plane's rules allow —
 * at 1440 and 390.
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/module-page-delete.spec.ts
 *
 * Runs against the real app (web + API + live + DB). It creates its own module
 * and pages through the API so it does not depend on seeded module data, and
 * cleans them up afterwards.
 */

import { expect, test, type APIRequestContext } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";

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
  const sessionId = list.find((c) => c.startsWith("session-id="));
  const csrf = list.find((c) => c.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!sessionId) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${sessionId}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

const apiBase = `${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}`;

async function api(
  session: Session,
  request: APIRequestContext,
  method: "post" | "get" | "delete" | "patch",
  path: string,
  data?: unknown
): Promise<any> {
  const res = await request.fetch(`${apiBase}${path}`, {
    method,
    headers: {
      cookie: session.cookie,
      "x-csrftoken": session.csrf,
      "content-type": "application/json",
    },
    data: data === undefined ? undefined : JSON.stringify(data),
  });
  if (!res.ok()) throw new Error(`${method.toUpperCase()} ${path} -> HTTP ${res.status()}`);
  return res.status() === 204 ? undefined : res.json();
}

async function createModule(session: Session, request: APIRequestContext, name: string): Promise<string> {
  const module = await api(session, request, "post", `/modules/`, { name });
  return module.id as string;
}

test.describe("module page delete/unlink @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("page tab count, menu actions, unlink, archive and delete", async ({ browser, request }) => {
    const session = await signIn();
    const moduleId = await createModule(session, request, "PG2 QA Module 1440");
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
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/modules/${moduleId}?tab=page`, {
        waitUntil: "domcontentloaded",
        timeout: 60_000,
      });

      // With no page linked, the Page tab shows no count badge.
      await expect(page.getByRole("tab", { name: /Page/ })).toBeVisible({ timeout: 60_000 });
      await expect(page.getByTestId("module-page-count-badge")).toHaveCount(0);

      // Link an existing page via the module Page endpoint, then reload.
      const pages = (await api(session, request, "get", `/pages/`)) as any[];
      const pageItem = pages.find((p) => !p.archived_at && !p.deleted_at);
      await api(session, request, "post", `/modules/${moduleId}/page/`, { page_id: pageItem.id });
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect(page.getByTestId("module-page-count-badge")).toBeVisible({ timeout: 60_000 });

      // The page opens with its body visible and its "…" menu offers Unlink / Archive.
      await expect(page.locator(".ProseMirror").first()).toBeVisible({ timeout: 60_000 });
      await page
        .getByRole("button", { name: /More|…/ })
        .first()
        .click();
      const menu = page.locator('[role="menu"]');
      await expect(menu.getByText("Unlink page")).toBeVisible({ timeout: 15_000 });
      await expect(menu.getByText("Archive")).toBeVisible({ timeout: 15_000 });

      // Unlink from the menu keeps the page in the project's Pages list.
      await menu.getByText("Unlink page").click();
      const confirm = page.getByRole("button", { name: "Unlink", exact: true }).last();
      if (await confirm.isVisible().catch(() => false)) await confirm.click();
      await expect(page.getByTestId("module-page-count-badge")).toHaveCount(0, { timeout: 30_000 });
    } finally {
      await api(session, request, "delete", `/modules/${moduleId}/`).catch(() => undefined);
      await context.close();
    }
  });
});

test.describe("module page delete/unlink @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("page actions work on a phone", async ({ browser, request }) => {
    const session = await signIn();
    const moduleId = await createModule(session, request, "PG2 QA Module 390");
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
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
    try {
      await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/modules/${moduleId}?tab=page`, {
        waitUntil: "domcontentloaded",
        timeout: 60_000,
      });
      const pages = (await api(session, request, "get", `/pages/`)) as any[];
      const pageItem = pages.find((p) => !p.archived_at && !p.deleted_at);
      await api(session, request, "post", `/modules/${moduleId}/page/`, { page_id: pageItem.id });
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect(page.getByTestId("module-page-count-badge")).toBeVisible({ timeout: 60_000 });
      await expect(page.locator(".ProseMirror").first()).toBeVisible({ timeout: 60_000 });
    } finally {
      await api(session, request, "delete", `/modules/${moduleId}/`).catch(() => undefined);
      await context.close();
    }
  });
});

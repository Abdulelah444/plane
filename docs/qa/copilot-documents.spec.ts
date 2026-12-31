/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * N5 · Copilot: work from large documents without losing detail — real app.
 *
 * Proves, in the running product:
 *
 *  - a long instruction (ten sections) becomes a stored *document*: a chip with
 *    its size appears in the chat, and its View side pane lists the outline,
 *  - with a small context window the whole text is NOT sent inline (a document
 *    is stored); with a large context window the whole text IS sent inline and
 *    no document chip appears,
 *  - the View pane highlights the outline section the turn is reading.
 *
 * The word-for-word guarantees (hash of ten blocks, find, quote, summarise) are
 * covered by the backend suite: test_copilot_documents.py (unit) and
 * test_copilot_documents_app.py (contract). This spec proves the UI.
 *
 * The QA user's default provider is configured through the API before each
 * check (a small context window for the document cases, a large one for the
 * inline case), so the spec is self-contained. Each test starts a new chat,
 * since documents belong to one conversation.
 *
 *   PLAPP_WEB_URL=http://localhost:3018 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/copilot-documents.spec.ts
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3018";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const STUB = process.env.PLAPP_STUB_URL ?? "http://127.0.0.1:9095/v1";

type Session = { cookie: string; csrf: string };

let cachedSession: Session | null = null;

async function authSession(): Promise<Session> {
  if (!cachedSession) cachedSession = await signIn();
  return cachedSession;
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

/** Set the QA user's default provider to a stub with the given context window. */
async function configureDefaultProvider(session: Session, contextWindow: number): Promise<void> {
  const headers = {
    "X-CSRFTOKEN": session.csrf,
    Cookie: session.cookie,
    "Content-Type": "application/json",
    Origin: WEB,
    Referer: `${WEB}/`,
  };
  const list = (await (await fetch(`${WEB}/api/users/me/ai-providers/`, { headers })).json()) as Array<{
    id: string;
  }>;
  await Promise.all(
    list.map((provider) => fetch(`${WEB}/api/users/me/ai-providers/${provider.id}/`, { method: "DELETE", headers }))
  );
  await fetch(`${WEB}/api/users/me/ai-providers/`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      base_url: STUB,
      kind: "openai-compatible",
      api_key: "stub",
      label: "Stub",
      model: "stub-model",
      context_window: contextWindow,
      is_default: true,
    }),
  });
}

async function openCopilot(browser: Browser, auth: Session, viewport: { width: number; height: number }) {
  const context = await browser.newContext({ viewport });
  await context.addCookies([
    {
      name: "session-id",
      value: auth.cookie.split(";")[0].slice("session-id=".length),
      domain: new URL(WEB).hostname,
      path: "/",
    },
  ]);
  const page = await context.newPage();
  await page.goto(`${WEB}/${WORKSPACE}/projects/`, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 120000 });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 120000 });
  // A fresh chat per test: documents belong to one conversation.
  await panel.locator('button[aria-label="New chat"]').click();
  await panel.locator('textarea[placeholder^="Ask the copilot"]').first().waitFor({ timeout: 120000 });
  return { context, page, panel };
}

/** A 40,000-character instruction with ten numbered sections. */
function tenSectionInstruction(): string {
  const parts: string[] = [];
  for (let i = 1; i <= 10; i++) {
    parts.push(`## Section ${i}: Requests\n\nFill this part.\n\nPASTE AS IS ${i}:: block-${i}\n`);
  }
  return parts.join("\n") + "x".repeat(39_000);
}

const composer = (page: Page) => page.locator('textarea[placeholder^="Ask the copilot"]').first();

test.describe("copilot documents @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a ten-section paste becomes a document chip with a View pane", async ({ browser }) => {
    const auth = await authSession();
    await configureDefaultProvider(auth, 12000);
    const { context, page } = await openCopilot(browser, auth, { width: 1440, height: 900 });
    try {
      const input = composer(page);
      await input.fill(tenSectionInstruction());
      await input.press("Enter");

      // The document appears as a chip (a "View" action per chip).
      const chip = page.getByTestId("copilot-document-view").first();
      await expect(chip).toBeVisible({ timeout: 30000 });
      await expect(page.getByTestId("copilot-documents")).toContainText("Pasted text");

      // The View action opens the side pane with the document's outline.
      await chip.click();
      const pane = page.getByTestId("copilot-document-pane");
      await expect(pane).toBeVisible();
      await expect(pane).toContainText("Section 1: Requests");
      await expect(pane).toContainText("Section 10: Requests");
    } finally {
      await context.close();
    }
  });

  test("a large context window sends the whole text inline with no document chip", async ({ browser }) => {
    const auth = await authSession();
    await configureDefaultProvider(auth, 200000);
    const { context, page } = await openCopilot(browser, auth, { width: 1440, height: 900 });
    try {
      const input = composer(page);
      await input.fill(tenSectionInstruction());
      await input.press("Enter");

      // No document is stored: no chip, and the message is sent whole.
      const userTurn = page
        .getByTestId("copilot-panel")
        .locator("span.whitespace-pre-wrap")
        .filter({ hasText: "Section 10: Requests" })
        .first();
      await expect(userTurn).toBeVisible({ timeout: 30000 });
      await expect(page.getByTestId("copilot-document-view")).toHaveCount(0);
    } finally {
      await context.close();
    }
  });

  test("the View pane highlights the section being read", async ({ browser }) => {
    const auth = await authSession();
    await configureDefaultProvider(auth, 12000);
    const { context, page } = await openCopilot(browser, auth, { width: 1440, height: 900 });
    try {
      const input = composer(page);
      await input.fill(tenSectionInstruction());
      await input.press("Enter");

      const chip = page.getByTestId("copilot-document-view").first();
      await expect(chip).toBeVisible({ timeout: 30000 });
      await chip.click();
      await expect(page.getByTestId("copilot-document-pane")).toBeVisible();

      // The stub model reads a section, so one outline row is highlighted.
      await expect(page.locator('[data-testid="copilot-document-section"][data-active="true"]')).toHaveCount(1, {
        timeout: 30000,
      });
    } finally {
      await context.close();
    }
  });
});

test.describe("copilot documents @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the document chip and View pane work on a phone", async ({ browser }) => {
    const auth = await authSession();
    await configureDefaultProvider(auth, 12000);
    const { context, page } = await openCopilot(browser, auth, { width: 390, height: 844 });
    try {
      const input = composer(page);
      await input.fill(tenSectionInstruction());
      await input.press("Enter");

      const chip = page.getByTestId("copilot-document-view").first();
      await expect(chip).toBeVisible({ timeout: 30000 });
      await chip.click();
      await expect(page.getByTestId("copilot-document-pane")).toBeVisible();
      await expect(page.getByTestId("copilot-document-pane")).toContainText("Section 1: Requests");
    } finally {
      await context.close();
    }
  });

  test("the View pane highlights the section being read on a phone", async ({ browser }) => {
    const auth = await authSession();
    await configureDefaultProvider(auth, 12000);
    const { context, page } = await openCopilot(browser, auth, { width: 390, height: 844 });
    try {
      const input = composer(page);
      await input.fill(tenSectionInstruction());
      await input.press("Enter");

      const chip = page.getByTestId("copilot-document-view").first();
      await expect(chip).toBeVisible({ timeout: 30000 });
      await chip.click();
      await expect(page.getByTestId("copilot-document-pane")).toBeVisible();

      await expect(page.locator('[data-testid="copilot-document-section"][data-active="true"]')).toHaveCount(1, {
        timeout: 30000,
      });
    } finally {
      await context.close();
    }
  });
});

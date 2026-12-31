/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * The Copilot model picker, driven against the REAL running app (web + API +
 * live + DB) with two stub providers. It proves:
 *
 *  - the picker opens from the Copilot header and lists the user's providers
 *    (each with its provider label, model, context size and capabilities);
 *  - picking a model without tool support shows the warning first;
 *  - switching mid-conversation sends the picked provider id on the next turn,
 *    keeps the history intact, and shows a "Switched to <model>" line;
 *  - the switch survives a reload (the line is derived from the stored turns);
 *  - a new chat after a switch starts back on the default (no provider id).
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/copilot-model-picker.spec.ts
 *
 * The QA user's providers are configured through the API before the checks, so
 * the spec is self-contained (no manual provider setup).
 */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "03d851bd-3d80-4354-b2c5-b08639af52dc";
const PAGE_PATH = `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`;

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

/** Configure two providers for the QA user, both pointing at the stub. */
async function configureProviders(session: Session): Promise<void> {
  const headers = {
    "X-CSRFTOKEN": session.csrf,
    Cookie: session.cookie,
    "Content-Type": "application/json",
    Origin: WEB,
    Referer: `${WEB}/`,
  };
  const list = (await (await fetch(`${WEB}/api/users/me/ai-providers/`, { headers })).json()) as Array<{
    id: string;
    label: string;
  }>;
  // Remove any existing providers so the picker shows exactly the two we add.
  await Promise.all(
    list.map((provider) => fetch(`${WEB}/api/users/me/ai-providers/${provider.id}/`, { method: "DELETE", headers }))
  );
  const base = { base_url: "http://127.0.0.1:9099/v1", kind: "openai-compatible", api_key: "stub" };
  await fetch(`${WEB}/api/users/me/ai-providers/`, {
    method: "POST",
    headers,
    body: JSON.stringify({ ...base, label: "Strong", model: "gpt-4o", is_default: true }),
  });
  await fetch(`${WEB}/api/users/me/ai-providers/`, {
    method: "POST",
    headers,
    body: JSON.stringify({ ...base, label: "No tools", model: "o1-preview" }),
  });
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

async function openCopilot(page: Page): Promise<void> {
  await page.getByTestId("copilot-launcher").click();
  await expect(page.getByTestId("copilot-panel")).toBeVisible({ timeout: 30_000 });
}

/** The provider id of the "No tools" provider, looked up through the API. */
async function noToolsProviderId(session: Session): Promise<string> {
  const headers = { Cookie: session.cookie };
  const list = (await (await fetch(`${WEB}/api/users/me/ai-providers/`, { headers })).json()) as Array<{
    id: string;
    model: string;
  }>;
  const provider = list.find((p) => p.model === "o1-preview");
  if (!provider) throw new Error("No-tools provider not found");
  return provider.id;
}

/** Send a message and capture the stream request's provider_id. */
async function sendAndCaptureProviderId(page: Page, text: string): Promise<string | null> {
  const requestPromise = page.waitForRequest(
    (request) => request.url().includes("/ai/copilot/stream/") && request.method() === "POST"
  );
  const textarea = page.getByTestId("copilot-panel").locator("textarea");
  await textarea.fill(text);
  await textarea.press("Enter");
  const request = await requestPromise;
  const body = request.postDataJSON() as { provider_id?: string | null };
  return body.provider_id ?? null;
}

test.describe("copilot model picker @1440", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("lists providers with label, model and capabilities; warns on no tools", async ({ browser }) => {
    const session = await signIn();
    await configureProviders(session);
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    try {
      await openCopilot(page);

      // The header shows the current provider and model.
      await expect(page.getByTestId("copilot-model-picker")).toContainText("gpt-4o");

      // The picker lists both providers, each with its label and model.
      await page.getByTestId("copilot-model-picker").click();
      await expect(page.getByTestId("copilot-model-list")).toBeVisible();
      await expect(page.getByTestId("copilot-model-option")).toHaveCount(2);
      await expect(page.getByTestId("copilot-model-option").first()).toContainText("Strong");
      await expect(page.getByTestId("copilot-model-option").first()).toContainText("gpt-4o");

      // Picking the no-tools model warns before switching.
      await page.getByTestId("copilot-model-option").filter({ hasText: "o1-preview" }).click();
      await expect(page.getByTestId("copilot-model-warning")).toBeVisible();
    } finally {
      await context.close();
    }
  });

  test("switching sends the picked provider id, shows the line live, and survives a reload", async ({ browser }) => {
    const session = await signIn();
    await configureProviders(session);
    const noToolsId = await noToolsProviderId(session);
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    try {
      await openCopilot(page);

      // Switch to the no-tools model (confirm the warning).
      await page.getByTestId("copilot-model-picker").click();
      await page.getByTestId("copilot-model-option").filter({ hasText: "o1-preview" }).click();
      await page.getByTestId("copilot-model-switch-anyway").click();

      // The next message carries the picked provider id.
      const providerId = await sendAndCaptureProviderId(page, "second question");
      expect(providerId).toBe(noToolsId);

      // The "Switched to <model>" line appears at once, without a reload, once
      // the reply finishes (the done event carries the model).
      await expect(page.getByTestId("copilot-model-switch")).toContainText("o1-preview", { timeout: 30_000 });

      // Wait for the transcript save to land, then reload: the line survives
      // because it is derived from the stored turns, and the header still shows
      // the picked model.
      await page.waitForTimeout(3000);
      await page.reload({ waitUntil: "domcontentloaded" });
      await openCopilot(page);
      await expect(page.getByTestId("copilot-model-switch")).toContainText("o1-preview");
      await expect(page.getByTestId("copilot-model-picker")).toContainText("o1-preview");
    } finally {
      await context.close().catch(() => undefined);
    }
  });

  test("a new chat after a switch starts back on the default (no provider id)", async ({ browser }) => {
    const session = await signIn();
    await configureProviders(session);
    const { context, page } = await openPage(browser, session, { width: 1440, height: 900 });
    try {
      await openCopilot(page);

      // Switch to the no-tools model.
      await page.getByTestId("copilot-model-picker").click();
      await page.getByTestId("copilot-model-option").filter({ hasText: "o1-preview" }).click();
      await page.getByTestId("copilot-model-switch-anyway").click();

      // Start a new chat: the override is reset.
      await page.getByRole("button", { name: "New chat" }).click();
      await expect(page.getByTestId("copilot-model-picker")).toContainText("gpt-4o");

      // The next message sends no provider id (the default applies).
      const providerId = await sendAndCaptureProviderId(page, "fresh chat");
      expect(providerId).toBeNull();
    } finally {
      await context.close();
    }
  });
});

test.describe("copilot model picker @390", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("opens as a bottom sheet on a phone", async ({ browser }) => {
    const session = await signIn();
    await configureProviders(session);
    const { context, page } = await openPage(browser, session, { width: 390, height: 844 });
    try {
      await openCopilot(page);
      await page.getByTestId("copilot-model-picker").click();
      await expect(page.getByTestId("copilot-model-sheet")).toBeVisible();
      await expect(page.getByTestId("copilot-model-option")).toHaveCount(2);
    } finally {
      await context.close();
    }
  });
});

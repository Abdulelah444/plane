/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Vault HTML preview against the REAL app (no stand-in harness).
 *
 * Prereqs: the API (:8000) and web (:3001) are running, and the QA seed exists
 * (`uv run python manage.py seed_vault_local`). The spec signs in as the seeded
 * user, uploads docs/qa/fixtures/ops-console.html through the vault's own
 * upload endpoints, then drives the real Vault screen: it opens the file in the
 * side panel and in full screen and clicks a "#" tab link, a script button and
 * a form. Each must change the document, and the parent app's URL must not move.
 *
 *   PLAPP_EMAIL=qa@example.com PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/vault-preview-real.spec.ts
 */

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const API = process.env.PLAPP_API_URL ?? "http://localhost:8000";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD;
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "eb58c722-8647-43cb-bdaa-eb95a027cc47";
const FIXTURE = path.resolve(process.cwd(), "docs/qa/fixtures/ops-console.html");

const vaultBase = `${API}/api/workspaces/${WORKSPACE}/projects/${PROJECT_ID}/vault`;

/** Sign in through the real auth endpoint and return the session cookie. */
async function signIn(): Promise<{ name: string; value: string }> {
  if (!PASSWORD) throw new Error("Set PLAPP_PASSWORD to run the real-app Vault spec.");
  const csrfResponse = await fetch(`${API}/auth/get-csrf-token/`);
  const { csrf_token } = (await csrfResponse.json()) as { csrf_token: string };
  const body = new URLSearchParams({ email: EMAIL, password: PASSWORD });
  const response = await fetch(`${API}/auth/sign-in/`, {
    method: "POST",
    headers: { "X-CSRFTOKEN": csrf_token, Cookie: `csrftoken=${csrf_token}` },
    body,
    redirect: "manual",
  });
  const raw = response.headers.getSetCookie?.() ?? [];
  const session = raw.map((c) => c.split(";")[0]).find((c) => c.startsWith("session-id="));
  if (!session) throw new Error(`Sign-in did not return a session cookie (HTTP ${response.status}).`);
  return { name: "session-id", value: session.slice("session-id=".length) };
}

/** Upload the fixture through the vault's own endpoints; returns the file id. */
async function uploadFixture(cookie: { name: string; value: string }): Promise<string> {
  const headers = { Cookie: `${cookie.name}=${cookie.value}`, "Content-Type": "application/json" };
  const bytes = readFileSync(FIXTURE);
  const name = "ops-console.html";

  // Always upload the fixture's current bytes, then point the live row at them.
  // A "replace" clash re-creates the row (a new id and a soft-deleted old one),
  // so the id is read back rather than assumed.
  const ticketResponse = await fetch(`${vaultBase}/upload/`, {
    method: "POST",
    headers,
    body: JSON.stringify({ name, type: "text/html", size: bytes.length, folder_id: null }),
  });
  if (!ticketResponse.ok) throw new Error(`upload ticket: ${ticketResponse.status}`);
  const ticket = (await ticketResponse.json()) as {
    asset_id: string;
    upload_data?: { url?: string; fields?: Record<string, string> };
  };

  const upload = ticket.upload_data ?? {};
  if (upload.url && upload.fields) {
    const form = new FormData();
    for (const [key, value] of Object.entries(upload.fields)) form.append(key, value);
    form.append("file", new Blob([bytes], { type: "text/html" }), name);
    const stored = await fetch(upload.url, { method: "POST", body: form });
    if (!stored.ok) throw new Error(`storage: ${stored.status}`);
  }

  const register = await fetch(`${vaultBase}/files/`, {
    method: "POST",
    headers,
    body: JSON.stringify({ name, asset_id: ticket.asset_id, folder_id: null, on_clash: "replace" }),
  });
  const file = (await register.json()) as { id?: string };
  let id = file.id;
  if (!id) {
    const list = (await (await fetch(`${vaultBase}/files/`, { headers })).json()) as { id: string; name: string }[];
    id = list.find((f) => f.name === name)?.id;
  }
  if (!id) throw new Error("could not register the fixture");
  await fetch(`${vaultBase}/files/${id}/`, { method: "PUT", headers, body: "{}" });
  return id;
}

async function openVault(browser: Browser, cookie: { name: string; value: string }, fileId: string) {
  const context: BrowserContext = await browser.newContext({ viewport: { width: 1900, height: 1000 } });
  await context.addCookies([{ ...cookie, domain: "localhost", path: "/" }]);
  const page: Page = await context.newPage();
  const parentNavigations: string[] = [];
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) parentNavigations.push(frame.url());
  });
  await page.goto(`${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/vault/?folder=&file=${fileId}`, {
    waitUntil: "domcontentloaded",
  });
  await page.locator('iframe[title="HTML preview"]').waitFor({ timeout: 60000 });
  return { context, page, parentNavigations };
}

const docState = (frame: ReturnType<Page["frames"]>[number]) =>
  frame.evaluate(() => ({
    active: Array.from(document.querySelectorAll(".tab.active")).map((t) => t.id),
    hash: location.hash,
    saved: document.getElementById("saved-note")?.textContent ?? null,
    count: document.getElementById("click-count")?.textContent ?? null,
    storage: document.getElementById("seen")?.textContent ?? null,
  }));

let cookie: { name: string; value: string };
let fileId: string;

test.beforeAll(async () => {
  cookie = await signIn();
  fileId = await uploadFixture(cookie);
});

test.describe("HTML preview in the real Vault", () => {
  test("the iframe loads a document URL on its own origin, sandboxed, with the storage stand-in", async ({
    browser,
  }) => {
    const { context, page } = await openVault(browser, cookie, fileId);
    const iframe = page.locator('iframe[title="HTML preview"]');
    const src = (await iframe.getAttribute("src")) ?? "";
    const sandbox = (await iframe.getAttribute("sandbox")) ?? "";
    // Its own document URL (not srcdoc, not blob — a blob frame cannot navigate
    // its own fragment, which is what made "#" links dead).
    expect(src).not.toMatch(/^blob:/);
    expect(src).toContain(`/vault/files/${fileId}/document/`);
    expect(sandbox).toContain("allow-scripts");
    expect(sandbox).toContain("allow-forms");
    expect(sandbox).toContain("allow-popups");
    expect(sandbox).toContain("allow-popups-to-escape-sandbox");
    expect(sandbox).not.toContain("allow-same-origin");
    expect(sandbox).not.toContain("allow-top-navigation");
    const frame = await (await iframe.elementHandle())!.contentFrame();
    expect(frame).not.toBeNull();
    const state = await docState(frame!);
    // No <base> was injected, and localStorage works through the shim.
    expect(await frame!.locator("base").count()).toBe(0);
    expect(state.storage).toMatch(/localStorage: visits = \d+/);
    await context.close();
  });

  test("a # tab link, a script button and a form all work; the parent URL never changes", async ({ browser }) => {
    const { context, page, parentNavigations } = await openVault(browser, cookie, fileId);
    const parentUrl = page.url();
    const navigationsBefore = parentNavigations.length;
    const frame = (await (await page.locator('iframe[title="HTML preview"]').elementHandle())!.contentFrame())!;

    // A "#" tab link switches the document's tab through hashchange.
    await frame.locator("#nav-settings").click();
    await expect.poll(async () => (await docState(frame)).hash, { timeout: 5000 }).toBe("#m-settings");
    expect((await docState(frame)).active).toEqual(["m-settings"]);

    // A button with an inline script updates the document.
    await frame.locator("#nav-about").click();
    await expect.poll(async () => (await docState(frame)).active, { timeout: 5000 }).toEqual(["m-about"]);
    await frame.locator("#click-me").click();
    await expect.poll(async () => (await docState(frame)).count, { timeout: 5000 }).toBe("1");

    // A form submits within the document.
    await frame.locator("#note-text").fill("hello");
    await frame.locator('button[type="submit"]').click();
    await expect.poll(async () => (await docState(frame)).saved, { timeout: 5000 }).toBe("Saved: hello");

    // The app's URL and router never moved.
    expect(page.url()).toBe(parentUrl);
    expect(parentNavigations.length).toBe(navigationsBefore);
    await context.close();
  });

  test("full screen behaves the same and never touches the parent URL", async ({ browser }) => {
    const { context, page, parentNavigations } = await openVault(browser, cookie, fileId);
    const parentUrl = page.url();
    await page.getByRole("button", { name: "Open full screen" }).click();
    await page.waitForTimeout(1500);
    const frame = page.frames().find((f) => f !== page.mainFrame())!;
    await frame.locator("#nav-settings").click();
    await expect.poll(async () => (await docState(frame)).hash, { timeout: 5000 }).toBe("#m-settings");
    await frame.locator("#nav-about").click();
    await frame.locator("#click-me").click();
    await expect.poll(async () => (await docState(frame)).count, { timeout: 5000 }).toBe("1");
    expect(page.url()).toBe(parentUrl);
    expect(parentNavigations.filter((u) => u !== parentUrl)).toEqual([]);
    await context.close();
  });
});

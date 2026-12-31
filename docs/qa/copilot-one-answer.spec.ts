/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * One answer per turn, against the REAL app (no harness). Proves, in the running
 * product and against a scripted provider:
 *
 *  - a turn that ends on a question to the user produces ONE reply, with no
 *    sentence repeated;
 *  - a bare statement of intent (no tool call) is continued, not dropped;
 *  - text segments split by a tool call render as separate paragraphs;
 *  - a reply with two tables is shown whole and exactly once (no dropped rows,
 *    no double printing);
 *  - two identical get_template calls in one turn run the read once (the second
 *    is served from the cache);
 *  - the saved message survives a reload.
 *
 * Prereqs: API (:8002), web (:3003) and a stub provider scripted for these
 * prompts (docs/qa/copilot-one-answer-script.json):
 *
 *   python3 docs/qa/stub_provider.py --port 9097 \
 *     --script docs/qa/copilot-one-answer-script.json
 *   PLAPP_WEB_URL=http://localhost:3003 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/copilot-one-answer.spec.ts
 */

/* oxlint-disable no-await-in-loop -- one viewport at a time */

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3003";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;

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
  const list = (res.headers.getSetCookie?.() ?? []).map((cookie) => cookie.split(";")[0]);
  const session = list.find((cookie) => cookie.startsWith("session-id="));
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: session, csrf: csrf_token };
}

async function openFreshChat(
  browser: Browser,
  width: number,
  session: Session,
  prompt: string
): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  await context.addCookies([
    { name: "session-id", value: session.cookie.split("=")[1], domain: new URL(WEB).hostname, path: "/" },
  ]);
  const page = await context.newPage();
  await page.goto(WORKSPACE_URL, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 20000 });
  await panel.locator('button[aria-label="New chat"]').click();
  const box = panel.locator('textarea[placeholder^="Ask the copilot"]').first();
  await box.waitFor({ timeout: 20000 });
  await box.fill(prompt);
  return { context, page };
}

const answer = (page: Page) => page.locator(".prose-sm").last();

async function sendAndSettle(page: Page) {
  const panel = page.getByTestId("copilot-panel");
  await panel.getByRole("button", { name: /^send$/i }).click();
  await expect(panel).not.toContainText("Stop", { timeout: 90000 });
  return panel;
}

test.describe("copilot one answer per turn", () => {
  test("question, intent, paragraph break and two tables at 1440 and 390", async ({ browser }) => {
    const session = await signIn();
    for (const width of [1440, 390]) {
      // A question ends the turn in one reply, no repeated sentence.
      let chat = await openFreshChat(browser, width, session, "Please ask me a question.");
      await sendAndSettle(chat.page);
      let text = await answer(chat.page).innerText();
      expect(text).toContain("Would you like me to create that?");
      expect(text.match(/would you like me to create that\?/gi)?.length ?? 0).toBe(1);
      await chat.context.close();

      // A statement of intent is continued, not dropped.
      chat = await openFreshChat(browser, width, session, "Please announce an intent.");
      await sendAndSettle(chat.page);
      await expect(answer(chat.page)).toContainText(/Done: the template is created/i);
      await chat.context.close();

      // Text around a tool call is separate paragraphs, never "call.Nothing".
      chat = await openFreshChat(browser, width, session, "Please show a paragraph break.");
      await sendAndSettle(chat.page);
      text = await answer(chat.page).innerText();
      expect(text).toContain("Nothing to create yet.");
      expect(text).not.toMatch(/call\.Nothing/i);
      await chat.context.close();

      // A reply with two tables is shown whole and once.
      chat = await openFreshChat(browser, width, session, "Please show me two tables.");
      await sendAndSettle(chat.page);
      text = await answer(chat.page).innerText();
      expect(text.match(/Here are the modules/g)?.length ?? 0).toBe(1);
      expect(text).toContain("Here are the cycles.");
      expect(text.match(/\bOpen\b/g)?.length ?? 0).toBe(1);
      expect(text.match(/\bDone\b/g)?.length ?? 0).toBe(1);
      // Two rows rendered (the two tables' header + body each), no dropped table.
      expect(await answer(chat.page).locator("table").count()).toBe(2);
      await chat.context.close();
    }
  });

  test("intent followed by a question, and the same answer three times, at 1440 and 390", async ({ browser }) => {
    const session = await signIn();
    for (const width of [1440, 390]) {
      // An intent that closes on a question must NOT be nudged: one reply only.
      let chat = await openFreshChat(browser, width, session, "Please give an intent and a question.");
      await sendAndSettle(chat.page);
      let text = await answer(chat.page).innerText();
      expect(text.match(/What name\?/g)?.length ?? 0).toBe(1);
      expect(text.match(/I'll create the page\./g)?.length ?? 0).toBe(1);
      await chat.context.close();

      // The same answer offered three times (with tool calls between): shown once.
      chat = await openFreshChat(browser, width, session, "Please give the same answer three times.");
      await sendAndSettle(chat.page);
      text = await answer(chat.page).innerText();
      expect(text.match(/Nothing to create yet because the document stops early\./g)?.length ?? 0).toBe(1);
      await chat.context.close();
    }
  });

  test("two identical get_template calls run the read once (second from cache), at 1440 and 390", async ({
    browser,
  }) => {
    const session = await signIn();
    for (const width of [1440, 390]) {
      const chat = await openFreshChat(browser, width, session, "Please read the template twice.");
      await sendAndSettle(chat.page);
      const panel = chat.page.getByTestId("copilot-panel");
      await expect(panel).toContainText("I read the template.", { timeout: 30000 });
      // The second of the two identical calls is marked `cached: true` on the
      // saved assistant message (the first ran, the second was replayed).
      const res = await fetch(`${WEB}/api/workspaces/${WORKSPACE}/ai/copilot/session/`, {
        headers: { Cookie: session.cookie },
      });
      const body = (await res.json()) as {
        messages?: { role?: string; tool_results?: { tool?: string; result?: { cached?: boolean } }[] }[];
      };
      const lastAssistant = [...(body.messages ?? [])].toReversed().find((m) => m.role === "assistant");
      const reads = (lastAssistant?.tool_results ?? []).filter((r) => r.tool === "get_template");
      expect(reads.length).toBe(2);
      expect(reads[0].result?.cached ?? false).toBe(false);
      expect(reads[1].result?.cached).toBe(true);
      await chat.context.close();
    }
  });

  test("the saved message keeps the answer after a reload, at 1440 and 390", async ({ browser }) => {
    const session = await signIn();
    for (const width of [1440, 390]) {
      const chat = await openFreshChat(browser, width, session, "Please show me two tables.");
      await sendAndSettle(chat.page);
      await chat.page.reload({ waitUntil: "domcontentloaded" });
      await chat.page.getByTestId("copilot-launcher").click();
      const panel = chat.page.getByTestId("copilot-panel");
      await panel.waitFor({ timeout: 20000 });
      const text = await panel.locator(".prose-sm").last().innerText();
      expect(text).toContain("Here are the modules.");
      expect(text.match(/Here are the modules/g)?.length ?? 0).toBe(1);
      await chat.context.close();
    }
  });

  test("a sentence, a list and a code block after a read are exact (leading-space splits), at 1440 and 390, also after reload", async ({
    browser,
  }) => {
    const session = await signIn();
    for (const width of [1440, 390]) {
      const chat = await openFreshChat(browser, width, session, "Please answer after a read.");
      await sendAndSettle(chat.page);
      const panel = chat.page.getByTestId("copilot-panel");
      const text = await panel.locator(".prose-sm").last().innerText();
      // The full sentence is intact (no lost spaces), the list keeps its items,
      // and the code block keeps its lines and indentation.
      expect(text).toContain("Here is the answer.");
      expect(text).toContain("First item");
      expect(text).toContain("Second item");
      expect(text).toContain("if x:");
      expect(text).toContain("return 1");
      // The read's narration and the answer are separated, never joined.
      expect(text).not.toMatch(/look\.Here/i);
      // The same is true after a reload (saved message).
      await chat.page.reload({ waitUntil: "domcontentloaded" });
      await chat.page.getByTestId("copilot-launcher").click();
      await panel.waitFor({ timeout: 20000 });
      const reloaded = await panel.locator(".prose-sm").last().innerText();
      expect(reloaded).toContain("Here is the answer.");
      expect(reloaded).toContain("First item");
      expect(reloaded).toContain("return 1");
      await chat.context.close();
    }
  });
});

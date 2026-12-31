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
 *  - text segments split by a tool call render as separate paragraphs, never
 *    joined as "call.Nothing".
 *
 * Prereqs: API (:8000), web (:3001) and a stub provider scripted for these three
 * prompts:
 *
 *   python3 docs/qa/stub_provider.py --port 9099 \
 *     --script docs/qa/copilot-one-answer-script.json
 *   PLAPP_SESSION=<session-id> npx playwright test docs/qa/copilot-one-answer.spec.ts
 */

/* oxlint-disable no-await-in-loop -- one viewport/browser at a time */

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const SESSION = process.env.PLAPP_SESSION;
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;

async function openFreshChat(
  browser: Browser,
  width: number,
  prompt: string
): Promise<{ context: BrowserContext; page: Page }> {
  if (!SESSION) throw new Error("Set PLAPP_SESSION to a signed-in session-id to run the real-app spec.");
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  await context.addCookies([{ name: "session-id", value: SESSION, domain: "localhost", path: "/" }]);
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

/** The newest assistant turn's visible answer text. */
const answer = (page: Page) => page.locator(".prose-sm").last();

test.describe("copilot one answer per turn", () => {
  test("a question produces one reply with no repeated sentence", async ({ browser }) => {
    const { context, page } = await openFreshChat(browser, 1440, "Please ask me a question.");
    const panel = page.getByTestId("copilot-panel");
    await panel.getByRole("button", { name: /^send$/i }).click();
    await expect(panel).not.toContainText("Stop", { timeout: 90000 });

    const text = await answer(page).innerText();
    expect(text).toContain("Would you like me to create that?");
    // No nudge re-emitted the question or a second answer.
    expect(text.match(/would you like me to create that\?/gi)?.length ?? 0).toBe(1);
    await context.close();
  });

  test("a statement of intent without a tool call is continued", async ({ browser }) => {
    const { context, page } = await openFreshChat(browser, 1440, "Please announce an intent.");
    const panel = page.getByTestId("copilot-panel");
    await panel.getByRole("button", { name: /^send$/i }).click();
    await expect(panel).not.toContainText("Stop", { timeout: 90000 });

    // The nudged continuation finished the announced action.
    await expect(answer(page)).toContainText(/Done: the template is created/i);
    await context.close();
  });

  test("text segments around a tool call are separate paragraphs, at 1440 and 390", async ({ browser }) => {
    for (const width of [1440, 390]) {
      const { context, page } = await openFreshChat(browser, width, "Please show a paragraph break.");
      const panel = page.getByTestId("copilot-panel");
      await panel.getByRole("button", { name: /^send$/i }).click();
      await expect(panel).not.toContainText("Stop", { timeout: 90000 });

      const text = await answer(page).innerText();
      // The two runs are separated, never joined as one word.
      expect(text).toContain("call.");
      expect(text).toContain("Nothing to create yet.");
      expect(text).not.toMatch(/call\.Nothing/i);
      await context.close();
    }
  });
});

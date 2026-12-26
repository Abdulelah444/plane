/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The copilot's one timeline, against the REAL app. Proves, on the running
 * product, that a turn's work renders as one ordered timeline (thought, steps,
 * thought, steps, answer) — never regrouped by type — and that it collapses
 * into a single summary line once the turn settles.
 *
 * Prereqs: API (:8000), web (:3001) and a stub provider scripted with an
 * interleaved turn:
 *
 *   STUB_CHUNK_DELAY=0.05 python3 docs/qa/stub_provider.py --port 9099 \
 *     --script docs/qa/copilot-timeline-script.json
 *   PLAPP_SESSION=<session-id> npx playwright test docs/qa/copilot-timeline.spec.ts
 */

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const SESSION = process.env.PLAPP_SESSION;
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROMPT = "Walk me through this project's structure.";
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;

/** Open the panel on a fresh chat, so the turn under test is the only one. */
async function openFreshChat(browser: Browser, width: number): Promise<{ context: BrowserContext; page: Page }> {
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
  await box.fill(PROMPT);
  return { context, page };
}

/** The newest assistant turn's timeline parts, in the order the panel drew them. */
async function drawnKinds(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const root = document.querySelector('[data-testid="copilot-panel"]');
    const timeline = root?.querySelector('[data-testid="copilot-timeline"]');
    if (!timeline) return [];
    // Each li is a block; its kind is its testid suffix.
    return Array.from(timeline.querySelectorAll("li")).map((li) => {
      if (li.getAttribute("data-testid") === "copilot-thought") return "thought";
      return "step";
    });
  });
}

test.describe("copilot timeline", () => {
  test("renders one ordered timeline that collapses into a summary; same at 390 wide", async ({ browser }) => {
    for (const width of [1440, 390]) {
      const { context, page } = await openFreshChat(browser, width);
      const panel = page.getByTestId("copilot-panel");
      await panel.getByRole("button", { name: /^send$/i }).click();

      // Settle first.
      await expect(panel).not.toContainText("Stop", { timeout: 90000 });

      // 1. The whole work section is collapsed to one summary line.
      const summary = panel.locator('[data-testid="copilot-timeline"] > button').first();
      await expect(summary).toBeVisible();
      await expect(summary).toContainText(/Worked for/i);

      // 2. The answer is the visible prose beneath it.
      const answer = panel.locator(".prose-sm").last();
      await expect(answer).toContainText(/Ownit is at the planning stage/i);

      // 3. No thought text leaks into the answer.
      await expect(answer).not.toContainText("<thinking>");

      // 4. Expand the work: blocks appear in order thought, steps, thought, steps.
      await summary.click();
      await expect(panel.locator('[data-testid="copilot-timeline"] ol')).toBeVisible();
      const kinds = await drawnKinds(page);
      // Three thought blocks and two step blocks, interleaved in event order.
      expect(kinds).toEqual(["thought", "step", "thought", "step", "thought"]);
      // Steps never render in thought style and vice versa: no cross-kind text.
      const thoughts = await panel.locator('[data-testid="copilot-thought"] p').allInnerTexts();
      expect(thoughts.join(" ")).not.toContain("<thinking>");

      // 5. "Thinking…" is gone from the finished tree.
      await expect(panel).not.toContainText("Thinking…");

      // 6. Reload: the summary line reads the same (stored duration), and opening
      //    it shows the same blocks in the same order.
      const before = await summary.innerText();
      await page.goto(WORKSPACE_URL, { waitUntil: "domcontentloaded" });
      await page.getByTestId("copilot-launcher").click();
      const reloadedPanel = page.getByTestId("copilot-panel");
      await reloadedPanel.waitFor();
      const reloadedSummary = reloadedPanel.locator('[data-testid="copilot-timeline"] > button').first();
      await expect(reloadedSummary).toBeVisible();
      await expect(reloadedSummary).toHaveText(before.trim());
      await reloadedSummary.click();
      const reloadedKinds = await page.evaluate(() => {
        const tl = document.querySelector('[data-testid="copilot-timeline"]');
        return tl
          ? Array.from(tl.querySelectorAll("li")).map((li) =>
              li.getAttribute("data-testid") === "copilot-thought" ? "thought" : "step"
            )
          : [];
      });
      expect(reloadedKinds).toEqual(kinds);

      await context.close();
    }
  });
});

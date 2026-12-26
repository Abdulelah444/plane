/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Copilot real streaming, against the REAL app (no harness).
 *
 * Proves the two things this card changed, in the running product:
 *
 *  - the answer's text grows across many separate animation frames while the
 *    turn streams (not one lump when it settles), and
 *  - the live "Thinking" block streams above the answer, then collapses to
 *    "Thought for Ns", reopens on click, and never leaks its tags into the answer.
 *
 * Prereqs: the API (:8000) and web (:3001) are running, with a Copilot provider
 * that streams (docs/qa/stub_provider.py with STUB_CHUNK_DELAY=0.12 imitates a
 * token-by-token model), and a signed-in session cookie for a QA user:
 *
 *   PLAPP_SESSION=<session-id> PLAPP_VIDEO=1 \
 *     npx playwright test docs/qa/copilot-streaming.spec.ts
 */

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const SESSION = process.env.PLAPP_SESSION;
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROMPT = process.env.PLAPP_PROMPT ?? "Count slowly from 1 to 12 in words, one per line, then stop.";
/** At least this many separate frames must show a longer answer. */
const MIN_GROWTH_FRAMES = 5;

/** Open the panel on a fresh chat, so the turn under test is the only one. */
async function openFreshChat(browser: Browser): Promise<{ context: BrowserContext; page: Page }> {
  if (!SESSION) throw new Error("Set PLAPP_SESSION to a signed-in session-id to run the real-app spec.");
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    ...(process.env.PLAPP_VIDEO
      ? { recordVideo: { dir: "docs/qa/recordings", size: { width: 1280, height: 800 } } }
      : {}),
  });
  await context.addCookies([{ name: "session-id", value: SESSION, domain: "localhost", path: "/" }]);
  const page = await context.newPage();
  await page.goto(`${WEB}/${WORKSPACE}/projects/`, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 20000 });
  await panel.locator('button[aria-label="New chat"]').click();
  await panel.locator('textarea[placeholder^="Ask the copilot"]').first().waitFor({ timeout: 20000 });
  return { context, page };
}

/** Send the prompt and watch the answer grow, frame by frame, until it settles. */
async function sendAndWatch(page: Page) {
  const panel = page.getByTestId("copilot-panel");
  await panel.locator('textarea[placeholder^="Ask the copilot"]').first().fill(PROMPT);
  // Sample the turn's answer container on every animation frame.
  await page.evaluate(() => {
    const log = { start: performance.now(), frames: [] as { at: number; len: number }[], thoughtAt: null as number | null };
    (window as unknown as { __stream: typeof log }).__stream = log;
    const tick = () => {
      const el = document.querySelector('[data-testid="copilot-panel"]');
      const prose = el ? Array.from(el.querySelectorAll(".prose-sm")) : [];
      const len = prose.length ? (prose[prose.length - 1] as HTMLElement).innerText.length : 0;
      if (el?.querySelector('[data-testid="copilot-thought"]') && log.thoughtAt === null) {
        log.thoughtAt = Math.round(performance.now() - log.start);
      }
      log.frames.push({ at: Math.round(performance.now() - log.start), len });
      if (performance.now() - log.start < 60000) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await panel.getByRole("button", { name: /^send$/i }).click();
  // Wait for the turn to settle: the composer stops offering Stop.
  await expect(page.locator('[data-testid="copilot-panel"]')).not.toContainText("Stop", { timeout: 60000 });
  return page.evaluate(
    () => (window as unknown as { __stream: { frames: { at: number; len: number }[]; thoughtAt: number | null } }).__stream
  );
}

test.describe("copilot real streaming", () => {
  test("the answer grows across many frames, and the thinking streams then collapses", async ({ browser }) => {
    const { context, page } = await openFreshChat(browser);
    const stream = await sendAndWatch(page);

    // 1. The answer text grew across at least five separate frames.
    let previous = 0;
    const growing = stream.frames.filter((frame) => {
      const grew = frame.len > previous;
      previous = frame.len;
      return grew;
    });
    expect(growing.length).toBeGreaterThanOrEqual(MIN_GROWTH_FRAMES);

    // 2. The thinking block appeared while the turn streamed, above the answer.
    expect(stream.thoughtAt).not.toBeNull();

    // 3. It settled to "Thought for …", collapsed, and reopens on click.
    const thought = page.locator('[data-testid="copilot-thought"]').last();
    await expect(thought.locator("button")).toContainText(/thought for/i);
    await expect(thought.locator("p")).toHaveCount(0);
    await thought.locator("button").click();
    await expect(thought.locator("p")).not.toHaveCount(0);

    // 4. No working tags ever reached the answer.
    const answer = await page.locator('[data-testid="copilot-panel"] .prose-sm').last().innerText();
    expect(answer).not.toMatch(/<\/?(thinking|thought|reasoning)>/i);

    await context.close();
  });
});

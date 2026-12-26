/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Copilot real streaming, against the REAL app (no harness).
 *
 * Proves, in the running product and under the same server type as production
 * (uvicorn/ASGI, not runserver):
 *
 *  - the thinking block's text grows across many separate frames while it
 *    streams, and every step is its own line (never one run-on sentence),
 *  - the answer's text grows across many separate frames while the turn
 *    streams (not one lump when it settles),
 *  - no <thinking> tag ever reaches the answer,
 *  - and the thought then collapses to "Thought for Ns", reopens on click.
 *
 * It fails if the turn arrives in one piece: both growth checks need at least
 * MIN_GROWTH_FRAMES distinct frames, which a single final paint cannot give.
 *
 * Prereqs: the API (:8000, under uvicorn) and web (:3001) are running, with a
 * Copilot provider in inline-thinking mode — docs/qa/stub_provider.py serves it,
 * 120ms apart per chunk:
 *
 *   STUB_CHUNK_DELAY=0.12 python3 docs/qa/stub_provider.py --port 9099 \
 *     --script docs/qa/copilot-streaming-script.json
 *   PLAPP_SESSION=<session-id> PLAPP_VIDEO=1 \
 *     npx playwright test docs/qa/copilot-streaming.spec.ts
 *
 * With PLAPP_VIDEO=1 the run is recorded to
 * docs/qa/recordings/copilot-live-thinking-streaming.webm.
 */

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const SESSION = process.env.PLAPP_SESSION;
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROMPT = process.env.PLAPP_PROMPT ?? "Count slowly from 1 to 12 in words, one per line, then stop.";
/** At least this many separate frames must show a longer answer or thought. */
const MIN_GROWTH_FRAMES = 5;
/**
 * What the scripted turn does: no tool rounds, so it has no activity steps.
 * Steps are steps the turn actually had, never assumed — this keeps "each step
 * is its own line" from passing on zero lines.
 */
const EXPECTED_STEPS = Number(process.env.PLAPP_EXPECTED_STEPS ?? "0");

/** The hash route the copilot panel lives on for the QA workspace. */
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;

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
  await page.goto(WORKSPACE_URL, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").waitFor({ timeout: 60000 });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 20000 });
  await panel.locator('button[aria-label="New chat"]').click();
  await panel.locator('textarea[placeholder^="Ask the copilot"]').first().waitFor({ timeout: 20000 });
  return { context, page };
}

/** The answer text and each step line of the newest assistant turn. */
const answer = (page: Page) => page.locator(".prose-sm").last();
const steps = (page: Page) => page.locator('[data-testid="copilot-timeline"] li[data-testid="copilot-step"]');

/** The lengths a sampled text reached, in order: one per frame that grew it. */
function growth(frames: { len: number; thought: number }[], key: "len" | "thought"): number[] {
  const lengths: number[] = [];
  for (const frame of frames) {
    const len = frame[key];
    if (len > (lengths[lengths.length - 1] ?? 0)) lengths.push(len);
  }
  return lengths;
}

/**
 * Send ``prompt`` in its own fresh chat and keep the lengths of the thinking
 * text and of the answer, sampled on every animation frame until the turn
 * settles. A fresh chat per probe matters: a day's token budget and a turn's
 * session state are both per chat, so the answer probe never reuses the
 * thought probe's conversation.
 */
async function probeTurn(page: Page, prompt: string) {
  // A reload starts with the panel closed, so open it before asking for a new chat.
  await page.goto(WORKSPACE_URL, { waitUntil: "domcontentloaded" });
  await page.getByTestId("copilot-launcher").click();
  const panel = page.getByTestId("copilot-panel");
  await panel.waitFor({ timeout: 20000 });
  await panel.locator('button[aria-label="New chat"]').click();
  const box = panel.locator('textarea[placeholder^="Ask the copilot"]').first();
  await box.waitFor({ timeout: 20000 });
  await box.fill(prompt);
  // A fresh chat is drawn by one shared view: the previous chat's answer and
  // thought stay on screen until the empty chat's reply replaces them. Wait for
  // that empty state, or an earlier answer would be sampled as if it were live.
  await expect(panel).toContainText(/what can you do\?/i, { timeout: 20000 });
  await page.evaluate(() => {
    const log = { start: performance.now(), frames: [] as { at: number; len: number; thought: number }[] };
    (window as unknown as { __stream: typeof log }).__stream = log;
    const tick = () => {
      const root = document.querySelector('[data-testid="copilot-panel"]');
      const prose = root ? Array.from(root.querySelectorAll(".prose-sm")) : [];
      log.frames.push({
        at: Math.round(performance.now() - log.start),
        // Runs in the page, so the length is inlined rather than shared.
        len: (((prose[prose.length - 1] as HTMLElement | undefined)?.innerText ?? "") as string).trim().length,
        thought: (
          ((root?.querySelector('[data-testid="copilot-thought"] p') as HTMLElement | null)?.innerText ?? "") as string
        ).trim().length,
      });
      if (performance.now() - log.start < 90000) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await panel.getByRole("button", { name: /^send$/i }).click();
  // The previous chat may still be settling, so first wait for THIS turn to
  // start (a Stop offered), then for it to finish (Stop gone).
  const stop = panel.getByRole("button", { name: /^stop$/i });
  await stop.waitFor({ state: "visible", timeout: 30000 }).catch(() => {});
  await expect(panel).not.toContainText("Stop", { timeout: 90000 });
  const stream = await page.evaluate(
    () => (window as unknown as { __stream: { frames: { at: number; len: number; thought: number }[] } }).__stream
  );
  // The sampler runs in the page; a reload mid-turn takes it with it.
  if (!stream) throw new Error("The page reloaded during the turn: the frame sampler was lost.");
  return stream;
}

test.describe("copilot real streaming", () => {
  test("the thought and the answer grow across many frames, and the thinking streams then collapses", async ({
    browser,
  }) => {
    const { context, page } = await openFreshChat(browser);

    // 1. The thinking text grows across many separate frames, live. Sampled in
    //    a dedicated chat because this is the one text where recordVideo's own
    //    screencast competes for frames; the answer has its own probe below.
    const thoughtStream = await probeTurn(page, PROMPT);
    const thoughtGrowth = growth(thoughtStream.frames, "thought");
    test.info().attach("thought-frames.txt", {
      body: thoughtStream.frames.map((f) => `${f.at}ms answer=${f.len} thought=${f.thought}`).join("\n"),
      contentType: "text/plain",
    });
    console.log(`[streaming] thought grew ${thoughtGrowth.length} times ${thoughtGrowth}`);
    expect(
      thoughtGrowth.length,
      `thought grew in only ${thoughtGrowth.length} frames: ${thoughtGrowth}\n` +
        thoughtStream.frames
          .filter((f, i) => i % 8 === 0)
          .map((f) => `${f.at}ms a=${f.len} t=${f.thought}`)
          .join("\n")
    ).toBeGreaterThanOrEqual(MIN_GROWTH_FRAMES);

    // 2. The answer text grows across many separate frames in its own live chat.
    const answerStream = await probeTurn(page, PROMPT);
    const answerGrowth = growth(answerStream.frames, "len");
    test.info().attach("answer-frames.txt", {
      body: answerStream.frames.map((f) => `${f.at}ms answer=${f.len} thought=${f.thought}`).join("\n"),
      contentType: "text/plain",
    });
    console.log(`[streaming] answer grew ${answerGrowth.length} times ${answerGrowth}`);
    expect(
      answerGrowth.length,
      `answer grew in only ${answerGrowth.length} frames: ${answerGrowth}`
    ).toBeGreaterThanOrEqual(MIN_GROWTH_FRAMES);

    // 3. Each step is its own line: as many distinct lines as steps the turn
    //    ran (0 for this scripted, tool-free turn), and never one merged run.
    const finalSteps = await steps(page).allInnerTexts();
    const lines = finalSteps.map((line) => line.trim()).filter(Boolean);
    expect(new Set(lines).size).toBe(lines.length);
    expect(lines.length).toBe(EXPECTED_STEPS);

    // 4. No working tags ever reached the answer.
    const answerText = await answer(page).innerText();
    expect(answerText).not.toMatch(/<\/?(thinking|thought|reasoning)>/i);
    expect(answerText.trim().length).toBeGreaterThan(0);

    // 5. Once settled, the work collapses to a summary line, and opening it shows
    //    the thought collapsed to "Thought for Ns", reopenable on click.
    const summary = page.locator('[data-testid="copilot-timeline"] > button').first();
    await expect(summary).toContainText(/worked for/i);
    await summary.click();
    const thought = page.locator('[data-testid="copilot-thought"]').last();
    await expect(thought.locator("button")).toContainText(/thought for/i);
    await expect(thought.locator("p")).toHaveCount(0);
    await thought.locator("button").click();
    await expect(thought.locator("p")).not.toHaveCount(0);

    await context.close();
  });
});

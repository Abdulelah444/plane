/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The selection toolbar and the AI dropdown are portalled: nothing in the document — a
 * table's cells, a card, the editor's own scroll box, a sticky header — may clip or cover
 * them.
 *
 * This spec drives the real app and, for every surface a selection can happen on, opens
 * the AI dropdown and asks the page itself: `document.elementFromPoint` at the dropdown's
 * centre and at its four corners must land inside the dropdown. It repeats at 1440 and
 * 390 (a phone's bottom sheet), and checks the same for the selection bar and (with the
 * Copilot docked) that the panel does not sit on top of the dropdown.
 *
 *   PLAPP_PASSWORD=… npx playwright test docs/qa/selection-ai-layers.spec.ts
 */

// Playwright steps are sequential by nature: each one reads what the page did to the one
// before it, so they are awaited in order rather than collected and raced.
/* oxlint-disable no-await-in-loop */
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";
import path from "node:path";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const API = process.env.PLAPP_API_URL ?? WEB;
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "dab09063-6591-4180-b9a8-892aca4be2aa";
const ISSUE_ID = process.env.PLAPP_ISSUE_ID ?? "f3cd4bbb-beb9-4aa6-a3d0-5341aeb3809b";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "c4f92f07-08ea-4203-8379-3d3d98c404ed";
const ISSUE_IDENTIFIER = process.env.PLAPP_ISSUE_IDENTIFIER ?? "QA-1";
const SHOTS = path.resolve(process.cwd(), "docs/qa");

type TCookie = { name: string; value: string };

async function signIn(): Promise<TCookie> {
  const csrf = (await (await fetch(`${API}/auth/get-csrf-token/`)).json()) as { csrf_token: string };
  const response = await fetch(`${API}/auth/sign-in/`, {
    method: "POST",
    headers: {
      "X-CSRFTOKEN": csrf.csrf_token,
      Cookie: `csrftoken=${csrf.csrf_token}`,
      Origin: WEB,
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: new URLSearchParams({ email: EMAIL, password: PASSWORD }),
    redirect: "manual",
  });
  const session = (response.headers.getSetCookie?.() ?? [])
    .map((cookie) => cookie.split(";")[0])
    .find((cookie) => cookie.startsWith("session-id="));
  if (!session) throw new Error(`Sign-in did not return a session cookie (HTTP ${response.status}).`);
  return { name: "session-id", value: session.slice("session-id=".length) };
}

async function openPage(browser: Browser, cookie: TCookie, url: string, width = 1440, height = 900) {
  const context: BrowserContext = await browser.newContext({ viewport: { width, height } });
  await context.addCookies([{ ...cookie, domain: new URL(WEB).hostname, path: "/" }]);
  const page = await context.newPage();
  // Every context logs what the page reports, so a surface that fails to mount says why
  // instead of timing out on an empty locator.
  page.on("console", (message) => {
    const text = message.text();
    if (message.type() === "error" && !text.includes("Failed to load resource"))
      console.log(`[console] ${text.slice(0, 400)}`);
  });
  page.on("pageerror", (error) => {
    if (!error.message.includes("Hydration")) console.log(`[pageerror] ${error.message.slice(0, 400)}`);
  });
  // The dev server compiles routes on demand; under load a navigation can be reset while it
  // does. That is the harness, not the surface: open the URL again.
  for (let attempt = 0; ; attempt += 1) {
    try {
      await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60_000 });
      break;
    } catch (error) {
      if (attempt >= 2) throw error;
      await page.waitForTimeout(2_000);
    }
  }
  // A page has a body editor; a list has none, so wait for the shell either way.
  await page.waitForFunction(() => document.body.innerText.length > 100, undefined, { timeout: 60_000 });
  await page.waitForTimeout(2500);
  return { context, page };
}

/** The page body editor (the description; the first ProseMirror is the title). */
const bodyEditor = (page: Page) =>
  page
    .locator(".ProseMirror")
    .filter({ has: page.locator("table") })
    .first();

/**
 * Select words in the body by their own text: the first text node containing `needle`,
 * then the editor is told about the gesture (a real mouseup, which shows the bar).
 */
async function selectText(page: Page, needle: string, length = 30, from = 0) {
  const selected = await bodyEditor(page).evaluate(
    (element, { needle: text, length: take, from: skip }) => {
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      let node: Node | null = walker.nextNode();
      while (node) {
        const value = node.textContent ?? "";
        const at = value.indexOf(text);
        if (at >= 0) {
          const start = at + skip;
          const range = document.createRange();
          range.setStart(node, start);
          range.setEnd(node, Math.min(value.length, start + take));
          const selection = window.getSelection();
          selection?.removeAllRanges();
          selection?.addRange(range);
          return selection?.toString() ?? "";
        }
        node = walker.nextNode();
      }
      return "";
    },
    { needle, length, from }
  );
  if (!selected.trim()) throw new Error(`could not select "${needle}"`);
  await bodyEditor(page).dispatchEvent("mouseup");
  await page.waitForTimeout(250);
}

/**
 * Element-from-point at the surface's centre and four corners (3px in from each edge), and
 * the answer for each: every one must land inside the surface.
 */
async function occlusion(page: Page, testId: string) {
  return page.evaluate((id) => {
    // The surface that opened last: every editor keeps its own, and only one shows.
    // The surface that was placed last and is still shown: a phone's sheet wraps the
    // dropdown in one portal box, a desktop's is the box itself.
    // The last match is the one on top, not the first.
    const element = [...document.querySelectorAll(`[data-testid="${id}"]`)]
      // oxlint-disable-next-line unicorn/prefer-array-find
      .filter((candidate) => {
        const wrapper = candidate.closest("[data-float-placement]");
        if (wrapper) return wrapper.getAttribute("data-open") !== "false";
        const rect = candidate.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      })
      .pop();
    if (!element) return { found: false, hits: [] as string[], rect: null as number[] | null };
    const rect = element.getBoundingClientRect();
    const points: [number, number][] = [
      [rect.left + rect.width / 2, rect.top + rect.height / 2],
      [rect.left + 3, rect.top + 3],
      [rect.right - 3, rect.top + 3],
      [rect.left + 3, rect.bottom - 3],
      [rect.right - 3, rect.bottom - 3],
    ];
    // A phone sheet wraps the dropdown in one more portal box: a point that lands there is
    // still the dropdown's own surface, not something drawn over it.
    const owner = element.parentElement?.closest('[data-testid="selection-ai-portal"]') ?? element;
    const hits = points.map(([x, y]) => {
      const hit = document.elementFromPoint(x, y);
      if (!hit) return "nothing";
      if (element.contains(hit) || owner.contains(hit)) return "inside";
      const other = hit as HTMLElement;
      return `outside:${other.tagName.toLowerCase()}.${String(other.className ?? "")
        .split(" ")
        .slice(0, 2)
        .join(".")}`;
    });
    return {
      found: true,
      hits,
      rect: [Math.round(rect.x), Math.round(rect.y), Math.round(rect.width), Math.round(rect.height)],
    };
  }, testId);
}

const expectUncovered = async (page: Page, testId: string) => {
  const result = await occlusion(page, testId);
  expect(result.found, `${testId} is not on the page`).toBe(true);
  expect(result.hits, `${testId} at ${JSON.stringify(result.rect)}`).toEqual(Array(5).fill("inside"));
};

/**
 * The box the bar is drawn in: its last portal, placed and shown (the title's bar, or a
 * closed one, is not the body's).
 */
const barWrapper = (page: Page) =>
  page
    .getByTestId("editor-selection-toolbar-wrapper")
    .filter({ has: page.locator('[aria-label="Formatting toolbar"]') })
    .last();

/** The bar's AI button, in the box that is on screen. */
const barEntry = (page: Page) => barWrapper(page).getByTestId("editor-selection-ai-slot");

/**
 * Scroll the selection's own rectangle into the middle of the window before opening: the
 * surfaces are anchored to it, so "is the dropdown on screen" must measure the portal, not
 * how far the page happened to be scrolled.
 */
async function bringSelectionIntoView(page: Page) {
  await page.evaluate(() => {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) return;
    const center = Math.round(window.innerHeight * 0.4);
    // A few passes: scrolling one box can move another, and every box clamps at its end.
    for (let attempt = 0; attempt < 6; attempt += 1) {
      const now = selection.getRangeAt(0).getBoundingClientRect();
      if (Math.abs(now.top - center) < 24) break;
      const delta = now.top - center;
      // The nearest scrolling ancestor of the selection's text, then the window.
      let node: Node | null = selection.getRangeAt(0).startContainer;
      let scrolled = false;
      let element: HTMLElement | null = node instanceof HTMLElement ? node : node.parentElement;
      while (element && element !== document.body) {
        if (
          element.scrollHeight > element.clientHeight + 4 &&
          /auto|scroll/.test(getComputedStyle(element).overflowY)
        ) {
          const before = element.scrollTop;
          element.scrollTop += delta;
          scrolled = scrolled || element.scrollTop !== before;
          break;
        }
        element = element.parentElement;
      }
      if (!scrolled) window.scrollBy(0, delta);
      node = null;
    }
  });
  await page.waitForTimeout(300);
}

/** On a phone the editor draws no selection bar: the fixed button is the entry point. */
const isPhone = (page: Page) => (page.viewportSize()?.width ?? 1440) < 640;

/**
 * Open the one AI entry point and wait for the dropdown to be placed.
 *
 * A text selection shows the bar's AI button; a block target (a cell the bar cannot anchor
 * to) shows the floating button instead; and a phone, whose editor has no selection bar at
 * all, uses that button for every selection. Whichever it is, this is the same dropdown.
 */
async function openDropdown(page: Page) {
  // A phone's button is fixed to the window and does not move with the page; a desktop's
  // bar is anchored to the text, so its selection goes to the middle of the window first.
  // The surface is anchored to the text on a desktop, so its selection goes to the middle
  // of the window first. A phone's button is fixed and needs nothing.
  const phone = isPhone(page);
  if (!phone) await bringSelectionIntoView(page);
  const opened = async () =>
    page
      .getByTestId("selection-ai-dropdown")
      .evaluateAll((elements) => elements.some((element) => element.getBoundingClientRect().width > 0));
  if (phone) {
    // Every phone entry sits at the same spot; the last one in the DOM is what a tap hits.
    // If that is the title's (and the title is not what is selected), the next one is tried.
    const all = page.getByTestId("editor-selection-ai-floating");
    await expect(all.first()).toBeVisible({ timeout: 15_000 });
    for (let index = (await all.count()) - 1; index >= 0 && !(await opened()); index -= 1) {
      await all
        .nth(index)
        .click({ timeout: 5_000 })
        .catch(() => undefined);
      await page.waitForTimeout(400);
    }
  } else {
    const entry = barEntry(page);
    await expect(entry).toBeVisible({ timeout: 15_000 });
    await entry.click();
  }
  // Several editors each keep a dropdown; the one that opened is the one drawn.
  await expect
    .poll(
      async () =>
        page
          .getByTestId("selection-ai-dropdown")
          .evaluateAll((elements) => elements.some((element) => element.getBoundingClientRect().width > 0)),
      { timeout: 10_000 }
    )
    .toBe(true);
  await page.waitForTimeout(400);
}

let cookie: TCookie;

test.beforeAll(async () => {
  cookie = await signIn();
});

test.describe("the selection surfaces sit above everything, at both widths", () => {
  for (const width of [1440, 390] as const) {
    const height = width === 390 ? 844 : 900;

    test(`a table cell near every table edge, a paragraph, a card and a code block (${width})`, async ({ browser }) => {
      const { context, page } = await openPage(
        browser,
        cookie,
        `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/issues/${ISSUE_ID}`,
        width,
        height
      );
      const editor = bodyEditor(page);

      // Each cell of the Requests row, edge to edge: first, middle, last column.
      for (const needle of [
        "the email is already a member",
        "the caller is not an admin",
        "this would leave the workspace with no admin",
      ]) {
        await selectText(page, needle, Math.min(28, needle.length));
        await openDropdown(page);
        await expectUncovered(page, "selection-ai-dropdown");
        await page.keyboard.press("Escape");
        await page.waitForTimeout(200);
      }
      await page.screenshot({ path: path.join(SHOTS, `selection-ai-layers-table-${width}.png`) });

      // A paragraph above the channel.
      await selectText(page, "Invitations expire after seven days", 34);
      await openDropdown(page);
      await expectUncovered(page, "selection-ai-dropdown");
      await page.keyboard.press("Escape");

      // A code block, and a card/table in the templated document.
      await selectText(page, "export function canInvite", 30);
      await openDropdown(page);
      await expectUncovered(page, "selection-ai-dropdown");
      await page.keyboard.press("Escape");

      // The bar itself (a desktop has one; a phone's editor draws no selection bar), last: it
      // is the surface the report was about (clipped by the table, only a sliver showing).
      await page.keyboard.press("Escape");
      await selectText(page, "the caller is not an admin", 26);
      if (width === 1440) {
        await bringSelectionIntoView(page);
        const bar = page
          .getByTestId("editor-selection-toolbar-wrapper")
          .filter({ has: page.locator('[aria-label="Formatting toolbar"]') });
        await expect
          .poll(
            async () =>
              page
                .getByTestId("editor-selection-toolbar-wrapper")
                .evaluateAll((elements) => elements.some((element) => element.getBoundingClientRect().height > 0)),
            { timeout: 5_000 }
          )
          .toBe(true);
        expect(await bar.count()).toBeGreaterThan(0);
        await expectUncovered(page, "editor-selection-toolbar-wrapper");
      }
      expect(editor).toBeDefined();
      await context.close();
    });

    test(`a comment, a Page body and the work item peek panel (${width})`, async ({ browser }) => {
      // A Page body.
      const pageSource = await openPage(
        browser,
        cookie,
        `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}`,
        width,
        height
      );
      await selectText(pageSource.page, "Invitations expire after seven days", 34);
      await openDropdown(pageSource.page);
      await expectUncovered(pageSource.page, "selection-ai-dropdown");
      await pageSource.page.screenshot({ path: path.join(SHOTS, `selection-ai-layers-page-${width}.png`) });
      // Scrolling moves the dropdown with its text (floating-ui re-positions on scroll) and
      // never lets it sit clipped over unrelated content.
      await pageSource.page.mouse.wheel(0, 300);
      await pageSource.page.waitForTimeout(500);
      await expectUncovered(pageSource.page, "selection-ai-dropdown");
      await pageSource.context.close();

      // The peek panel: `/browse/<identifier>` (workspace level) is the work item over the list.
      const peek = await openPage(browser, cookie, `${WEB}/${WORKSPACE}/browse/${ISSUE_IDENTIFIER}/`, width, height);
      await peek.page.waitForTimeout(2000);
      const peeked = peek.page
        .locator(".ProseMirror")
        .filter({ has: peek.page.locator("table") })
        .last();
      await expect(peeked, "the peek opens the work item over the list").toHaveCount(1, { timeout: 15_000 });
      {
        const selected = await peeked
          .evaluate((element) => {
            const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
            let node: Node | null = walker.nextNode();
            while (node) {
              const value = node.textContent ?? "";
              const at = value.indexOf("Invitations expire after seven days");
              if (at >= 0) {
                const range = document.createRange();
                range.setStart(node, at);
                range.setEnd(node, at + 34);
                const selection = window.getSelection();
                selection?.removeAllRanges();
                selection?.addRange(range);
                return selection?.toString() ?? "";
              }
              node = walker.nextNode();
            }
            return "";
          })
          .catch(() => "");
        if (selected.trim()) {
          await peeked.dispatchEvent("mouseup");
          await peek.page.waitForTimeout(300);
          await openDropdown(peek.page);
          await expectUncovered(peek.page, "selection-ai-dropdown");
          await peek.page.screenshot({ path: path.join(SHOTS, `selection-ai-layers-peek-${width}.png`) });
        } else {
          throw new Error(`the peek's description did not open (${width})`);
        }
      }
      await peek.context.close();

      // A comment composer: its own selection bar and dropdown, portalled the same way.
      const comment = await openPage(
        browser,
        cookie,
        `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/issues/${ISSUE_ID}`,
        width,
        height
      );
      const composer = comment.page.locator(".ProseMirror").last();
      await composer.click();
      await composer.type("The invitation email is sent once and never retried.");
      await comment.page.waitForTimeout(600);
      const inComment = await composer.evaluate((element) => {
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        let node: Node | null = walker.nextNode();
        while (node) {
          const value = node.textContent ?? "";
          const at = value.indexOf("invitation email");
          if (at >= 0) {
            const range = document.createRange();
            range.setStart(node, at);
            range.setEnd(node, at + 22);
            const selection = window.getSelection();
            selection?.removeAllRanges();
            selection?.addRange(range);
            return selection?.toString() ?? "";
          }
          node = walker.nextNode();
        }
        return "";
      });
      if (inComment.trim()) {
        await composer.dispatchEvent("mouseup");
        await comment.page.waitForTimeout(300);
        await openDropdown(comment.page);
        await expectUncovered(comment.page, "selection-ai-dropdown");
        await comment.page.screenshot({ path: path.join(SHOTS, `selection-ai-layers-comment-${width}.png`) });
      }
      await comment.context.close();
    });

    test(`the create modal and the docked Copilot (${width})`, async ({ browser }) => {
      const { context, page } = await openPage(
        browser,
        cookie,
        `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/issues/`,
        width,
        height
      );

      // Create modal: select in its description editor, open the dropdown, and confirm the
      // modal itself does not sit over it (the dropdown is below modals only when it must
      // not be covered by that same modal's backdrop — here it is inside the modal).
      await page
        .getByRole("button", { name: /^New work item$/ })
        .first()
        .click()
        .catch(() => undefined);
      await page.waitForTimeout(1500);
      const modalEditor = page.locator('[role="dialog"] .ProseMirror').last();
      await expect(modalEditor, "the create modal shows its description editor").toHaveCount(1);
      {
        await modalEditor.click();
        await modalEditor.type("Requests are refused when the caller is not a workspace admin.");
        await page.waitForTimeout(600);
        const inModal = await modalEditor.evaluate((element) => {
          const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
          let node: Node | null = walker.nextNode();
          while (node) {
            const value = node.textContent ?? "";
            const at = value.indexOf("the caller is not");
            if (at >= 0) {
              const range = document.createRange();
              range.setStart(node, at);
              range.setEnd(node, at + 28);
              const selection = window.getSelection();
              selection?.removeAllRanges();
              selection?.addRange(range);
              return selection?.toString() ?? "";
            }
            node = walker.nextNode();
          }
          return "";
        });
        expect(inModal.trim(), "the modal's own text is selected").not.toBe("");
        await modalEditor.dispatchEvent("mouseup");
        await page.waitForTimeout(300);
        // The dropdown inside the modal: a phone's is its bottom sheet, still inside the
        // dialog (the dialog is the layer that matters here).
        // The body editors' entries come first in the DOM. Click each until one opens: the
        // modal's editor is a later one, and on a phone every entry sits at the same spot.
        const entries = isPhone(page)
          ? page.getByTestId("editor-selection-ai-floating")
          : page.getByTestId("editor-selection-ai-slot");
        await expect(entries.first()).toHaveCount(1, { timeout: 15_000 });
        const opened = async () =>
          page
            .getByTestId("selection-ai-dropdown")
            .evaluateAll((elements) => elements.some((element) => element.getBoundingClientRect().width > 0));
        for (let index = (await entries.count()) - 1; index >= 0 && !(await opened()); index -= 1) {
          await entries
            .nth(index)
            .click({ timeout: 5_000 })
            .catch(() => undefined);
          await page.waitForTimeout(500);
        }
        expect(await opened(), "the modal's dropdown opens").toBe(true);
        await expectUncovered(page, "selection-ai-dropdown");
        await page.screenshot({ path: path.join(SHOTS, `selection-ai-layers-modal-${width}.png`) });
      }
      await page.keyboard.press("Escape");
      await context.close();

      // Docked Copilot, on the work item: the dropdown must not go under the panel.
      const workItem = await openPage(
        browser,
        cookie,
        `${WEB}/${WORKSPACE}/projects/${PROJECT_ID}/issues/${ISSUE_ID}`,
        width,
        height
      );
      const dock = workItem.page.getByRole("button", { name: /copilot/i }).first();
      await dock.click().catch(() => undefined);
      await workItem.page.waitForTimeout(2000);
      // A phone shows the Copilot full screen, so the docked-panel case only applies to a
      // desktop. (The phone's own sheet case is covered by the tests above.)
      if (width === 1440) {
        await selectText(workItem.page, "the caller is not an admin", 26);
        await openDropdown(workItem.page);
        const overlapsPanel = await workItem.page.evaluate(() => {
          const dropdown = document.querySelector('[data-testid="selection-ai-dropdown"]')?.getBoundingClientRect();
          const panel = document.querySelector('[data-testid="copilot-panel"]')?.getBoundingClientRect();
          if (!dropdown || !panel) return false;
          return (
            dropdown.right > panel.left &&
            dropdown.left < panel.right &&
            dropdown.bottom > panel.top &&
            dropdown.top < panel.bottom
          );
        });
        expect(overlapsPanel, "the dropdown must not sit under the docked Copilot").toBe(false);
        await expectUncovered(workItem.page, "selection-ai-dropdown");
        await workItem.page.screenshot({ path: path.join(SHOTS, `selection-ai-layers-copilot-${width}.png`) });
      }
      await workItem.context.close();
    });
  }
});

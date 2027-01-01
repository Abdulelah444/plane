/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Layout invariants in the REAL running app (web + API), at 1440x900, 1024x600
 * and 390x844:
 *
 * - the document never scrolls: its height is the window's on the board, a work
 *   item, a Page and the Vault (the app shell uses the dynamic viewport height);
 * - the Copilot orb (the launcher) is fixed inside the window, portalled to
 *   <body>, draggable by mouse and touch, remembers its spot per person across
 *   a reload, and is pulled back inside when the window shrinks or a saved spot
 *   is off screen; a click opens the Copilot, a drag does not;
 * - the floating window and the docked side panel cannot be resized below 380px
 *   (the floating window not below 320px tall), and at every width every header
 *   control and the Send button are inside the frame and are the element hit at
 *   their centre (the header folds its less-used icons into a "more" menu);
 * - no hydration error and no uncaught error on any of the four pages.
 *
 * Run against the dev server or a production build (point PLAPP_WEB_URL at it):
 *
 *   PLAPP_WEB_URL=http://localhost:3001 PLAPP_PASSWORD=… \
 *     npx playwright test docs/qa/layout-overflow.spec.ts
 */

/* oxlint-disable no-await-in-loop -- each drag step and viewport is measured in order, one after the other */
import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3001";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT_ID = process.env.PLAPP_PROJECT_ID ?? "342eface-5b42-4d89-8cd1-5cc37ac7975d";
const ISSUE_ID = process.env.PLAPP_ISSUE_ID ?? "3841e5a7-feda-4ccb-88d7-09e4ef61eca7";
const PAGE_ID = process.env.PLAPP_PAGE_ID ?? "39482e53-d9ae-41f2-bad8-750d70994627";

const PAGES: [string, string][] = [
  ["board", `/${WORKSPACE}/projects/${PROJECT_ID}/views/`],
  ["work item", `/${WORKSPACE}/projects/${PROJECT_ID}/issues/${ISSUE_ID}/`],
  ["Page", `/${WORKSPACE}/projects/${PROJECT_ID}/pages/${PAGE_ID}/`],
  ["Vault", `/${WORKSPACE}/projects/${PROJECT_ID}/vault/`],
];
const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1024, height: 600 },
  { width: 390, height: 844 },
];
const SIZES = { 1440: "1440x900", 1024: "1024x600", 390: "390x844" } as Record<number, string>;

type Session = { cookie: string };

// Sign in once per run and reuse the cookie: the sign-in endpoint is rate-limited,
// so a sign-in per test would exhaust the budget.
let sessionPromise: Promise<Session> | undefined;
function signIn(): Promise<Session> {
  sessionPromise ??= signInOnce();
  return sessionPromise;
}

async function signInOnce(): Promise<Session> {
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
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: session.slice("session-id=".length) };
}

/** A signed-in page that records hydration and uncaught errors. */
async function openApp(
  browser: Browser,
  session: Session,
  viewport: { width: number; height: number },
  initScript?: () => void
): Promise<{ context: Awaited<ReturnType<Browser["newContext"]>>; page: Page; errors: string[] }> {
  const phone = viewport.width < 500;
  const context = await browser.newContext({ viewport, hasTouch: phone, isMobile: phone });
  await context.addCookies([{ name: "session-id", value: session.cookie, domain: new URL(WEB).hostname, path: "/" }]);
  if (initScript) await context.addInitScript(initScript);
  const page = await context.newPage();
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && /hydrat|#418|Minified React error|Uncaught/i.test(m.text()))
      errors.push(`console: ${m.text()}`);
  });
  return { context, page, errors };
}

async function goto(page: Page, path: string) {
  await page.goto(`${WEB}${path}`, { waitUntil: "domcontentloaded" });
  // The app's data loads client-side; wait for the orb, which mounts with the workspace layout.
  await expect(page.getByTestId("copilot-launcher")).toBeAttached({ timeout: 60_000 });
  await page.waitForTimeout(800);
}

const geometry = (page: Page) =>
  page.evaluate(() => {
    const de = document.documentElement;
    const orb = document.querySelector('[data-testid="copilot-launcher"]')?.getBoundingClientRect();
    return {
      scrollHeight: de.scrollHeight,
      innerHeight: window.innerHeight,
      innerWidth: window.innerWidth,
      orb: orb ? { left: orb.left, top: orb.top, right: orb.right, bottom: orb.bottom } : null,
      orbPosition: document.querySelector('[data-testid="copilot-launcher"]')
        ? getComputedStyle(document.querySelector('[data-testid="copilot-launcher"]')!).position
        : null,
      orbParentIsBody: document.querySelector('[data-testid="copilot-launcher"]')?.parentElement === document.body,
    };
  });

/** Try to scroll the document with the wheel and the keyboard, then report where it ended. */
async function tryScroll(page: Page): Promise<number> {
  await page.mouse.move(200, 200);
  await page.mouse.wheel(0, 5000);
  await page.waitForTimeout(200);
  await page.keyboard.press("End");
  await page.waitForTimeout(200);
  return page.evaluate(() => window.scrollY);
}

const orb = (page: Page) => page.getByTestId("copilot-launcher");

async function dragOrb(page: Page, to: { x: number; y: number }) {
  const box = (await orb(page).boundingBox())!;
  const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  // Several small moves: a drag is only recognised once the pointer has moved a few pixels.
  for (let step = 1; step <= 8; step++) {
    await page.mouse.move(from.x + ((to.x - from.x) * step) / 8, from.y + ((to.y - from.y) * step) / 8);
  }
  await page.mouse.up();
  await page.waitForTimeout(300);
}

test.describe("the document never scrolls", () => {
  for (const viewport of VIEWPORTS) {
    test.describe(SIZES[viewport.width], () => {
      test.use(viewport);

      for (const [name, path] of PAGES) {
        test(`${name}: the document height is the window height`, async ({ browser }) => {
          const session = await signIn();
          const { context, page, errors } = await openApp(browser, session, viewport);
          try {
            await goto(page, path);
            const g = await geometry(page);
            expect(g.scrollHeight).toBe(g.innerHeight);
            expect(await tryScroll(page)).toBe(0);
            expect(errors).toEqual([]);
          } finally {
            await context.close();
          }
        });
      }
    });
  }
});

test.describe("the orb", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("is fixed inside the window, in a portal, 24px from the bottom-right corner by default", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openApp(browser, session, { width: 1440, height: 900 });
    try {
      await goto(page, PAGES[0][1]);
      const g = await geometry(page);
      expect(g.orbPosition).toBe("fixed");
      expect(g.orbParentIsBody).toBe(true);
      expect(g.orb!.right).toBeCloseTo(g.innerWidth - 24, 0);
      expect(g.orb!.bottom).toBeCloseTo(g.innerHeight - 24, 0);
      // It stays put when the document is scrolled (it cannot be, which is the point).
      const before = g.orb;
      await tryScroll(page);
      expect((await geometry(page)).orb).toEqual(before);
    } finally {
      await context.close();
    }
  });

  test("a click opens the Copilot, a drag does not, and the dropped spot is remembered after a reload", async ({
    browser,
  }) => {
    const session = await signIn();
    const { context, page } = await openApp(browser, session, { width: 1440, height: 900 });
    try {
      await goto(page, PAGES[0][1]);
      // Drag to the top-left quadrant: the panel must not open.
      await dragOrb(page, { x: 300, y: 200 });
      const dropped = (await orb(page).boundingBox())!;
      expect(Math.round(dropped.x + dropped.width / 2)).toBeCloseTo(300, -1);
      expect(Math.round(dropped.y + dropped.height / 2)).toBeCloseTo(200, -1);
      await expect(page.getByTestId("copilot-panel")).toHaveCount(0);
      // Reload: the same spot.
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect(orb(page)).toBeAttached({ timeout: 60_000 });
      await page.waitForTimeout(800);
      const reloaded = (await orb(page).boundingBox())!;
      expect(Math.round(reloaded.x)).toBeCloseTo(Math.round(dropped.x), 0);
      expect(Math.round(reloaded.y)).toBeCloseTo(Math.round(dropped.y), 0);
      // A click opens it.
      await page.mouse.click(reloaded.x + reloaded.width / 2, reloaded.y + reloaded.height / 2);
      await expect(page.getByTestId("copilot-panel")).toBeVisible();
    } finally {
      await context.close();
    }
  });

  test("cannot be dragged off screen, and comes back inside when the window shrinks", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openApp(browser, session, { width: 1440, height: 900 });
    try {
      await goto(page, PAGES[0][1]);
      // Drag far past the bottom-right corner: the orb stops at the window's edge.
      await dragOrb(page, { x: 5000, y: 5000 });
      let box = (await orb(page).boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(1440);
      expect(box.y + box.height).toBeLessThanOrEqual(900);
      expect(box.x).toBeGreaterThanOrEqual(0);
      // Shrink the window: the saved spot is pulled inside.
      await page.setViewportSize({ width: 600, height: 500 });
      await page.waitForTimeout(500);
      box = (await orb(page).boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(600);
      expect(box.y + box.height).toBeLessThanOrEqual(500);
    } finally {
      await context.close();
    }
  });

  test("a spot saved off screen is corrected on load", async ({ browser }) => {
    const session = await signIn();
    // The key is per person; the signed-in QA user's id is stable for this seed.
    const { context, page } = await openApp(browser, session, { width: 1024, height: 600 }, () => {
      for (const key of Object.keys(localStorage)) {
        if (key.startsWith("plane:copilot:launcher-geometry")) {
          localStorage.setItem(key, JSON.stringify({ x: 9000, y: 9000 }));
        }
      }
    });
    try {
      await goto(page, PAGES[0][1]);
      const box = (await orb(page).boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.y).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(1024);
      expect(box.y + box.height).toBeLessThanOrEqual(600);
    } finally {
      await context.close();
    }
  });

  test("drags by touch on a phone and stays inside the window", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openApp(browser, session, { width: 390, height: 844 });
    try {
      await goto(page, PAGES[0][1]);
      const box = (await orb(page).boundingBox())!;
      // A phone has no 24px margin under the orb's default spot: it is 24px from each edge.
      expect(Math.round(box.x + box.width)).toBe(390 - 24);
      expect(Math.round(box.y + box.height)).toBe(844 - 24);
      // Touch drag towards the top-left.
      const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
      const to = { x: 60, y: 120 };
      const client = await context.newCDPSession(page);
      await client.send("Input.dispatchTouchEvent", {
        type: "touchStart",
        touchPoints: [{ x: from.x, y: from.y }],
      });
      for (let step = 1; step <= 8; step++) {
        await client.send("Input.dispatchTouchEvent", {
          type: "touchMove",
          touchPoints: [{ x: from.x + ((to.x - from.x) * step) / 8, y: from.y + ((to.y - from.y) * step) / 8 }],
        });
      }
      await client.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
      await page.waitForTimeout(400);
      const moved = (await orb(page).boundingBox())!;
      expect(Math.round(moved.x + moved.width / 2)).toBeCloseTo(to.x, -1);
      expect(Math.round(moved.y + moved.height / 2)).toBeCloseTo(to.y, -1);
      await expect(page.getByTestId("copilot-panel")).toHaveCount(0);
      expect(moved.x).toBeGreaterThanOrEqual(0);
      expect(moved.y).toBeGreaterThanOrEqual(0);
      expect(moved.x + moved.width).toBeLessThanOrEqual(390);
      expect(moved.y + moved.height).toBeLessThanOrEqual(844);
    } finally {
      await context.close();
    }
  });
});

/** Whether the panel is a floating window (true) or a docked side panel (false). */
const isFloating = (page: Page) =>
  page.evaluate(() => document.querySelector('[data-testid="copilot-panel"]')!.className.includes("rounded-lg"));

/**
 * The Copilot's frame (floating or docked), opened at `width`. The mode is the
 * person's server-side setting, so it is whatever the previous test left: the
 * panel's own toggle switches it, and the saved width below the minimum is
 * raised to it on load.
 */
async function openCopilot(page: Page, mode: "floating" | "docked", width: number) {
  await page.evaluate((savedWidth) => {
    localStorage.setItem(
      "plane:copilot:window-geometry",
      JSON.stringify({ x: 100, y: 60, width: savedWidth, height: Math.max(320, 400) })
    );
    localStorage.setItem("plane:copilot:docked-width", String(savedWidth));
  }, width);
  await orb(page).click();
  await expect(page.getByTestId("copilot-panel")).toBeVisible();
  await page.waitForTimeout(500);
  // The mode is whatever the previous test left (a server-side setting): switch it
  // only when it is not the one this test asks for, then wait for the switch.
  if ((await isFloating(page)) !== (mode === "floating")) {
    await page.evaluate(() => document.querySelector('[data-testid="copilot-mode-toggle"]')!.click());
  }
  await expect.poll(() => isFloating(page), { timeout: 15_000 }).toBe(mode === "floating");
  await expect
    .poll(() =>
      page.evaluate(() =>
        Math.round(document.querySelector('[data-testid="copilot-panel"]')!.getBoundingClientRect().width)
      )
    )
    .toBeGreaterThanOrEqual(380);
  // The header folds its icons to fit after the panel's layout is final; wait for
  // the row to stop overflowing (or to settle when it cannot) and the chat to load.
  await expect
    .poll(
      () =>
        page.evaluate(() => {
          const header = document.querySelector('[data-testid="copilot-panel"] header');
          if (!header || header.scrollWidth <= header.clientWidth + 1) return "fits";
          const labels = Array.from(header.querySelectorAll("button"))
            .map((b) => b.getAttribute("aria-label"))
            .join(", ");
          return `overflows: cw=${header.clientWidth} sw=${header.scrollWidth} [${labels}]`;
        }),
      { message: "the Copilot header settles on one row" }
    )
    .toBe("fits");
  await page.waitForTimeout(500);
}

/** Every header control and Send: inside the frame and the element hit at its centre. */
const frameControls = (page: Page) =>
  page.evaluate(() => {
    const frame = document.querySelector('[data-testid="copilot-panel"]')!;
    const header = frame.querySelector("header")!;
    const fr = frame.getBoundingClientRect();
    const describe = (el: Element) => {
      const r = el.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return {
        label: el.getAttribute("aria-label") ?? el.textContent?.trim().slice(0, 30) ?? "",
        inside:
          r.left >= fr.left - 0.5 && r.right <= fr.right + 0.5 && r.top >= fr.top - 0.5 && r.bottom <= fr.bottom + 0.5,
        hit: hit === el || el.contains(hit) || (hit !== null && hit.contains(el)),
      };
    };
    const send = Array.from(frame.querySelectorAll("button")).find((b) => /^Send$|^Stop$/.test(b.textContent.trim()));
    return {
      width: Math.round(fr.width),
      height: Math.round(fr.height),
      overflow: header.scrollWidth > header.clientWidth + 1,
      header: Array.from(header.querySelectorAll("button")).map(describe),
      send: send ? describe(send) : null,
      more: header.querySelector('[data-testid="copilot-header-more"]') !== null,
    };
  });

test.describe("the Copilot frame", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  for (const mode of ["floating", "docked"] as const) {
    for (const width of [380, 480, 720]) {
      test(`${mode} at ${width}px: every header control and Send are inside the frame and reachable`, async ({
        browser,
      }) => {
        const session = await signIn();
        const { context, page } = await openApp(browser, session, { width: 1440, height: 900 });
        try {
          await goto(page, PAGES[0][1]);
          await openCopilot(page, mode, width);
          const c = await frameControls(page);
          expect(c.width).toBeGreaterThanOrEqual(380);
          if (mode === "floating") expect(c.height).toBeGreaterThanOrEqual(320);
          expect(c.overflow, `header overflows: ${c.header.map((h) => h.label).join(" | ")}`).toBe(false);
          expect(c.header.length).toBeGreaterThan(0);
          for (const control of c.header) {
            expect(control.inside, `${control.label} inside the frame`).toBe(true);
            expect(control.hit, `${control.label} is hit at its centre`).toBe(true);
            expect(control.label, `${control.label} has an accessible name`).not.toBe("");
          }
          // Close, minimise and the dock toggle are always visible.
          const labels = c.header.map((h) => h.label);
          expect(labels).toContain("Close copilot");
          expect(labels).toContain("Minimize copilot");
          expect(labels.some((l) => l === "Dock the copilot" || l === "Float the copilot")).toBe(true);
          expect(c.send?.inside).toBe(true);
          expect(c.send?.hit).toBe(true);
          // Whatever is folded into "more" is reachable from a portal menu with a name.
          if (c.more) {
            const items = await page.evaluate(() => {
              document.querySelector('[data-testid="copilot-header-more"]')!.click();
              return true;
            });
            expect(items).toBe(true);
            const menu = page.locator('[role="menu"]');
            await expect(menu).toBeVisible();
            const inPortal = await page.evaluate(
              () =>
                !document
                  .querySelector('[data-testid="copilot-panel"]')!
                  .contains(document.querySelector('[role="menu"]'))
            );
            expect(inPortal).toBe(true);
            const labelsInMenu = await menu.locator('[role="menuitem"]').allInnerTexts();
            expect(labelsInMenu.length).toBeGreaterThan(0);
            for (const label of labelsInMenu) expect(label.trim()).not.toBe("");
            await page.keyboard.press("Escape");
          }
        } finally {
          await context.close();
        }
      });
    }

    test(`${mode}: resizing below the minimum stops at 380px`, async ({ browser }) => {
      const session = await signIn();
      const { context, page } = await openApp(browser, session, { width: 1440, height: 900 });
      try {
        await goto(page, PAGES[0][1]);
        await openCopilot(page, mode, 480);
        const handle =
          mode === "floating" ? page.getByTestId("copilot-resize-handle") : page.getByTestId("copilot-dock-resize");
        const box = (await handle.boundingBox())!;
        // Floating: drag the corner handle up and left (smaller). Docked on the right: drag the
        // inner (left) edge to the right (narrower).
        const target = mode === "floating" ? { x: box.x - 900, y: box.y - 900 } : { x: box.x + 900, y: box.y };
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        await page.mouse.down();
        for (let step = 1; step <= 10; step++) {
          await page.mouse.move(
            box.x + box.width / 2 + ((target.x - box.x - box.width / 2) * step) / 10,
            box.y + box.height / 2 + ((target.y - box.y - box.height / 2) * step) / 10
          );
        }
        await page.mouse.up();
        await page.waitForTimeout(300);
        const c = await frameControls(page);
        expect(c.width).toBe(380);
        if (mode === "floating") expect(c.height).toBe(320);
        expect(c.overflow).toBe(false);
      } finally {
        await context.close();
      }
    });

    test(`${mode}: a size saved below the minimum is raised on load`, async ({ browser }) => {
      const session = await signIn();
      const { context, page } = await openApp(browser, session, { width: 1440, height: 900 }, () => {
        localStorage.setItem(
          "plane:copilot:window-geometry",
          JSON.stringify({ x: 10, y: 10, width: 200, height: 100 })
        );
        localStorage.setItem("plane:copilot:docked-width", "200");
      });
      try {
        await goto(page, PAGES[0][1]);
        await openCopilot(page, mode, 200);
        const c = await frameControls(page);
        expect(c.width).toBe(380);
        if (mode === "floating") expect(c.height).toBe(320);
      } finally {
        await context.close();
      }
    });
  }

  test("on a phone the Copilot is full screen and the orb sits above the safe area", async ({ browser }) => {
    const session = await signIn();
    const { context, page } = await openApp(browser, session, { width: 390, height: 844 });
    try {
      await goto(page, PAGES[0][1]);
      await page.evaluate(() => document.querySelector('[data-testid="copilot-launcher"]')!.click());
      await expect(page.getByTestId("copilot-panel")).toBeVisible();
      const frame = await page.getByTestId("copilot-panel").boundingBox();
      expect(frame!.width).toBe(390);
      expect(frame!.height).toBe(844);
      const c = await frameControls(page);
      expect(c.overflow, `header overflows: ${c.header.map((h) => h.label).join(" | ")}`).toBe(false);
      for (const control of c.header) {
        expect(control.inside, `${control.label} inside`).toBe(true);
        expect(control.hit, `${control.label} hit`).toBe(true);
      }
      // No dock toggle on a phone: the Copilot is always full screen there.
      expect(c.header.map((h) => h.label)).not.toContain("Float the copilot");
      expect(c.header.map((h) => h.label)).not.toContain("Dock the copilot");
      // The orb waits until the panel closes, then sits 24px from the corner (the safe area).
      await page.getByRole("button", { name: "Close copilot" }).click();
      await expect(orb(page)).toBeInViewport();
      const box = (await orb(page).boundingBox())!;
      expect(Math.round(box.x + box.width)).toBe(390 - 24);
      expect(Math.round(box.y + box.height)).toBe(844 - 24);
    } finally {
      await context.close();
    }
  });
});

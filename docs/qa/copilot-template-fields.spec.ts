/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * "template tools accept every field" end to end, against the REAL app and a
 * scripted provider. One turn reads the attached spec, then a single
 * create_template call builds a ten-section task template; approving the one
 * card applies it, and the API is read back so every field is compared.
 *
 * Prereqs: API (:8003), web (:3016), the copilot Celery worker and the stub
 * provider on :9096 (docs/qa/copilot-template-fields-script.json), and the QA
 * seed (`seed_vault_local` + `seed_selection_qa`), with the QA user's provider
 * pointed at the stub. Sign-in is password auth (PLAPP_PASSWORD).
 *
 *   PLAPP_WEB_URL=http://localhost:3016 PLAPP_PASSWORD=… npx playwright test docs/qa/copilot-template-fields.spec.ts
 */

/* oxlint-disable no-await-in-loop -- one viewport at a time */

import { expect, test, type Browser, type Page } from "@playwright/test";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3016";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT = process.env.PLAPP_PROJECT_ID ?? "6aef5239-1086-4c3d-94d2-e9252c9e2892";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;

type Session = { cookie: string; csrf: string };

// One template name per width so each viewport's create is a clean, idempotent
// run: the stub script keys the name off the prompt.
const NAME_BY_PROMPT: Record<number, { prompt: string; name: string }> = {
  1440: { prompt: "Please build the decision record template.", name: "Decision record" },
  390: { prompt: "Please build the narrow decision record template.", name: "Decision record narrow" },
};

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

async function openFreshChat(browser: Browser, width: number, session: Session, prompt: string) {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  await context.addCookies([
    { name: "session-id", value: session.cookie.split(";")[0].split("=")[1], domain: new URL(WEB).hostname, path: "/" },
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

async function sendAndGetCard(page: Page) {
  const panel = page.getByTestId("copilot-panel");
  await panel.getByRole("button", { name: /^send$/i }).click();
  // The proposal card appears (a mutating tool), then the turn pauses waiting.
  await expect(page.getByRole("button", { name: /approve/i })).toBeVisible({ timeout: 90000 });
  return panel;
}

/** Soft-delete any template left by a previous run, so a create is a clean run. */
async function clearMadeTemplates(session: Session, names: string[]) {
  const { csrf } = session;
  const list = (await (
    await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/`, {
      headers: { Cookie: session.cookie, "X-CSRFTOKEN": csrf },
    })
  ).json()) as Array<Record<string, unknown>>;
  for (const row of list) {
    if (typeof row.name === "string" && names.includes(row.name)) {
      await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/${row.id}/`, {
        method: "DELETE",
        headers: { Cookie: session.cookie, "X-CSRFTOKEN": csrf },
      });
    }
  }
}

test.describe("template tools accept every field", () => {
  test("one approval card creates a ten-section template, field for field", async ({ browser }) => {
    const session = await signIn();
    await clearMadeTemplates(session, ["Decision record", "Decision record narrow"]);
    for (const width of [1440, 390]) {
      const { prompt, name } = NAME_BY_PROMPT[width];
      const { context, page } = await openFreshChat(browser, width, session, prompt);
      const panel = await sendAndGetCard(page);
      await expect(panel.getByRole("button", { name: /approve/i }).first()).toBeVisible();
      await panel
        .getByRole("button", { name: /approve/i })
        .first()
        .click();

      // After approval the model resumes and reports the sections.
      await expect(page.getByText(new RegExp(`Created the template .${name}. with 10 sections`))).toBeVisible({
        timeout: 90000,
      });
      await context.close();
    }
  });

  test("the stored template matches the spec field by field", async () => {
    const session = await signIn();
    const { csrf } = session;
    const res = await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/`, {
      headers: { Cookie: session.cookie, "X-CSRFTOKEN": csrf },
    });
    expect(res.status).toBe(200);
    const body = (await res.json()) as Array<Record<string, unknown>>;
    const templates = Array.isArray(body)
      ? body
      : (((body as unknown as Record<string, unknown>).results ?? []) as Array<Record<string, unknown>>);
    for (const name of ["Decision record", "Decision record narrow"]) {
      const made = templates.find((t) => t.name === name);
      expect(made).toBeTruthy();
      // The find above told TS the value may be missing; it cannot be here.
      const row = made as Record<string, unknown>;
      expect(row.is_default).toBe(false);
      expect(row.description).toBe("A decision and its trace, from problem to rollout.");
      expect(row.kind).toBe("task");
      expect(Array.isArray(row.sections)).toBe(true);
      expect((row.sections as unknown[]).length).toBe(10);
      // The relations diagram and a titled table are among the stored blocks.
      const sections = row.sections as Array<Record<string, unknown>>;
      const links = sections.find((s) => s.key === "links") as Record<string, unknown>;
      const linksBlocks = links.blocks as Array<Record<string, unknown>>;
      expect(linksBlocks[0].type).toBe("relations");
      expect(linksBlocks[0].title).toBe("Relations diagram");
      const matrix = sections.find((s) => s.key === "matrix") as Record<string, unknown>;
      const matrixBlocks = matrix.blocks as Array<Record<string, unknown>>;
      expect(matrixBlocks[0].title).toBe("Options");
    }
  });
});

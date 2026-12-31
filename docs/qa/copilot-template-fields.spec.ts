/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * "template tools accept every field" end to end, against the REAL app and a
 * scripted provider. One spec file (docs/qa/copilot-template-fields-spec.json)
 * is attached through the chat's attach button and, in one approval card, the
 * model runs a single create_template that builds the ten-section template. The
 * stored template is then compared with that same file field by field, at 1440
 * and 390.
 *
 * Prereqs: API, web, the copilot Celery worker and the stub provider
 * (docs/qa/stub_provider.py --script docs/qa/copilot-template-fields-script.json),
 * and the QA seed with the QA user's provider pointed at the stub. The spec has
 * one source: the stub serves its ``arguments_from`` file, never a pasted copy.
 *
 *   PLAPP_WEB_URL=http://localhost:3016 PLAPP_PASSWORD=… \
 *   PLAPP_PROJECT_ID=<project id> npx playwright test docs/qa/copilot-template-fields.spec.ts
 */

/* oxlint-disable no-await-in-loop -- one viewport at a time */

import { expect, test, type Browser, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const WEB = process.env.PLAPP_WEB_URL ?? "http://localhost:3016";
const STUB = process.env.PLAPP_STUB_URL ?? "http://127.0.0.1:9096";
const WORKSPACE = process.env.PLAPP_WORKSPACE ?? "qa-workspace";
const PROJECT = process.env.PLAPP_PROJECT_ID ?? "";
const EMAIL = process.env.PLAPP_EMAIL ?? "qa@example.com";
const PASSWORD = process.env.PLAPP_PASSWORD ?? "QaPass123!";
const WORKSPACE_URL = `${WEB}/${WORKSPACE}/projects/`;
const SPEC_PATH = path.resolve(process.cwd(), "docs/qa/copilot-template-fields-spec.json");

type Session = { cookie: string; csrf: string };

/** Order-insensitive JSON canonicalisation, for comparing two parsed docs field by field. */
function canon(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canon).join(",")}]`;
  if (value && typeof value === "object") {
    const keys = Object.keys(value as Record<string, unknown>).toSorted();
    return `{${keys
      .map((key) => `${JSON.stringify(key)}:${canon((value as Record<string, unknown>)[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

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
  const csrf = list.find((cookie) => cookie.startsWith("csrftoken=")) ?? `csrftoken=${csrf_token}`;
  if (!session) throw new Error(`Sign-in failed (HTTP ${res.status})`);
  return { cookie: `${session}; ${csrf}`, csrf: csrf.slice("csrftoken=".length) };
}

async function openFreshChat(browser: Browser, width: number, session: Session) {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  await context.addCookies([
    {
      name: "session-id",
      value: session.cookie.split(";")[0].split("=")[1],
      domain: new URL(WEB).hostname,
      path: "/",
    },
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
  return { context, page, panel };
}

async function attachSpecAndApprove(page: Page, panel: ReturnType<Page["getByTestId"]>, prompt: string) {
  // Attach the spec through the chat's real attach button (the hidden file input).
  await panel.locator('input[type="file"]').setInputFiles(SPEC_PATH);
  await expect(panel.getByTestId("copilot-attachments")).toContainText("copilot-template-fields-spec.json", {
    timeout: 20000,
  });

  const box = panel.locator('textarea[placeholder^="Ask the copilot"]').first();
  await box.fill(prompt);
  await panel.getByRole("button", { name: /^send$/i }).click();

  const approve = panel.getByRole("button", { name: /approve/i }).first();
  await expect(approve).toBeVisible({ timeout: 90000 });
  await approve.click();
  await expect(panel.getByText(/is ready to approve with 10 sections/)).toBeVisible({
    timeout: 90000,
  });
}

/** Soft-delete a template left by an earlier run, so a create is a clean run. */
async function clearMadeTemplate(session: Session) {
  const list = (await (
    await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/`, {
      headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf },
    })
  ).json()) as Array<Record<string, unknown>>;
  for (const row of list) {
    if (row.name === "Decision record") {
      await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/${row.id}/`, {
        method: "DELETE",
        headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf },
      });
    }
  }
}

test("one approval card creates the template from the spec, field for field", async ({ browser }) => {
  expect(PROJECT, "set PLAPP_PROJECT_ID to the seeded QA project").toBeTruthy();
  const spec = JSON.parse(fs.readFileSync(SPEC_PATH, "utf8")) as Record<string, unknown>;
  const session = await signIn();

  for (const width of [1440, 390]) {
    await clearMadeTemplate(session);
    const { context, page, panel } = await openFreshChat(browser, width, session);
    await attachSpecAndApprove(page, panel, "Please build the decision record template from the spec.");
    await context.close();

    // The whole spec content reached the stub: the model read the attached file
    // with read_attachment and handed that text to create_template, so the text
    // the stub received parses to exactly the spec file on disk.
    const served = (await (await fetch(`${STUB}/v1/last-spec`)).json()) as { text: string };
    expect(JSON.parse(served.text)).toEqual(spec);

    // Everything the template itself carries, read back from the API and
    // compared with the spec file that was attached and used.
    const templates = (await (
      await fetch(`${WEB}/api/workspaces/${WORKSPACE}/projects/${PROJECT}/templates/`, {
        headers: { Cookie: session.cookie, "X-CSRFTOKEN": session.csrf },
      })
    ).json()) as Array<Record<string, unknown>>;
    const made = templates.find((row) => row.name === "Decision record");
    expect(made).toBeTruthy();
    const row = made as Record<string, unknown>;

    // Everything the template itself carries, read back from the API and
    // compared with the spec file that was attached and used.
    expect(row.kind).toBe(spec.kind);
    expect(row.description).toBe(spec.description);
    expect(row.rules).toBe(spec.rules);
    expect(row.icon).toBe(spec.icon);
    expect(Number(row.sort_order)).toBe(Number(spec.sort_order));
    expect(row.is_default).toBe(spec.is_default);

    const specSections = spec.sections as Array<Record<string, unknown>>;
    const storedSections = row.sections as Array<Record<string, unknown>>;
    expect(storedSections.length).toBe(specSections.length);
    for (const specSection of specSections) {
      const stored = storedSections.find((section) => section.key === specSection.key);
      expect(stored, `section ${specSection.key}`).toBeTruthy();
      for (const field of ["key", "heading", "placeholder", "prompt", "source", "collector"]) {
        expect((stored as Record<string, unknown>)[field]).toBe(specSection[field]);
      }
      expect(canon((stored as Record<string, unknown>).blocks)).toBe(canon(specSection.blocks));
      expect(canon((stored as Record<string, unknown>).rules)).toBe(canon(specSection.rules));
    }
  }
});

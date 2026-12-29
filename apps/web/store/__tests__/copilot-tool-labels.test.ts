/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";

import en from "../../../../packages/i18n/src/locales/en/copilot.json";
import de from "../../../../packages/i18n/src/locales/de/copilot.json";
import ja from "../../../../packages/i18n/src/locales/ja/copilot.json";
import { formatEnglish, t } from "../../components/copilot/__tests__/test-i18n";
import { clientStep, lookupLabel, readTarget, stepLine, toolLabel } from "../copilot-tool-labels";

/** Every string in the English copilot locale, with its dotted path. */
function templates(): { path: string; template: string }[] {
  const out: { path: string; template: string }[] = [];
  const walk = (node: unknown, path: string) => {
    if (node && typeof node === "object") {
      for (const [key, value] of Object.entries(node as Record<string, unknown>)) walk(value, `${path}.${key}`);
    } else if (typeof node === "string") {
      out.push({ path, template: node });
    }
  };
  walk(en, "copilot");
  return out;
}

const PLACEHOLDER = /\{\s*(\w+)\s*(?:,|\})/g;

/** The placeholder names a template asks for. */
const placeholders = (template: string) => [...template.matchAll(PLACEHOLDER)].map((match) => match[1]);

/** Format a template with a value for every placeholder it has. */
function fill(template: string): string {
  const params: Record<string, unknown> = {};
  for (const name of placeholders(template)) params[name] = template.includes(`{${name}, plural`) ? 3 : "a value";
  return formatEnglish(template, params);
}

const UUID = "7dad219a-6a4b-4b4c-9a1a-0d4e0e0d2f21";

/** A translator over a locale file, formatting the ICU the copilot uses. */
function translatorFor(locale: unknown, language: string) {
  return (key: string, params?: Record<string, unknown>): string => {
    let node: unknown = locale;
    for (const part of key.split(".")) {
      if (node && typeof node === "object" && part in (node as Record<string, unknown>)) {
        node = (node as Record<string, unknown>)[part];
      } else {
        return key;
      }
    }
    if (typeof node !== "string") return key;
    const plural = node.replace(/\{count, plural, (.*)\}/, (_match, body: string) => {
      const count = Number(params?.count ?? 0);
      const category = new Intl.PluralRules(language).select(count);
      const forms = Object.fromEntries([...body.matchAll(/(\w+)\{([^}]*)\}/g)].map((m) => [m[1], m[2]]));
      return (forms[category] ?? forms.other ?? "").replace("#", String(count));
    });
    return plural.replace(/\{(\w+)\}/g, (_match, name: string) => String(params?.[name] ?? ""));
  };
}

describe("copilot tool labels", () => {
  it("names a tool in English, never its machine name", () => {
    expect(toolLabel(t, "move_work_items")).toBe("Moving work items");
    expect(toolLabel(t, "read_page")).toBe("Read page");
    // An unknown tool still reads as words, with no underscore left to see.
    expect(toolLabel(t, "frobnicate_widgets")).toBe("frobnicate widgets");
    expect(toolLabel(t, "frobnicate_widgets")).not.toContain("_");
  });

  it("names the module page tools in English, never their machine names", () => {
    expect(toolLabel(t, "get_module_page")).toBe("Read module page");
    expect(toolLabel(t, "create_module_page")).toBe("Creating module page");
    expect(toolLabel(t, "link_module_page")).toBe("Linking module page");
    expect(toolLabel(t, "unlink_module_page")).toBe("Unlinking module page");
    for (const tool of ["get_module_page", "create_module_page", "link_module_page", "unlink_module_page"]) {
      expect(stepLine(t, { tool, arguments: {} })).not.toContain("_");
    }
  });

  it("names the reply-to-thread tool and lists threads in the target kind", () => {
    expect(toolLabel(t, "reply_to_thread")).toBe("Replying to thread");
    expect(stepLine(t, { tool: "reply_to_thread", arguments: {} })).not.toContain("_");
    expect(lookupLabel(t, { tool: "reply_to_thread", arguments: {} })).toBe("Replying to thread: comment thread");
  });

  it("never raises and never leaves a placeholder for any tool value", () => {
    for (const tool of [undefined, null, 42, "", "  ", "a", "x".repeat(300)]) {
      const label = toolLabel(t, tool as never);
      expect(typeof label).toBe("string");
      expect(label).not.toContain("{");
      expect(label).not.toContain("_");
    }
    expect(toolLabel(undefined, "read_page")).toBe("read page");
  });

  it("builds a target-aware line from the call's own arguments", () => {
    expect(stepLine(t, { tool: "move_work_items", arguments: { work_item_ids: ["a", "b", "c"] } })).toBe(
      "Looked up 3 work items"
    );
    expect(stepLine(t, { tool: "read_page", arguments: { page_id: UUID } })).toBe("Looked up page");
    expect(stepLine(t, { tool: "search_work_items", arguments: { query: "renewals" } })).toBe(
      "Searched for “renewals” in work item"
    );
  });

  it("shows the name the arguments already carry", () => {
    expect(stepLine(t, { tool: "create_page", arguments: { name: "Renewals policy" } })).toBe(
      "Looked up the page “Renewals policy”"
    );
    expect(readTarget({ tool: "vault_read_file", arguments: { path: "/Specs/Tenancy.md" } })).toEqual({
      kind: "vault_file",
      name: "Tenancy.md",
    });
  });

  it("degrades to the bare tool label when arguments name nothing", () => {
    expect(stepLine(t, { tool: "move_work_items", arguments: {} })).toBe("Looked up work item");
    expect(stepLine(t, { tool: "frobnicate_widgets" })).toBe("Looked up work item");
    expect(stepLine(t, { tool: "move_work_items" })).toBe("Looked up work item");
    // No tool at all is a bug, not a filler: the line is empty so the caller skips it.
    expect(stepLine(t, { tool: "" })).toBe("");
    expect(stepLine(t, undefined as never)).toBe("");
  });

  it("keeps one line, ≤100 characters, no raw UUID and no underscore", () => {
    const calls = [
      { tool: "move_work_items", arguments: { work_item_ids: Array.from({ length: 40 }, (_, i) => `i${i}`) } },
      { tool: "search_work_items", arguments: { query: "x".repeat(300) } },
      { tool: "read_page", arguments: { page_id: UUID } },
      { tool: "create_work_items", arguments: { items: [{ name: UUID }] } },
      { tool: "vault_read_file", arguments: { path: `/Specs/${UUID}/design.md` } },
      { tool: "describe", arguments: { entity: "work_item", id: UUID } },
      { tool: "get", arguments: { entity: "page", id: UUID } },
      { tool: "frobnicate_widgets" },
    ];
    for (const call of calls) {
      const line = stepLine(t, call);
      expect(line.length, line).toBeLessThanOrEqual(100);
      expect(line).not.toContain(UUID);
      expect(line).not.toContain("_");
      expect(line).not.toContain("{");
      expect(line).not.toContain("\n");
    }
  });

  it("labels a looked-up entry with its action and its target", () => {
    expect(lookupLabel(t, { tool: "move_work_items", arguments: { work_item_ids: ["a", "b"] } })).toBe(
      "Moving work items: 2 work items"
    );
    expect(lookupLabel(t, { tool: "read_page", arguments: {} })).toBe("Read page: page");
    expect(lookupLabel(t, { tool: "frobnicate_widgets" })).toBe("frobnicate widgets");
  });

  it("renders a client-started step in the user's language", () => {
    expect(clientStep(t, "proposing_a_change")).toBe("Proposing a change");
    expect(clientStep(t, "proposing_a_plan", { count: 3 })).toBe("Proposing a plan of 3 steps");
    expect(clientStep(t, "applying_decision")).toBe("Applying your decision…");
    // An unknown key is a bug: no filler, the caller skips the empty line.
    expect(clientStep(t, "no_such_step")).toBe("");
  });

  it("never emits a filler caption (no 'looking up', no 'Working…')", () => {
    // The coverage gate: an unresolved caption is the tool's plain action and
    // target — never a generic placeholder of any spelling.
    const banned = /looking something up|working…/i;
    for (const call of [
      { tool: "move_work_items", arguments: { work_item_ids: ["a", "b"] } },
      { tool: "read_page", arguments: {} },
      { tool: "frobnicate_widgets" },
      { tool: undefined, arguments: undefined },
    ]) {
      expect(lookupLabel(t, call)).not.toMatch(banned);
      expect(stepLine(t, call)).not.toMatch(banned);
    }
    expect(clientStep(t, "no_such_step")).not.toMatch(banned);
    expect(clientStep(t, "proposing_a_change")).not.toMatch(banned);
  });

  it("reads the target kind from the call's arguments", () => {
    expect(readTarget({ tool: "move_work_items", arguments: { work_item_ids: ["a"] } })).toEqual({
      kind: "work_item",
    });
    expect(readTarget({ tool: "get", arguments: { entity: "page", id: UUID } })).toEqual({ kind: "page" });
    expect(readTarget({ tool: "open_page" })?.kind).toBe("page");
    expect(readTarget({ tool: "search_work_items", arguments: { query: "renewals" } })).toEqual({
      kind: "work_item",
      name: "renewals",
      query: true,
    });
    expect(readTarget({ tool: "do_something" })).toBeNull();
    expect(readTarget({})).toBeNull();
    expect(readTarget(undefined)).toBeNull();
  });

  it("never raises on a broken call or a broken translator", () => {
    const broken = { tool: "move_work_items", arguments: null } as never;
    expect(stepLine(t, broken)).toBe("Looked up work item");
    expect(() => readTarget(broken)).not.toThrow();
    const throwing = (() => {
      throw new Error("boom");
    }) as never;
    expect(stepLine(throwing, { tool: "read_page" })).toBe("read page");
    // A translator that always fails still leaves the tool's own words.
    expect(lookupLabel(throwing, { tool: "read_page" })).toBe("read page: item");
    expect(clientStep(throwing, "proposing_a_change")).toBe("");
  });

  it("gives every step_tools line a verb and a bare noun, in every locale", () => {
    const tools = (en as { copilot: { step_tools: Record<string, string> } }).copilot.step_tools;
    // One verb plus one noun, so a line reads as an action, not a sentence the
    // translators had to invent again for every tool.
    expect(tools.move_work_items).toBe("Moving work items");
    for (const { path, template } of templates()) {
      if (!path.includes(".step_tools.")) continue;
      // A step_tools value is plain text (already assembled), never a template.
      expect(template, path).not.toMatch(/\{\w+\}/);
    }
  });

  it("keeps a non-English line free of ids, underscores and placeholders too", () => {
    const calls = [
      { tool: "move_work_items", arguments: { work_item_ids: [UUID, "b"] } },
      { tool: "read_page", arguments: { page_id: UUID } },
      { tool: "get_work_item", arguments: { identifier: UUID } },
      { tool: "search_pages", arguments: { query: "renewals" } },
    ];
    for (const [locale, language] of [
      [de, "de"],
      [ja, "ja"],
    ] as const) {
      const tr = translatorFor(locale, language);
      for (const call of calls) {
        for (const line of [stepLine(tr, call), lookupLabel(tr, call)]) {
          expect(line, line).not.toContain(UUID);
          expect(line).not.toContain("_");
          expect(line).not.toMatch(/\{\w+\}/);
          expect(line.length).toBeLessThanOrEqual(100);
        }
      }
    }
  });

  it("fills every English copilot template without leaving a placeholder behind", () => {
    for (const { path, template } of templates()) {
      expect(fill(template), path).not.toMatch(/\{\s*\w+\s*[,}]/);
    }
  });
});

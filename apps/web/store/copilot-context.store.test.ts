/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it } from "vitest";
import {
  CopilotContextStore,
  COPILOT_CONTEXT_CHAR_BUDGET,
  applyBudget,
  mergeScreenContext,
  orderItems,
} from "./copilot-context.store";

const workItem = (id = "wi-1", extra: Record<string, unknown> = {}) => ({
  type: "work_item" as const,
  id,
  title: `Login ${id}`,
  summary: { identifier: "OWNIT-12", state: "in-progress", priority: "high", ...extra },
});

const project = (id = "p-1") => ({
  type: "project" as const,
  id,
  title: "Ownit",
  summary: { name: "Ownit", identifier: "OWNIT" },
});

const vaultFile = (id = "f-1", extra: Record<string, unknown> = {}) => ({
  type: "vault_file" as const,
  id,
  title: "architecture.md",
  summary: {
    name: "architecture.md",
    project_id: "OWNIT",
    path: "/Specs/architecture.md",
    outline: [{ id: "h1", heading: "Overview", level: 1, size: 120, empty: false }],
    text: "x".repeat(COPILOT_CONTEXT_CHAR_BUDGET),
    total_chars: 100000,
    truncated: true,
    ...extra,
  },
});

const newLayer = (type: "cycles" | "analytics" | "projects_list", id = "n-1") =>
  ({
    cycles: { type: "cycles" as const, id, title: "Active cycles", summary: { count: 2 } },
    analytics: { type: "analytics" as const, id, title: "Analytics", summary: { tab: "overview" } },
    projects_list: { type: "projects_list" as const, id, title: "Projects", summary: { count: 5 } },
  })[type];

describe("orderItems", () => {
  it("sorts most specific first", () => {
    const ordered = orderItems([{ ...project() }, { ...workItem() }]).map((item) => item.type);
    expect(ordered).toEqual(["work_item", "project"]);
  });

  it("orders the new screen layers relative to an open project", () => {
    // cycles and analytics sit above the vault/project layers; the projects list
    // is a workspace-level screen just above the least-specific project.
    const ordered = orderItems([
      { ...project() },
      newLayer("analytics"),
      newLayer("projects_list"),
      newLayer("cycles"),
      { ...workItem() },
    ]).map((item) => item.type);
    expect(ordered).toEqual(["work_item", "cycles", "analytics", "projects_list", "project"]);
  });

  it("keeps the new layer types out of the unknown (rank 99) bucket", () => {
    const ordered = orderItems([newLayer("analytics"), newLayer("cycles"), newLayer("projects_list")]);
    expect(ordered).toHaveLength(3);
  });
});

describe("applyBudget", () => {
  it("drops the least specific items first, never the first", () => {
    const mostSpecific = workItem();
    const leastSpecific = {
      ...project(),
      summary: { name: "Ownit", identifier: "OWNIT", description: "x".repeat(COPILOT_CONTEXT_CHAR_BUDGET) },
    };
    const kept = applyBudget([mostSpecific, leastSpecific]);
    expect(kept).toHaveLength(1);
    expect(kept[0].type).toBe("work_item");
  });

  it("trims the summary of a single oversized item instead of dropping it", () => {
    const oversized = workItem("wi-1", { notes: "n".repeat(COPILOT_CONTEXT_CHAR_BUDGET * 2) });
    const kept = applyBudget([oversized]);
    expect(kept).toHaveLength(1);
    expect(kept[0].id).toBe("wi-1");
  });

  it("keeps a vault_file's path, project and outline while shedding its page text", () => {
    const kept = applyBudget([vaultFile()]);
    expect(kept).toHaveLength(1);
    expect(kept[0].summary.path).toBe("/Specs/architecture.md");
    expect(kept[0].summary.project_id).toBe("OWNIT");
    expect(kept[0].summary.outline).toEqual(vaultFile().summary.outline);
    expect(String(kept[0].summary.text).length).toBeLessThan(COPILOT_CONTEXT_CHAR_BUDGET);
  });

  it("trims a pinned item instead of dropping it when the budget is tight", () => {
    const mostSpecific = workItem();
    const pinnedProject = {
      ...project(),
      pinned: true,
      summary: { name: "Ownit", identifier: "OWNIT", description: "x".repeat(COPILOT_CONTEXT_CHAR_BUDGET) },
    };
    const kept = applyBudget([mostSpecific, pinnedProject]);
    expect(kept.map((item) => item.type)).toEqual(["work_item", "project"]);
    expect(String(kept[1].summary.description).length).toBeLessThan(COPILOT_CONTEXT_CHAR_BUDGET);
  });
});

describe("CopilotContextStore", () => {
  let store: CopilotContextStore;
  beforeEach(() => {
    store = new CopilotContextStore();
  });

  it("registers and unregisters a screen", () => {
    store.register(workItem());
    expect(store.payload.screen).toHaveLength(1);
    store.unregister("work_item:wi-1");
    expect(store.payload.screen).toHaveLength(0);
  });

  it("ref-counts so a shared entity is not dropped while another screen holds it", () => {
    store.register(workItem());
    store.register(workItem());
    store.unregister("work_item:wi-1");
    expect(store.payload.screen).toHaveLength(1);
    store.unregister("work_item:wi-1");
    expect(store.payload.screen).toHaveLength(0);
  });

  it("sorts the sent payload most specific first", () => {
    store.register(project());
    store.register(workItem());
    const types = store.payload.screen.map((item) => item.type);
    expect(types).toEqual(["work_item", "project"]);
  });

  it("keeps the module's page above the module on the Page tab chips", () => {
    // On the module Page tab the route registers the module layer and the
    // embedded page detail registers the page layer; the page is more specific.
    store.register({ type: "module", id: "m-1", title: "Q3 Launch", summary: {} });
    store.register({ type: "page", id: "page-1", title: "Q3 Launch", summary: {} });
    expect(store.chips.map((chip) => chip.type)).toEqual(["page", "module"]);
    expect(store.payload.screen.map((item) => item.type)).toEqual(["page", "module"]);
  });

  it("keeps a pinned item attached after its screen unregisters", () => {
    store.register(workItem());
    store.pinItem("work_item:wi-1");
    store.unregister("work_item:wi-1");
    expect(store.payload.screen.map((item) => item.type)).toContain("work_item");
  });

  it("marks a pinned item in the payload so the server knows it persists", () => {
    store.register(workItem());
    store.pinItem("work_item:wi-1");
    store.unregister("work_item:wi-1");
    expect(store.payload.screen[0].pinned).toBe(true);
  });

  it("tags a pinned chip as a snapshot once its live screen is gone", () => {
    store.register(workItem());
    store.pinItem("work_item:wi-1");
    // While the screen is still live the chip is live data, not a snapshot.
    expect(store.chips[0].snapshotAt).toBeUndefined();

    store.unregister("work_item:wi-1");
    const chip = store.chips.find((entry) => entry.key === "work_item:wi-1");
    expect(chip?.pinned).toBe(true);
    expect(typeof chip?.snapshotAt).toBe("number");

    // Unpinning clears both the snapshot and its timestamp.
    store.unpinItem("work_item:wi-1");
    expect(store.chips.find((entry) => entry.key === "work_item:wi-1")).toBeUndefined();
  });

  it("excludes a removed chip from the next message and clears after", () => {
    store.register(project());
    store.register(workItem());
    store.removeItem("work_item:wi-1");
    expect(store.payload.screen.map((item) => item.type)).toEqual(["project"]);
    store.clearRemoved();
    expect(store.payload.screen.map((item) => item.type)).toEqual(["work_item", "project"]);
  });

  it("prepends the user's text selection", () => {
    store.setTextSelection("rewrite me");
    expect(store.payload.screen[0].type).toBe("text_selection");
    expect(store.payload.screen[0].summary).toEqual({ text: "rewrite me" });
    store.clearTextSelection();
    expect(store.payload.screen).toHaveLength(0);
  });

  it("re-registering a removed entity cancels the one-shot removal", () => {
    store.register(workItem());
    store.removeItem("work_item:wi-1");
    store.register(workItem());
    expect(store.payload.screen.map((item) => item.type)).toEqual(["work_item"]);
  });

  it("carries a background AI draft as its own layer, ahead of the rest", () => {
    store.register(project());
    store.setWritingSurface({
      label: "the page body",
      task: "improve",
      original: "the lease runs out in March",
      document: "Renewal notes",
    });

    const [first] = store.payload.screen;
    expect(first.type).toBe("writing_surface");
    expect(first.title).toBe("the page body");
    expect(first.summary).toMatchObject({
      target: "the page body",
      task: "improve",
      original: "the lease runs out in March",
    });
    // It is a chip the user can remove like any other layer.
    expect(store.chips.some((chip) => chip.key === "writing_surface:draft")).toBe(true);

    store.clearWritingSurface();
    expect(store.payload.screen.some((item) => item.type === "writing_surface")).toBe(false);
  });

  it("never lets a later hand-made selection hijack a waiting AI draft", () => {
    store.setWritingSurface({ label: "the page body", task: "shorten", original: "shorten me" });
    store.setTextSelection("something else I clicked");
    expect(store.payload.screen.map((item) => item.type)).toEqual(["writing_surface"]);
  });
});

describe("mergeScreenContext", () => {
  it("appends mention inputs not already on screen, most specific first", () => {
    const base = [{ ...project() }];
    const merged = mergeScreenContext(base, [
      { type: "work_item", id: "wi-1", title: "Login", identifier: "OWNIT-12", project_id: "p-1" },
    ]);
    expect(merged.map((item) => item.type)).toEqual(["work_item", "project"]);
  });

  it("keeps the live screen entry when a mention duplicates it", () => {
    const base = [{ ...workItem("wi-1", { description_outline: ["x"] }) }];
    const merged = mergeScreenContext(base, [
      { type: "work_item", id: "wi-1", title: "Login", identifier: "OWNIT-12" },
    ]);
    expect(merged).toHaveLength(1);
    // The richer live summary with the description outline survives.
    expect(merged[0].summary.description_outline).toEqual(["x"]);
  });
});

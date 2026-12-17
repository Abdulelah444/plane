/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it } from "vitest";
import { CopilotContextStore, COPILOT_CONTEXT_CHAR_BUDGET, applyBudget, orderItems } from "./copilot-context.store";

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

describe("orderItems", () => {
  it("sorts most specific first", () => {
    const ordered = orderItems([{ ...project() }, { ...workItem() }]).map((item) => item.type);
    expect(ordered).toEqual(["work_item", "project"]);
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

  it("keeps a pinned item attached after its screen unregisters", () => {
    store.register(workItem());
    store.pinItem("work_item:wi-1");
    store.unregister("work_item:wi-1");
    expect(store.payload.screen.map((item) => item.type)).toContain("work_item");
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
});

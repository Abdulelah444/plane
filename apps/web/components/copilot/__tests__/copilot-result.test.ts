/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import {
  readResultEntities,
  resolveProjectId,
  summarizeActionResult,
  writeResultEntities,
} from "../copilot-result-utils";

describe("resolveProjectId", () => {
  const project = { id: "p-uuid" };
  const byId = (id?: string | null) => (id === "p-uuid" ? project : undefined);
  const byIdentifier = (identifier: string) => (identifier === "OWNIT" ? project : undefined);

  it("resolves a UUID ref directly", () => {
    expect(resolveProjectId("p-uuid", undefined, byId, byIdentifier)).toBe("p-uuid");
  });

  it("resolves an identifier ref via the store", () => {
    expect(resolveProjectId("OWNIT", undefined, byId, byIdentifier)).toBe("p-uuid");
  });

  it("falls back to the route project when the ref is unknown or absent", () => {
    expect(resolveProjectId("nope", "route-id", byId, byIdentifier)).toBe("route-id");
    expect(resolveProjectId(undefined, "route-id", byId, byIdentifier)).toBe("route-id");
  });
});

describe("writeResultEntities", () => {
  it("links a single created work item", () => {
    expect(writeResultEntities("create_work_item", { id: "iss-1", identifier: "OWNIT-12" })).toEqual([
      { kind: "issue", id: "iss-1", label: "OWNIT-12" },
    ]);
  });

  it("links every item in a created batch", () => {
    expect(
      writeResultEntities("create_work_items", {
        created: [
          { id: "a", identifier: "OWNIT-13", name: "A" },
          { id: "b", identifier: "OWNIT-14", name: "B" },
        ],
      })
    ).toEqual([
      { kind: "issue", id: "a", label: "OWNIT-13" },
      { kind: "issue", id: "b", label: "OWNIT-14" },
    ]);
  });

  it("links the module and its created work items", () => {
    const refs = writeResultEntities("create_module", {
      id: "mod-1",
      name: "Onboarding",
      created_items: [{ id: "iss-1", identifier: "OWNIT-15", name: "Task" }],
    });
    expect(refs).toEqual([
      { kind: "module", id: "mod-1", label: "Onboarding" },
      { kind: "issue", id: "iss-1", label: "OWNIT-15" },
    ]);
  });

  it("links every module in a created batch", () => {
    expect(
      writeResultEntities("create_modules", {
        created: [
          { id: "mod-1", name: "Payments" },
          { id: "mod-2", name: "Refunds" },
        ],
      })
    ).toEqual([
      { kind: "module", id: "mod-1", label: "Payments" },
      { kind: "module", id: "mod-2", label: "Refunds" },
    ]);
  });

  it("returns nothing for a result whose id is not the entity id", () => {
    // add_work_item_comment's `id` is the comment, not the issue.
    expect(writeResultEntities("add_work_item_comment", { id: "comment-1", identifier: "OWNIT-12" })).toEqual([]);
  });

  it("returns nothing for an unknown shape", () => {
    expect(writeResultEntities("create_webhook", { secret: "s" })).toEqual([]);
  });
});

describe("summarizeActionResult", () => {
  it("summarises a single creation", () => {
    expect(summarizeActionResult("create_work_item", { id: "iss-1", identifier: "OWNIT-12" })).toBe("Created OWNIT-12");
  });

  it("summarises a batch with a count", () => {
    expect(summarizeActionResult("create_work_items", { created: [{ id: "a" }, { id: "b" }, { id: "c" }] })).toBe(
      "Created 3 work items"
    );
  });

  it("summarises a module batch with a count", () => {
    expect(summarizeActionResult("create_modules", { created: [{ id: "m1" }, { id: "m2" }] })).toBe(
      "Created 2 modules"
    );
  });

  it("summarises a bulk move with a count", () => {
    expect(summarizeActionResult("move_work_items", { moved: 4, missing: [] })).toBe(
      "Moved 4 work items to the module"
    );
  });

  it("surfaces a partial-failure count on a bulk move", () => {
    expect(summarizeActionResult("move_work_items", { moved: 3, missing: ["CAP-9"] })).toBe(
      "Moved 3 work items to the module · 1 item not found"
    );
  });

  it("surfaces a partial-failure warning on a created item", () => {
    expect(
      summarizeActionResult("create_work_item", { id: "iss-1", identifier: "OWNIT-12", warning: "module missing" })
    ).toBe("Created OWNIT-12 · module missing");
  });

  it("summarises an update with fields", () => {
    expect(
      summarizeActionResult("update_work_item", { id: "iss-1", identifier: "OWNIT-12", updated: ["priority", "state"] })
    ).toBe("Updated OWNIT-12 (priority, state)");
  });

  it("returns null for an unknown shape so callers fall back to JSON", () => {
    expect(summarizeActionResult("create_webhook", { secret: "s" })).toBe(null);
  });
});

describe("readResultEntities", () => {
  it("links the single work item a get returned", () => {
    expect(readResultEntities("get_work_item", { id: "iss-1", identifier: "OWNIT-12", name: "Task" })).toEqual([
      { kind: "issue", id: "iss-1", label: "OWNIT-12" },
    ]);
  });

  it("links every work item a search returned", () => {
    expect(
      readResultEntities("search_work_items", {
        work_items: [
          { id: "a", identifier: "OWNIT-13", name: "A" },
          { id: "b", identifier: "OWNIT-14", name: "B" },
        ],
      })
    ).toEqual([
      { kind: "issue", id: "a", label: "OWNIT-13" },
      { kind: "issue", id: "b", label: "OWNIT-14" },
    ]);
  });

  it("returns nothing for a read that has no work-item ids", () => {
    expect(readResultEntities("list_projects", { projects: [{ id: "p", name: "P", identifier: "P" }] })).toEqual([]);
  });
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import type { TDescriptionVersion } from "@plane/types";
// local imports
import { groupVersionsByDay, pickVersionParams } from "./version-history-list";

const version = (id: string, lastSavedAt: Date): TDescriptionVersion => ({
  id,
  created_at: lastSavedAt.toISOString(),
  created_by: null,
  last_saved_at: lastSavedAt.toISOString(),
  owned_by: "user-1",
  project: "project-1",
  updated_at: lastSavedAt.toISOString(),
  updated_by: null,
});

describe("description version history", () => {
  it("groups versions under the day they were saved, newest day first, keeping order within a day", () => {
    const today = new Date();
    const yesterday = new Date(today.getTime() - 24 * 60 * 60 * 1000);
    const twoDaysAgo = new Date(today.getTime() - 2 * 24 * 60 * 60 * 1000);

    const groups = groupVersionsByDay(
      [version("a", today), version("b", today), version("c", yesterday), version("d", twoDaysAgo)],
      "en"
    );

    // today's group always exists first: it holds the "current version" row
    expect(groups[0].key).toBe(new Date(new Date().setHours(0, 0, 0, 0)).toDateString());
    expect(groups[0].versions.map((item) => item.id)).toEqual(["a", "b"]);
    expect(groups[1].versions.map((item) => item.id)).toEqual(["c"]);
    expect(groups[2].versions.map((item) => item.id)).toEqual(["d"]);
    expect(groups[0].label).toBe("today");
  });

  it("still renders today's group when there are no saved versions at all", () => {
    const groups = groupVersionsByDay([], "en");

    expect(groups).toHaveLength(1);
    expect(groups[0].versions).toEqual([]);
  });

  it("moves older and newer through the list without running off either end", () => {
    // the list is newest first, and "current" (null) sits before it
    const ids = ["v3", "v2", "v1"];

    expect(pickVersionParams(null, ids, "older")).toBe("v3");
    expect(pickVersionParams("v3", ids, "older")).toBe("v2");
    expect(pickVersionParams("v1", ids, "older")).toBeNull();
    expect(pickVersionParams("v1", ids, "newer")).toBe("v2");
    expect(pickVersionParams("v3", ids, "newer")).toBeNull();
    // a version that is no longer in the list navigates nowhere
    expect(pickVersionParams("gone", ids, "older")).toBeUndefined();
  });
});

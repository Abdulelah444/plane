/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import {
  LEGACY_SELECTION_ACTIONS,
  selectionSkeletonRows,
  selectionSuggestionsCacheKey,
  SELECTION_STILL_MS,
} from "../selection-suggestions";

describe("selection suggestion rules", () => {
  it("waits 400 ms of stillness before anything is sent", () => {
    expect(SELECTION_STILL_MS).toBe(400);
  });

  it("keys the cache by selection, title and exclusion — never by position", () => {
    const image = { selection: "a b", title: "Tenancy", omit: "" };
    const a = selectionSuggestionsCacheKey(image);
    const b = selectionSuggestionsCacheKey({ ...image, selection: "a c" });
    const c = selectionSuggestionsCacheKey({ ...image, title: "Invitations" });
    const d = selectionSuggestionsCacheKey({ ...image, omit: "code" });

    expect(new Set([a, b, c, d]).size).toBe(4);
    // The same selection in the same document is the same entry: reopening is instant.
    expect(selectionSuggestionsCacheKey({ ...image })).toBe(a);
  });

  it("keeps every old fixed action under More, each still mapped to its task", () => {
    const tasks = LEGACY_SELECTION_ACTIONS.map((action) => action.task);
    expect(tasks).toEqual(["improve", "shorten", "lengthen", "fix", "tone", "translate"]);
    expect(LEGACY_SELECTION_ACTIONS.find((action) => action.key === "translate")?.extra).toEqual({
      language: "English",
    });
  });

  it("draws only the skeleton rows still missing", () => {
    expect(selectionSkeletonRows(0, 3)).toEqual([0, 1, 2]);
    expect(selectionSkeletonRows(2, 3)).toEqual([0]);
    expect(selectionSkeletonRows(5, 3)).toEqual([]);
  });
});

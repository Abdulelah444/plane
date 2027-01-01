/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { HEADER_ICON_STEP, nextFoldCount } from "../use-header-fold";

describe("nextFoldCount", () => {
  it("folds one more icon while the header overflows", () => {
    expect(nextFoldCount(0, -12, 6)).toBe(1);
    expect(nextFoldCount(3, -2, 6)).toBe(4);
  });

  it("never folds more icons than exist", () => {
    expect(nextFoldCount(6, -12, 6)).toBe(6);
  });

  it("puts an icon back only when a whole icon's width is free", () => {
    expect(nextFoldCount(2, HEADER_ICON_STEP, 6)).toBe(1);
    expect(nextFoldCount(1, HEADER_ICON_STEP - 1, 6)).toBe(1);
  });

  it("does not oscillate at the boundary: a row that fits with no room stays as it is", () => {
    expect(nextFoldCount(2, 0, 6)).toBe(2);
    expect(nextFoldCount(0, 0, 6)).toBe(0);
    expect(nextFoldCount(0, 200, 6)).toBe(0);
  });
});

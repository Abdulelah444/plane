/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { defineConfig } from "vitest/config";

// Unit tests for pure vault helpers (renderer selection). No UI, no DOM, no aliases.
export default defineConfig({
  test: {
    environment: "node",
    include: ["components/**/*.test.ts", "store/**/*.test.ts"],
  },
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { execSync } from "node:child_process";
import path from "node:path";
import type { Plugin } from "vite";

/**
 * Freeze the commit this build came from into the bundle.
 *
 * A deployed front end is static files, so the running build's identity has to
 * be fixed when it is built. This exposes it as the ``__BUILD_COMMIT__`` global
 * (consumed by ``app/build-info.ts``) so Settings > About and the admin debug
 * view can show which build is live — the server's copy is not necessarily the
 * one the browser is running.
 */
export function buildInfo(): Plugin {
  // CI passes the commit explicitly; otherwise ask git. A build context without
  // git (a source tarball) reports "unknown" rather than failing.
  const explicit = process.env.APP_COMMIT_SHA ?? process.env.GIT_COMMIT ?? process.env.VITE_COMMIT_SHA;
  let commit = explicit?.trim() ?? "";
  if (!commit) {
    try {
      commit = execSync("git rev-parse HEAD", {
        cwd: path.resolve(__dirname, "../.."),
        encoding: "utf8",
        stdio: ["ignore", "pipe", "ignore"],
      }).trim();
    } catch {
      commit = "";
    }
  }

  return {
    name: "plane-build-info",
    config: () => ({
      define: {
        __BUILD_COMMIT__: JSON.stringify(commit || "unknown"),
      },
    }),
  };
}

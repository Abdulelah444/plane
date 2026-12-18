/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Which build is running. The commit is frozen into the bundle at build time
 * (Vite ``define``, see ``vite.config.ts``) so "is the fix live?" can be
 * answered from the running app itself rather than from the checkout on disk.
 */

/** Replaced at build time by Vite; the fallback covers tests and a plain tsc. */
declare const __BUILD_COMMIT__: string | undefined;

const version = (): string =>
  typeof __BUILD_COMMIT__ === "string" && __BUILD_COMMIT__.length > 0 ? __BUILD_COMMIT__ : "unknown";

export const BUILD_COMMIT = version();

/** The short form shown in the UI (7 characters, as git abbreviates it). */
export const BUILD_COMMIT_SHORT = BUILD_COMMIT === "unknown" ? BUILD_COMMIT : BUILD_COMMIT.slice(0, 7);

/** One line for a debug panel or an About screen. */
export const BUILD_LABEL = `Build ${BUILD_COMMIT_SHORT}`;

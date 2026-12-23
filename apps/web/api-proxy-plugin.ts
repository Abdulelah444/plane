/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Plugin } from "vite";

/** The API a same-origin dev run forwards `/api` and `/auth` to. */
export const DEV_API_TARGET = process.env.PLANE_DEV_API_URL ?? "http://127.0.0.1:8000";

/**
 * Same-origin API routes for development.
 *
 * In a deployment one origin serves the web app and proxies `/api` and `/auth` to the
 * API (see `apps/proxy/Caddyfile.aio.ce`), so the app calls them by path and the session
 * cookie belongs to the page's own origin. A dev server that pointed the app straight at
 * `:8000` would be cross-origin: the browser holds the session on the API's origin but the
 * page is on the dev server's, and every streaming call fails. Forwarding the two paths
 * makes a local run behave like a deployment, cookies included.
 *
 * With `VITE_API_BASE_URL` set to a full URL the app keeps its own cross-origin setup, so
 * the plugin steps aside.
 */
export function apiProxyPlugin(): Plugin {
  const base = process.env.VITE_API_BASE_URL;
  const usesAnotherOrigin = Boolean(base && /^https?:\/\//.test(base));
  return {
    name: "plane-api-proxy",
    config() {
      if (usesAnotherOrigin) return {};
      return {
        server: {
          proxy: {
            "/api": { target: DEV_API_TARGET, changeOrigin: false },
            "/auth": { target: DEV_API_TARGET, changeOrigin: false },
          },
        },
      };
    },
  };
}

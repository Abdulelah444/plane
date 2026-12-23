import path from "node:path";
import * as dotenv from "dotenv";
import { reactRouter } from "@react-router/dev/vite";
import { defineConfig } from "vite";
import tsconfigPaths from "vite-tsconfig-paths";
// local imports
import { apiProxyPlugin } from "./api-proxy-plugin";
import { buildInfo } from "./build-info-plugin";

// Local overrides (gitignored) are read after .env, so a dev box can point at its own API.
dotenv.config({ path: path.resolve(__dirname, ".env") });
dotenv.config({ path: path.resolve(__dirname, ".env.local") });

// Expose only vars starting with VITE_
const viteEnv = Object.keys(process.env)
  .filter((k) => k.startsWith("VITE_"))
  .reduce<Record<string, string>>((a, k) => {
    a[k] = process.env[k] ?? "";
    return a;
  }, {});

export default defineConfig(() => ({
  define: {
    "process.env": JSON.stringify(viteEnv),
  },
  build: {
    assetsInlineLimit: 0,
  },
  plugins: [
    reactRouter(),
    tsconfigPaths({ projects: [path.resolve(__dirname, "tsconfig.json")] }),
    buildInfo(),
    // Development only: `/api` and `/auth` reach the API on the dev server's own origin,
    // so the session cookie behaves as it does in a deployment. Skipped when
    // `VITE_API_BASE_URL` names another origin (the cross-origin setup).
    apiProxyPlugin(),
  ],
  resolve: {
    alias: {
      // Next.js compatibility shims used within web
      "next/link": path.resolve(__dirname, "app/compat/next/link.tsx"),
      "next/navigation": path.resolve(__dirname, "app/compat/next/navigation.ts"),
      "next/script": path.resolve(__dirname, "app/compat/next/script.tsx"),
    },
    dedupe: ["react", "react-dom"],
  },
  server: {
    host: true,
    port: 3001,
    strictPort: true,
    allowedHosts: ["opencode-git.tail08b332.ts.net", "jelu.hlbruv.com"],
  },
  // No SSR-specific overrides needed; alias resolves to ESM build
}));

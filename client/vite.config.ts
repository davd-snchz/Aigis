import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig, searchForWorkspaceRoot } from "vite";

import { brandPwa, brandTokens } from "./brand";

/** The brand: my-space-base's `brand/`, linked as a pinned submodule, without copying it. */
const BRAND = fileURLToPath(new URL("../vendor/my-space-base/brand", import.meta.url));

// In development, Vite's server proxies to the backend (`eclipse serve`), so the
// app sees the API on the same origin, as with the build served by FastAPI.
export default defineConfig({
  plugins: [
    react(),
    brandTokens(BRAND, fileURLToPath(new URL("src/styles/tokens.css", import.meta.url))),
    brandPwa(BRAND),
  ],
  resolve: {
    alias: { "@brand": BRAND },
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/manifest.webmanifest": "http://127.0.0.1:8000",
    },
    // The brand lies outside Vite's root; setting `allow` replaces the default value.
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), BRAND] },
  },
});

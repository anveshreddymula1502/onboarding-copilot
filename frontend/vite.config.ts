/// <reference types="vitest" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The dev server proxies the API and the dev issuer's token endpoint, so the browser only
// ever talks to its own origin (no CORS). Inside docker compose these point at services.
const API = process.env.VITE_PROXY_API ?? "http://127.0.0.1:8000";
const ISSUER = process.env.VITE_PROXY_ISSUER ?? "http://127.0.0.1:8001";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    // File events from Windows bind mounts don't reach the container.
    watch: { usePolling: true, interval: 300 },
    proxy: {
      "/api": { target: API, changeOrigin: true },
      "/issuer": {
        target: ISSUER,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/issuer/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
  },
});

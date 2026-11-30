/// <reference types="vitest/config" />
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = "http://localhost:8000";

export default defineConfig({
  base: "/admin/",
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  build: {
    outDir: path.resolve(__dirname, "../src/mintage/web_dist"),
    emptyOutDir: true,
    // Single-user admin; Recharts is on the landing page, so splitting it out wouldn't help.
    chunkSizeWarningLimit: 1000,
    modulePreload: { polyfill: false }, // keeps the build free of inline scripts (CSP)
  },
  server: {
    proxy: {
      "/admin/api": backend,
      "/admin/login": backend,
      "/admin/callback": backend,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    globals: true,
  },
});

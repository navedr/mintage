/// <reference types="vitest/config" />
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";

const backend = "http://localhost:8000";

export default defineConfig({
  base: "/admin/",
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      // Our own worker source (src/sw.ts); the plugin only injects the precache list.
      strategies: "injectManifest",
      srcDir: "src",
      filename: "sw.ts",
      injectRegister: false, // registered in src/lib/pwa.ts
      manifest: false, // served by the server at /admin/manifest.webmanifest
      injectManifest: {
        globPatterns: ["index.html", "assets/**/*.{js,css,woff2,png}"],
      },
      devOptions: { enabled: false },
    }),
  ],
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
      "/admin/manifest.webmanifest": backend,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    globals: true,
  },
});

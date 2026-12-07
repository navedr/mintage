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
    manifest: true, // .vite/manifest.json, read by scripts/bundle-size.mjs
    modulePreload: { polyfill: false }, // keeps the build free of inline scripts (CSP)
    rollupOptions: {
      output: {
        manualChunks(id) {
          // React and the small packages recharts shares with the app first: otherwise Rollup
          // pulls them into the charts chunk, and the entry then imports charts statically.
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler|react-is|use-sync-external-store|clsx)[\\/]/.test(id)) {
            return "react";
          }
          // Recharts and its dependencies in one chunk that only chart pages and panels load.
          if (/[\\/]node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor|internmap|decimal\.js-light|es-toolkit|immer|reselect|@reduxjs[\\/]toolkit|react-redux|redux|redux-thunk)[\\/]/.test(id)) {
            return "charts";
          }
          return undefined;
        },
      },
    },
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

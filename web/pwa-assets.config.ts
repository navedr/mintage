import { defineConfig, minimal2023Preset } from "@vite-pwa/assets-generator/config";

// One-off: `npx pwa-assets-generator` writes the PNGs next to the SVG; they are committed.
// The mark fills its square, so maskable and Apple icons need no padding or white backdrop.
export default defineConfig({
  preset: {
    ...minimal2023Preset,
    maskable: { ...minimal2023Preset.maskable, padding: 0, resizeOptions: { background: "#1e5c45" } },
    apple: { ...minimal2023Preset.apple, padding: 0, resizeOptions: { background: "#1e5c45" } },
  },
  images: ["public/assets/icons-v1/mintage.svg"],
});

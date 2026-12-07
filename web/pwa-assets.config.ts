import { defineConfig, minimal2023Preset } from "@vite-pwa/assets-generator/config";

// One-off: `npx pwa-assets-generator` writes the PNGs next to the SVG; they are committed.
// The tile is paper-coloured, so padding blends in: maskable gets some, because Android crops
// it to a circle that would clip the stack's corners; the Apple icon fills its square.
const PAPER = "#f4f7f2";
export default defineConfig({
  preset: {
    ...minimal2023Preset,
    maskable: { ...minimal2023Preset.maskable, padding: 0.12, resizeOptions: { background: PAPER } },
    apple: { ...minimal2023Preset.apple, padding: 0, resizeOptions: { background: PAPER } },
  },
  images: ["public/assets/icons-v2/mintage.svg"],
});

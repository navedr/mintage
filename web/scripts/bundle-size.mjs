// Build-size check: the JavaScript needed to show the Overview must stay at most half of the
// single 1,012,500-byte bundle from before route splitting, and the sign-in page must load no
// chart code. Run after `vite build`: node scripts/bundle-size.mjs <outDir>
import { readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const BUDGET_BYTES = 506_250;
export const OVERVIEW = ["index.html", "src/pages/OverviewPage.tsx"];
export const LOGIN = ["index.html"];

/** JS files loaded up front for these manifest entries: each one plus its static imports. */
export function initialFiles(manifest, entries) {
  const seen = new Set();
  const files = new Set();
  const visit = (key) => {
    if (seen.has(key)) return;
    seen.add(key);
    const chunk = manifest[key];
    if (!chunk) throw new Error(`${key} is not in the build manifest`);
    files.add(chunk.file);
    for (const dep of chunk.imports ?? []) visit(dep);
  };
  entries.forEach(visit);
  return [...files].filter((f) => f.endsWith(".js")).sort();
}

const isCharts = (file) => path.basename(file).startsWith("charts-");

export function check(dist) {
  const manifest = JSON.parse(readFileSync(path.join(dist, ".vite", "manifest.json"), "utf8"));
  const overview = initialFiles(manifest, OVERVIEW);
  const total = overview.reduce((n, f) => n + statSync(path.join(dist, f)).size, 0);
  const problems = [];
  if (total > BUDGET_BYTES) {
    problems.push(`Overview loads ${total} bytes of JavaScript up front (budget ${BUDGET_BYTES}):`
      + ` ${overview.join(", ")}`);
  }
  const loginCharts = initialFiles(manifest, LOGIN).filter(isCharts);
  if (loginCharts.length) problems.push(`The sign-in page loads chart code: ${loginCharts.join(", ")}`);
  if (!Object.values(manifest).some((c) => isCharts(c.file))) {
    problems.push("The build has no separate charts chunk (see manualChunks in vite.config.ts).");
  }
  return { total, problems };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const { total, problems } = check(process.argv[2] ?? "../src/mintage/web_dist");
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(1);
  }
  console.log(`Bundle size OK: Overview loads ${total} bytes of JavaScript (budget ${BUDGET_BYTES}).`);
}

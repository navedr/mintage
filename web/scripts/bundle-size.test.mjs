import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { BUDGET_BYTES, check, initialFiles, OVERVIEW } from "./bundle-size.mjs";

const MANIFEST = {
  "index.html": { file: "assets/index-a.js", isEntry: true, imports: ["_react-b.js"],
    dynamicImports: ["src/pages/OverviewPage.tsx"] },
  "_react-b.js": { file: "assets/react-b.js" },
  "src/pages/OverviewPage.tsx": { file: "assets/OverviewPage-c.js", isDynamicEntry: true,
    imports: ["_react-b.js", "_shared-d.js"],
    dynamicImports: ["src/components/overview/NetWorthPanel.tsx"] },
  "_shared-d.js": { file: "assets/shared-d.js", css: ["assets/shared-d.css"] },
  "src/components/overview/NetWorthPanel.tsx": { file: "assets/NetWorthPanel-e.js",
    isDynamicEntry: true, imports: ["_charts-f.js"] },
  "_charts-f.js": { file: "assets/charts-f.js" },
};

function dist(manifest, sizes) {
  const dir = mkdtempSync(path.join(os.tmpdir(), "mintage-dist-"));
  mkdirSync(path.join(dir, ".vite"));
  mkdirSync(path.join(dir, "assets"));
  writeFileSync(path.join(dir, ".vite", "manifest.json"), JSON.stringify(manifest));
  for (const chunk of Object.values(manifest)) {
    writeFileSync(path.join(dir, chunk.file), "x".repeat(sizes[chunk.file] ?? 1000));
  }
  return dir;
}

describe("initialFiles", () => {
  it("follows static imports only", () => {
    expect(initialFiles(MANIFEST, OVERVIEW)).toEqual([
      "assets/OverviewPage-c.js", "assets/index-a.js", "assets/react-b.js", "assets/shared-d.js",
    ]);
  });

  it("fails loudly on an entry the build doesn't have", () => {
    expect(() => initialFiles({}, ["index.html"])).toThrow(/not in the build manifest/);
  });
});

describe("check", () => {
  it("passes under the budget and ignores lazy chunks", () => {
    const { total, problems } = check(dist(MANIFEST, { "assets/charts-f.js": BUDGET_BYTES }));
    expect(problems).toEqual([]);
    expect(total).toBe(4000);
  });

  it("fails over the budget", () => {
    const { problems } = check(dist(MANIFEST, { "assets/react-b.js": BUDGET_BYTES }));
    expect(problems[0]).toMatch(/Overview loads \d+ bytes/);
  });

  it("fails when the sign-in page would load chart code or charts aren't split out", () => {
    const leaky = { ...MANIFEST, "index.html": { ...MANIFEST["index.html"],
      imports: ["_react-b.js", "_charts-f.js"] } };
    expect(check(dist(leaky, {})).problems.join("\n")).toMatch(/sign-in page loads chart code/);
    const { "_charts-f.js": _, ...noCharts } = MANIFEST;
    const merged = { ...noCharts, "src/components/overview/NetWorthPanel.tsx":
      { file: "assets/NetWorthPanel-e.js", isDynamicEntry: true } };
    expect(check(dist(merged, {})).problems.join("\n")).toMatch(/no separate charts chunk/);
  });
});

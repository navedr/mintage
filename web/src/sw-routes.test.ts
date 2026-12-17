import { describe, expect, it } from "vitest";
import { cacheName, routeFor, safeTarget } from "./sw-routes";

const O = "https://mintage.test";
const route = (path: string, mode = "cors", method = "GET") =>
  routeFor(new URL(path, O), O, method, mode);

describe("routeFor", () => {
  it("caches hashed assets and serves the page shell", () => {
    expect(route("/admin/assets/index-3dTk9V3B.js")).toBe("asset");
    expect(route("/admin/assets/icons-v2/pwa-192x192.png")).toBe("asset");
    expect(route("/admin/dashboard", "navigate")).toBe("shell");
    expect(route("/admin", "navigate")).toBe("shell");
    expect(route("/admin/settings/notifications?x=1", "navigate")).toBe("shell");
  });

  it.each([
    "/admin/api/overview", "/admin/api/alerts?include_dismissed=1", "/admin/api",
    "/admin/login", "/admin/login/github?remember=1", "/admin/callback?code=x&state=y",
    "/admin/login/google/callback?code=x", "/admin/google/callback", "/admin/manifest.webmanifest", "/admin/sw.js",
    "/mcp", "/mcp/x", "/auth/callback", "/admin/assets/../api/overview",
  ])("never caches %s", (path) => {
    expect(route(path, "navigate")).toBe("network");
    expect(route(path)).toBe("network");
  });

  it("leaves other origins, other methods and non-admin pages alone", () => {
    expect(routeFor(new URL("https://cdn.plaid.com/link.js"), O, "GET", "no-cors")).toBe("network");
    expect(route("/admin/assets/a.js", "cors", "POST")).toBe("network");
    expect(route("/healthz", "navigate")).toBe("network");
    expect(route("/administrator", "navigate")).toBe("network");
    expect(route("/admin/dashboard")).toBe("network"); // fetch(), not a navigation
  });
});

describe("safeTarget", () => {
  it("keeps same-origin /admin/ paths", () => {
    expect(safeTarget("/admin/recurring", O)).toBe(`${O}/admin/recurring`);
    expect(safeTarget("/admin/dashboard#worth-a-look", O)).toBe(`${O}/admin/dashboard#worth-a-look`);
    expect(safeTarget(`${O}/admin/spending`, O)).toBe(`${O}/admin/spending`);
  });

  it.each([
    "https://evil.example/admin/x", "//evil.example/admin/x", "/mcp", "/admin", "javascript:alert(1)",
    "/admin/../mcp", "/admin/api/overview", "/admin/login", "/admin/login/github?remember=1",
    "/admin/callback?code=x", "/admin/google/callback", "/admin/sw.js", 42, null, undefined,
  ])("sends %s to the Overview", (raw) => {
    expect(safeTarget(raw, O)).toBe(`${O}/admin/dashboard`);
  });
});

describe("cacheName", () => {
  it("changes when the precache list changes", () => {
    const a = cacheName([{ url: "assets/a.js", revision: null }]);
    expect(a).toMatch(/^mintage-app-[0-9a-f]{8}$/);
    expect(cacheName([{ url: "assets/a.js", revision: null }])).toBe(a);
    expect(cacheName([{ url: "assets/b.js", revision: null }])).not.toBe(a);
    expect(cacheName([{ url: "index.html", revision: "1" }]))
      .not.toBe(cacheName([{ url: "index.html", revision: "2" }]));
  });
});

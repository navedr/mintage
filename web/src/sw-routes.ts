/** The service worker's routing rules, kept free of worker APIs so Vitest can check them. */

export type Route = "asset" | "shell" | "network";

/** Always straight to the server: financial data, sign-in, OAuth, MCP, and the PWA files. */
const NEVER_CACHED = [
  /^\/admin\/api(\/|$)/,
  /^\/admin\/login(\/|$)/,
  /^\/admin\/callback(\/|$)/,
  /^\/admin\/google(\/|$)/,
  /^\/admin\/manifest\.webmanifest$/,
  /^\/admin\/sw\.js$/,
  /^\/mcp(\/|$)/,
  /^\/auth(\/|$)/,
];

export function routeFor(url: URL, origin: string, method: string, mode: string): Route {
  if (method !== "GET" || url.origin !== origin) return "network";
  if (NEVER_CACHED.some((re) => re.test(url.pathname))) return "network";
  if (url.pathname.startsWith("/admin/assets/")) return "asset";
  const inApp = url.pathname === "/admin" || url.pathname.startsWith("/admin/");
  if (mode === "navigate" && inApp) return "shell";
  return "network";
}

const FALLBACK = "/admin/dashboard";

/** Where a notification tap may go: a same-origin /admin/ page (not an API, sign-in or OAuth
 * path), otherwise the Overview. */
export function safeTarget(raw: unknown, origin: string): string {
  if (typeof raw !== "string") return origin + FALLBACK;
  let url: URL;
  try {
    url = new URL(raw, origin);
  } catch {
    return origin + FALLBACK;
  }
  if (url.origin !== origin || !url.pathname.startsWith("/admin/")
      || NEVER_CACHED.some((re) => re.test(url.pathname))) {
    return origin + FALLBACK;
  }
  return url.href;
}

export const CACHE_PREFIX = "mintage-app-";

/** A cache name that changes whenever the precache list does (FNV-1a over urls and revisions). */
export function cacheName(entries: { url: string; revision: string | null }[]): string {
  let h = 0x811c9dc5;
  for (const e of entries) {
    for (const ch of `${e.url}@${e.revision ?? ""};`) {
      h ^= ch.charCodeAt(0);
      h = Math.imul(h, 0x01000193) >>> 0;
    }
  }
  return `${CACHE_PREFIX}${h.toString(16).padStart(8, "0")}`;
}

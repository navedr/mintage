/** Where the service worker is served (a server route outside the immutable /admin/assets/). */
export const WORKER_URL = "/admin/sw.js";

/** True in the installed app (home-screen PWA), false in a browser tab. */
export function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean };
  if (nav.standalone === true) return true; // iOS Safari's own flag
  return typeof window.matchMedia === "function"
    && window.matchMedia("(display-mode: standalone)").matches;
}

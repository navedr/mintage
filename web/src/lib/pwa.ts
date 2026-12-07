/** Where the service worker is served (a server route outside the immutable /admin/assets/). */
export const WORKER_URL = "/admin/sw.js";

/** True in the installed app (home-screen PWA), false in a browser tab. */
export function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean };
  if (nav.standalone === true) return true; // iOS Safari's own flag
  return typeof window.matchMedia === "function"
    && window.matchMedia("(display-mode: standalone)").matches;
}

/** Installs the worker that caches the app's own code. Production builds only. */
export function registerServiceWorker(): void {
  if (!import.meta.env.PROD || !("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register(WORKER_URL, { scope: "/admin/" }).catch(() => undefined);
  });
}

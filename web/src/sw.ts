/// <reference lib="webworker" />
import { CACHE_PREFIX, cacheName, routeFor, safeTarget } from "./sw-routes";

type Entry = { url: string; revision: string | null };
// vite-plugin-pwa replaces self.__WB_MANIFEST with every hashed file in assets/ plus index.html.
declare let self: ServiceWorkerGlobalScope & { __WB_MANIFEST: Entry[] };

const MANIFEST = self.__WB_MANIFEST;
const CACHE = cacheName(MANIFEST);
const SHELL = new URL("index.html", self.location.href).href; // /admin/index.html
const PRECACHE = MANIFEST.map((e) => new URL(e.url, self.location.href).href);
const ICON = "/admin/assets/icons-v2/pwa-192x192.png";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(PRECACHE)));
});

// No skipWaiting: a new deploy's worker takes over on the next launch, and until then the old
// shell keeps working because the old hashed files it references stay in the old cache.
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((k) => k.startsWith(CACHE_PREFIX) && k !== CACHE).map((k) => caches.delete(k)),
  )));
});

async function cacheFirst(request: Request): Promise<Response> {
  const cache = await caches.open(CACHE);
  const hit = await cache.match(request);
  if (hit) return hit;
  const resp = await fetch(request);
  if (resp.ok) await cache.put(request, resp.clone());
  return resp;
}

/** The page shell at once from the cache, refreshed in the background. */
async function shell(event: FetchEvent): Promise<Response> {
  const cache = await caches.open(CACHE);
  const hit = await cache.match(SHELL);
  const refresh = fetch(SHELL, { cache: "no-store", credentials: "same-origin" })
    .then(async (resp) => {
      if (resp.ok) await cache.put(SHELL, resp.clone());
      return resp;
    });
  if (hit) {
    event.waitUntil(refresh.then(() => undefined, () => undefined));
    return hit;
  }
  return fetch(event.request);
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const route = routeFor(new URL(req.url), self.location.origin, req.method, req.mode);
  if (route === "asset") event.respondWith(cacheFirst(req));
  else if (route === "shell") event.respondWith(shell(event));
  // "network": no respondWith, so the browser fetches it as if there were no worker.
});

type Payload = { title?: unknown; body?: unknown; url?: unknown; tag?: unknown };

self.addEventListener("push", (event) => {
  let data: Payload = {};
  try {
    data = (event.data?.json() ?? {}) as Payload;
  } catch {
    data = {};
  }
  const title = typeof data.title === "string" && data.title ? data.title : "Mintage";
  event.waitUntil(self.registration.showNotification(title, {
    body: typeof data.body === "string" ? data.body : "",
    tag: typeof data.tag === "string" ? data.tag : undefined,
    icon: ICON,
    data: { url: safeTarget(data.url, self.location.origin) },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = safeTarget(event.notification.data?.url, self.location.origin);
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const open = windows.find((w) => new URL(w.url).pathname.startsWith("/admin"));
    if (open) {
      await open.focus();
      try {
        await open.navigate(target);
        return;
      } catch {
        // navigate() rejects for a window this worker doesn't control: open a new one instead.
      }
    }
    await self.clients.openWindow(target);
  })());
});

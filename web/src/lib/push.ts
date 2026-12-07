import { isStandalone, WORKER_URL } from "./pwa";
import type { PushSubscriptionBody } from "./types";

export class PushPermissionError extends Error {
  constructor() {
    super("permission_denied");
  }
}

function isIos(): boolean {
  return /iPhone|iPad|iPod/.test(navigator.userAgent)
    || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export type PushSupport = "ok" | "install_first" | "unsupported";

/** iPhone allows notifications only from the installed app, never from a Safari tab. */
export function pushSupport(): PushSupport {
  if (isIos() && !isStandalone()) return "install_first";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    return "unsupported";
  }
  return "ok";
}

function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = base64url + "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob(padded.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** Asks for permission first (iOS only shows the prompt straight from a tap), then subscribes. */
export async function subscribeThisDevice(publicKey: string): Promise<PushSubscriptionBody> {
  if ((await Notification.requestPermission()) !== "granted") throw new PushPermissionError();
  const reg = await navigator.serviceWorker.register(WORKER_URL, { scope: "/admin/" });
  await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: keyBytes(publicKey),
  });
  const json = sub.toJSON();
  return { endpoint: json.endpoint ?? "", keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" } };
}

/** This browser's push subscription endpoint, or null when it has none (or can't have one). */
export async function currentEndpoint(): Promise<string | null> {
  if (!("serviceWorker" in navigator)) return null;
  try {
    const reg = await navigator.serviceWorker.getRegistration("/admin/");
    return (await reg?.pushManager?.getSubscription())?.endpoint ?? null;
  } catch {
    return null;
  }
}

export async function unsubscribeThisDevice(): Promise<void> {
  const reg = await navigator.serviceWorker.getRegistration("/admin/");
  const sub = await reg?.pushManager.getSubscription();
  await sub?.unsubscribe();
}

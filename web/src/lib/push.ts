import { isStandalone, WORKER_URL } from "./pwa";
import type { PushSubscriptionBody } from "./types";

const DEVICE_KEY = "mintage.pushDeviceId"; // this browser's push device id (not financial data)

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

export function savedDeviceId(): number | null {
  const id = Number(localStorage.getItem(DEVICE_KEY));
  return Number.isInteger(id) && id > 0 ? id : null;
}

export function saveDeviceId(id: number | null): void {
  if (id === null) localStorage.removeItem(DEVICE_KEY);
  else localStorage.setItem(DEVICE_KEY, String(id));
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

export async function unsubscribeThisDevice(): Promise<void> {
  const reg = await navigator.serviceWorker.getRegistration("/admin/");
  const sub = await reg?.pushManager.getSubscription();
  await sub?.unsubscribe();
}

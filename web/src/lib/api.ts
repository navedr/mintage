import type {
  AlertThresholds, AlertThresholdsPayload, Alerts, CategoryDetail, Dashboard, EmailAccounts,
  Investments, LinkTokenRequest, Merchant, NetWorth, NetWorthRange, NotificationsStatus,
  NotifySettings, NotifyType, Overview, PushSubscriptionBody, Recurring, RememberedDevice,
  SessionInfo, SettingsPayload, SettingsUpdate, Spending, TxnPage,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, public code: string) {
    super(code);
  }
}

let csrf: string | null = null;

/** Test hook: forget the cached CSRF token. */
export function resetCsrfForTests() {
  csrf = null;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await fetch(path, { credentials: "same-origin", ...init });
  if (resp.status === 401) {
    csrf = null;
    const code = (await resp.json().catch(() => ({}))).error;
    // A session that timed out gets a note on the sign-in page; a first visit doesn't.
    window.location.assign(code === "session_expired" ? "/admin/login?expired=1" : "/admin/login");
    throw new ApiError(401, typeof code === "string" ? code : "unauthenticated");
  }
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new ApiError(resp.status, typeof body.error === "string" ? body.error : `http_${resp.status}`);
  }
  return body as T;
}

async function token(): Promise<string> {
  if (!csrf) {
    csrf = (await request<SessionInfo>("/admin/api/session")).csrf;
  }
  return csrf;
}

async function mutate<T>(path: string, method: "POST" | "PUT" | "DELETE", body?: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json", "X-CSRF-Token": await token() },
    body: JSON.stringify(body ?? {}),
  });
}

function query(params: Record<string, string | number | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") sp.set(k, String(v));
  }
  return sp.toString();
}

type Period = { start: string; end: string };

export const api = {
  /** `merchant` is an exact merchant key (merchant name, else description); `category` a primary code. */
  transactions: (p: Period & {
    account_id?: string; q?: string; offset?: number; merchant?: string; category?: string; txn?: string;
  }) => request<TxnPage>(`/admin/api/transactions?${query(p)}`),
  dashboard: (p: { start: string; end: string }) =>
    request<Dashboard>(`/admin/api/dashboard?${query(p)}`),
  netWorth: (range: NetWorthRange) => request<NetWorth>(`/admin/api/net-worth?${query({ range })}`),
  recurring: () => request<Recurring>("/admin/api/recurring"),
  alerts: (includeDismissed = false) =>
    request<Alerts>(`/admin/api/alerts${includeDismissed ? "?include_dismissed=1" : ""}`),
  dismissAlert: (key: string) =>
    mutate<{ ok: true }>(`/admin/api/alerts/${encodeURIComponent(key)}/dismiss`, "POST"),
  spending: (p: Period) => request<Spending>(`/admin/api/spending?${query(p)}`),
  spendingCategory: (category: string, p: Period) =>
    request<CategoryDetail>(`/admin/api/spending/${encodeURIComponent(category)}?${query(p)}`),
  merchant: (key: string) => request<Merchant>(`/admin/api/merchants/${encodeURIComponent(key)}`),
  investments: (p: Period) => request<Investments>(`/admin/api/investments?${query(p)}`),
  overview: () => request<Overview>("/admin/api/overview"),
  settings: () => request<SettingsPayload>("/admin/api/settings"),
  linkToken: (req: LinkTokenRequest) =>
    mutate<{ link_token: string }>("/admin/api/link-token", "POST", req),
  exchange: (public_token: string, institution_id: string | null, institution_name: string) =>
    mutate<{ ok: true; item_id: number }>("/admin/api/exchange", "POST",
      { public_token, institution_id, institution_name }),
  repaired: (itemId: number) => mutate<{ ok: true }>(`/admin/api/items/${itemId}/repaired`, "POST"),
  syncItem: (itemId: number) => mutate<{ ok: true }>(`/admin/api/items/${itemId}/sync`, "POST"),
  removeItem: (itemId: number, confirm_name: string) =>
    mutate<{ ok: true }>(`/admin/api/items/${itemId}/remove`, "POST", { confirm_name }),
  setHidden: (accountId: string, hidden: boolean) =>
    mutate<{ ok: true }>(`/admin/api/accounts/${encodeURIComponent(accountId)}/hidden`, "POST",
      { hidden }),
  saveSettings: (update: SettingsUpdate) =>
    mutate<SettingsPayload>("/admin/api/settings", "PUT", update),
  resetSettings: () => mutate<SettingsPayload>("/admin/api/settings/reset", "POST"),
  emailAccounts: () => request<EmailAccounts>("/admin/api/email"),
  connectEmail: () => mutate<{ url: string }>("/admin/api/email/connect", "POST"),
  setEmailHidden: (id: number, hidden: boolean) =>
    mutate<{ ok: true }>(`/admin/api/email/${id}/hidden`, "POST", { hidden }),
  removeEmail: (id: number) => mutate<{ ok: true }>(`/admin/api/email/${id}/remove`, "POST"),
  notifications: () => request<NotificationsStatus>("/admin/api/notifications"),
  /** `timezone` (this browser's) becomes the notification zone if none is stored yet. */
  addPushDevice: (sub: PushSubscriptionBody, timezone: string) =>
    mutate<{ id: number }>("/admin/api/notifications/devices", "POST", { ...sub, timezone }),
  setPushDeviceTypes: (id: number, types: NotifyType[]) =>
    mutate<{ ok: true }>(`/admin/api/notifications/devices/${id}`, "POST", { types }),
  removePushDevice: (id: number) =>
    mutate<{ ok: true }>(`/admin/api/notifications/devices/${id}`, "DELETE"),
  testPushDevice: (id: number) =>
    mutate<{ queued: true }>(`/admin/api/notifications/devices/${id}/test`, "POST"),
  notifySettings: () => request<NotifySettings>("/admin/api/notifications/settings"),
  saveNotifySettings: (s: NotifySettings) =>
    mutate<NotifySettings>("/admin/api/notifications/settings", "PUT", s),
  alertThresholds: () => request<AlertThresholdsPayload>("/admin/api/alert-thresholds"),
  saveAlertThresholds: (t: AlertThresholds) =>
    mutate<AlertThresholdsPayload>("/admin/api/alert-thresholds", "PUT", t),
  devices: () => request<{ devices: RememberedDevice[] }>("/admin/api/devices"),
  signOutDevice: (id: number) =>
    mutate<{ ok: true; signed_out_current: boolean }>(`/admin/api/devices/${id}/sign-out`, "POST"),
  session: async () => {
    const info = await request<SessionInfo>("/admin/api/session");
    csrf = info.csrf;
    return info;
  },
  /** The installed app upgrades its own session to a remembered one after sign-in. */
  rememberSession: () => mutate<{ remembered: true }>("/admin/api/session/remember", "POST"),
  logout: () => mutate<{ ok: true }>("/admin/api/logout", "POST"),
};

const PLAID_FALLBACK = "Something went wrong at Plaid. Try again in a minute.";

export const ERROR_TEXT: Record<string, string> = {
  item_cap_reached: "All Plaid connections are used. Use Fix connection on an existing bank instead.",
  name_mismatch: "The name you typed didn't match. Nothing was removed.",
  forbidden: "Your session changed. Reload the page and try again.",
  unauthenticated: "You're signed out. Sign in again to continue.",
  unknown_item: "That bank is no longer linked. Reload the page to see the current list.",
  unknown_account: "That account no longer exists. Reload the page to see the current list.",
  bad_mode: "Mintage sent Plaid an unexpected request. Reload the page and try again.",
  bad_hidden: "Mintage sent an unexpected request. Reload the page and try again.",
  unknown_merchant: "There are no transactions from that merchant.",
  unknown_email_account: "That Gmail account is no longer connected. Reload the page to see the current list.",
  too_many_pending: "Too many Gmail sign-ins were started. Wait ten minutes and try again.",
  unknown_push_device: "That device no longer gets notifications. Reload the page to see the current list.",
  unknown_device: "That device is already signed out. Reload the page to see the current list.",
  missing_public_token: "Plaid didn't return a bank connection. Try linking the bank again.",
};

/** Plaid error codes the owner can act on; everything else gets the generic Plaid sentence. */
export const PLAID_ERROR_TEXT: Record<string, string> = {
  INVALID_LINK_TOKEN: "The Plaid window expired. Click the button again to start over.",
  RATE_LIMIT_EXCEEDED: "Plaid is limiting requests right now. Try again in a minute.",
  INSTITUTION_DOWN: "The bank isn't responding to Plaid right now. Try again later.",
  INSTITUTION_NOT_RESPONDING: "The bank isn't responding to Plaid right now. Try again later.",
  INSTITUTION_NOT_AVAILABLE: "Plaid can't reach this bank right now. Try again later.",
  ITEM_LOGIN_REQUIRED: "The bank needs you to sign in again. Use Fix connection.",
  INVALID_CREDENTIALS: "The bank didn't accept those details. Try again in the Plaid window.",
  ITEM_LOCKED: "The bank locked the account after too many attempts. Unlock it with the bank, then try again.",
};

const PLAID_CODE = /^[A-Z][A-Z0-9_]+$/;

export function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (ERROR_TEXT[err.code]) return ERROR_TEXT[err.code];
    if (PLAID_ERROR_TEXT[err.code]) return PLAID_ERROR_TEXT[err.code];
    if (err.status === 502 || PLAID_CODE.test(err.code)) return PLAID_FALLBACK;
    // Validation failures (400) carry a readable sentence from the server.
    if (err.status === 400 && err.code.includes(" ")) return err.code;
    return `Mintage couldn't finish that (error ${err.status}). Reload the page and try again.`;
  }
  if (err instanceof TypeError) return "Couldn't reach Mintage. Check your connection and try again.";
  return "Something went wrong. Reload the page and try again.";
}

/** Text for an error Plaid Link reports when its window closes. */
export function plaidExitText(err: { display_message?: string | null; error_code: string }): string {
  return err.display_message || PLAID_ERROR_TEXT[err.error_code] || PLAID_FALLBACK;
}

/** True when the server rejected input the owner can fix (shown with a "fix and retry" hint). */
export function isValidationError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 400 && err.code.includes(" ");
}

import type { Cadence } from "./types";
/** Two-letter mark for a bank without a logo ("Bank of America" -> "BA"). */
export function initials(name: string): string {
  const words = name.split(/\s+/).filter((w) => w && w.toLowerCase() !== "of");
  return (words.length > 1 ? words[0][0] + words[1][0] : name.slice(0, 2)).toUpperCase();
}

function luminance(hex: string): number | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  const lin = (c: number) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin((n >> 16) & 255) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255);
}

const INK = "#14251D";

/** Initials colour on a brand colour: whichever of white or ink has the higher contrast. */
export function initialsColor(background: string | null): string {
  const l = background ? luminance(background) : null;
  if (l === null) return "white";
  const onWhite = 1.05 / (l + 0.05);
  const onInk = (l + 0.05) / (luminance(INK)! + 0.05);
  // Fixed ink, not var(--ink): a brand colour is the same in both themes, so its text is too.
  return onWhite >= onInk ? "white" : INK;
}

const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000], ["month", 2_592_000], ["week", 604_800], ["day", 86_400],
  ["hour", 3_600], ["minute", 60],
];

/** "3 hours ago", "yesterday", "just now". */
export function relativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return iso;
  const secs = (then.getTime() - now.getTime()) / 1000;
  for (const [unit, size] of STEPS) {
    if (Math.abs(secs) >= size) return rtf.format(Math.round(secs / size), unit);
  }
  return "just now";
}

const dayFmt = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });
const timeFmt = new Intl.DateTimeFormat("en", { hour: "numeric", minute: "2-digit" });
// Intl puts narrow/no-break spaces before "AM"; normalise so text copies and wraps cleanly.
const tidy = (s: string) => s.replace(/[\u00a0\u202f]/g, " ");

/** "Nov 29, 2:13 AM". */
export function shortDateTime(iso: string | null): string {
  if (!iso) return "Still running";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${tidy(dayFmt.format(d))}, ${tidy(timeFmt.format(d))}`;
}

/** "FOOD_AND_DRINK" -> "Food and drink". */
export function humanize(code: string): string {
  const s = code.toLowerCase().replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Detailed Plaid category without its primary prefix, humanized. */
export function categoryLabel(primary: string | null, detailed: string): string {
  const rest = primary && detailed.startsWith(`${primary}_`) ? detailed.slice(primary.length + 1) : detailed;
  return humanize(rest || detailed);
}

/**
 * One transaction's category: Plaid's precise one ("Credit card payment") rather than its broad
 * group ("Loan payments"), except for the vague "Other …" buckets, where the group says more.
 */
export function txnCategory(primary: string | null, detailed: string | null): string {
  if (!detailed) return primary ? humanize(primary) : "";
  const rest = primary && detailed.startsWith(`${primary}_`) ? detailed.slice(primary.length + 1) : detailed;
  if (primary && (rest === "" || rest.startsWith("OTHER"))) return humanize(primary);
  return humanize(rest);
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

const TRIGGER_TEXT: Record<string, string> = {
  link: "New link",
  manual: "You",
  webhook: "Plaid update",
  schedule: "Schedule",
};

/** Who started a sync, in plain words. */
export function triggerText(trigger: string): string {
  return TRIGGER_TEXT[trigger] ?? humanize(trigger);
}

const SYNC_FAILURE_TEXT: Record<string, string> = {
  ITEM_LOGIN_REQUIRED: "Failed: bank sign-in needed",
  PENDING_EXPIRATION: "Failed: access expiring",
  INSTITUTION_DOWN: "Failed: bank unavailable",
  INSTITUTION_NOT_RESPONDING: "Failed: bank unavailable",
  RATE_LIMIT_EXCEEDED: "Failed: Plaid busy",
};

/** Outcome of a sync run; raw Plaid codes stay out of the visible text. */
export function syncResultText(errorCode: string | null): string {
  if (!errorCode) return "Done";
  return SYNC_FAILURE_TEXT[errorCode] ?? "Failed";
}

const TRIGGER_PHRASE: Record<string, string> = {
  link: "after linking",
  manual: "by you",
  webhook: "on a Plaid update",
  schedule: "on schedule",
};

/** Trigger as the end of a sentence: "synced by you". */
export function triggerPhrase(trigger: string): string {
  return TRIGGER_PHRASE[trigger] ?? `by ${humanize(trigger).toLowerCase()}`;
}

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

/** Cents as currency text: "$1,234.56". An unknown currency code falls back to USD plus the code. */
export function money(cents: number, currency?: string | null): string {
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency: currency || "USD" })
      .format(cents / 100);
  } catch {
    return `${usd.format(cents / 100)} ${currency}`.trim();
  }
}

/** "+$1.00" for money in, "−$1.00" (true minus sign) for money out, "$0.00" for zero. */
export function signedMoney(cents: number, currency?: string | null): string {
  if (cents === 0) return money(0, currency);
  const text = money(Math.abs(cents), currency);
  return `${cents > 0 ? "+" : "−"}${text}`;
}

const txnDayFmt = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });

/** "2026-11-28" -> "Nov 28" (parsed as a local date, so no timezone drift). */
export function shortDate(ymd: string): string {
  const [y, m, d] = ymd.split("-").map(Number);
  if (!y || !m || !d) return ymd;
  return txnDayFmt.format(new Date(y, m - 1, d));
}

const longDayFmt = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", year: "numeric" });

/** "2026-09-04" -> "Sep 4, 2026" (local date, no timezone drift). */
export function longDate(ymd: string): string {
  const [y, m, d] = ymd.split("-").map(Number);
  if (!y || !m || !d) return ymd;
  return longDayFmt.format(new Date(y, m - 1, d));
}

const CADENCE_TEXT: Record<Cadence, string> = {
  weekly: "Weekly",
  biweekly: "Every 2 weeks",
  twice_monthly: "Twice a month",
  monthly: "Monthly",
  quarterly: "Every 3 months",
  yearly: "Yearly",
};

/** How often a recurring charge repeats, in plain words. */
export function cadenceLabel(cadence: Cadence): string {
  return CADENCE_TEXT[cadence] ?? humanize(cadence);
}

/**
 * A Plaid detailed category inside its primary group: "Groceries", "Other" for the catch-all
 * buckets, and "No sub-category" when only the primary is known.
 */
export function subcategoryLabel(primary: string, detailed: string): string {
  if (detailed === primary) return "No sub-category";
  const rest = detailed.startsWith(`${primary}_`) ? detailed.slice(primary.length + 1) : detailed;
  if (rest.startsWith("OTHER")) return "Other";
  return humanize(rest);
}

/** Plaid security types in plain words; "etf" is an acronym, the rest humanize cleanly. */
export function securityTypeLabel(t: string): string {
  return t.toLowerCase() === "etf" ? "ETF" : humanize(t);
}

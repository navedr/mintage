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
  return onWhite >= onInk ? "white" : "var(--ink)";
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

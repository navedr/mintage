export type PeriodKey = "month" | "3m" | "12m" | "ytd";

export const PERIODS: { key: PeriodKey; label: string }[] = [
  { key: "month", label: "This month" },
  { key: "3m", label: "Last 3 months" },
  { key: "12m", label: "Last 12 months" },
  { key: "ytd", label: "Year to date" },
];

export const DEFAULT_PERIOD: PeriodKey = "3m";

const pad = (n: number) => String(n).padStart(2, "0");
const iso = (y: number, m: number, d: number) => `${y}-${pad(m + 1)}-${pad(d)}`;

/** Local-date range for a period, aligned to the first of a month; `end` is today. */
export function periodRange(key: PeriodKey, today: Date = new Date()): { start: string; end: string } {
  const y = today.getFullYear();
  const m = today.getMonth();
  const back = key === "month" ? 0 : key === "3m" ? 2 : key === "12m" ? 11 : m;
  const first = new Date(y, m - back, 1);
  return {
    start: iso(first.getFullYear(), first.getMonth(), 1),
    end: iso(y, m, today.getDate()),
  };
}

/** The last `days` days as a local-date range, today included. */
export function lastDays(days: number, today: Date = new Date()): { start: string; end: string } {
  const first = new Date(today.getFullYear(), today.getMonth(), today.getDate() - (days - 1));
  return {
    start: iso(first.getFullYear(), first.getMonth(), first.getDate()),
    end: iso(today.getFullYear(), today.getMonth(), today.getDate()),
  };
}

export function isPeriodKey(v: string | null): v is PeriodKey {
  return PERIODS.some((p) => p.key === v);
}

/** `path` with a query string; the default period is left out, like the pages' own URLs. */
export function withPeriod(path: string, period: PeriodKey, extra: Record<string, string> = {}): string {
  const sp = new URLSearchParams(extra);
  if (period !== DEFAULT_PERIOD) sp.set("period", period);
  const qs = sp.toString();
  return qs ? `${path}?${qs}` : path;
}

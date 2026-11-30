import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import {
  Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { LoadState, PageHeader } from "@/components/Layout";
import { PeriodPicker } from "@/components/PeriodPicker";
import {
  CurrencyNote, Empty, Figure, Panel, RankedBars, Swatch, compactMoney, monthFull, monthTick,
  useReducedMotion, type BarItem,
} from "@/components/overview/shared";
import { usePeriodParam } from "@/hooks/usePeriod";
import { api } from "@/lib/api";
import { humanize, money, shortDate } from "@/lib/format";
import { withPeriod } from "@/lib/period";
import type { Spending, SpendingCategory, YoyPair } from "@/lib/types";
import { cn } from "@/lib/utils";

/** The backend's name for the trend series that sums every category outside the top 6. */
const REST = "Everything else";

/**
 * Six categories plus the rest: the four strong chart hues, then paler tints of the first and
 * third so neighbours in the stack stay apart; the rest is slate, the quietest.
 */
const SERIES_COLORS = [
  "var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)",
  "color-mix(in oklab, var(--chart-1) 45%, var(--paper))",
  "color-mix(in oklab, var(--chart-3) 45%, var(--paper))",
];
const REST_COLOR = "var(--slate)";

const link = "text-treasury underline underline-offset-4";
const seriesLabel = (key: string) => (key === REST ? REST : humanize(key));
const pct = (n: number) => `${Math.round(Math.abs(n) * 100)}%`;

function colorFor(key: string, keys: string[]): string {
  return key === REST ? REST_COLOR : SERIES_COLORS[keys.indexOf(key) % SERIES_COLORS.length];
}

/** "+18% vs usual" (copper: spending more) / "−5% vs usual" (treasury: less); nothing without history. */
function VsUsual({ c, currency }: { c: SpendingCategory; currency: string }) {
  if (c.vs_usual === null || c.usual_monthly_cents === null) return null;
  const rounded = Math.round(c.vs_usual * 100);
  const text = rounded === 0 ? "About usual" : `${rounded > 0 ? "+" : "−"}${pct(c.vs_usual)} vs usual`;
  return (
    <span title={`Usually ${money(c.usual_monthly_cents, currency)} a month`}
          className={cn("rounded-sm border px-1.5 text-xs leading-5 whitespace-nowrap",
                        rounded > 0 ? "border-copper/40 text-copper"
                          : rounded < 0 ? "border-treasury/40 text-treasury" : "text-muted-ink")}>
      {text}
    </span>
  );
}

type TrendRow = { month: string; label: string; full: string; [series: string]: number | string };

function TrendTooltip({ active, payload, keys, currency }: {
  active?: boolean; payload?: { payload: TrendRow }[]; keys: string[]; currency: string;
}) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="rounded-md border bg-raised px-3 py-2 text-sm shadow-sm">
      <div className="mb-1 font-medium">{r.full}</div>
      <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-0.5">
        {/* Top of the stack first, so the list reads in the same order as the bar. */}
        {[...keys].reverse().map((k) => (
          <SeriesLine key={k} color={colorFor(k, keys)} label={seriesLabel(k)}
                      text={money(r[k] as number, currency)} />
        ))}
      </div>
    </div>
  );
}

function SeriesLine({ color, label, text }: { color: string; label: string; text: string }) {
  return (
    <>
      <Swatch color={color} />
      <span className="text-muted-ink">{label}</span>
      <span className="figures text-right">{text}</span>
    </>
  );
}

function TrendPanel({ d }: { d: Spending }) {
  const reduced = useReducedMotion();
  const { months, series } = d.trend;
  const keys = series.map((s) => s.key);
  const hasData = series.some((s) => s.cents.some((c) => c !== 0));
  const rows: TrendRow[] = months.map((m, i) => {
    const row: TrendRow = { month: m, label: monthTick(m), full: monthFull(m) };
    for (const s of series) row[s.key] = s.cents[i] ?? 0;
    return row;
  });
  const last = months.length ? monthFull(months[months.length - 1]) : "";

  return (
    <Panel id="spending-trend" title="Monthly trend"
           caption={hasData ? "Top categories, last 12 months" : undefined}>
      {!hasData ? <Empty>No spending in the last 12 months.</Empty> : (
        <div className="border-t pt-5">
          <div role="img" aria-label={`Spending by category for the 12 months ending ${last}`}
               className="h-60 sm:h-72">
            <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 260 }}>
              <BarChart data={rows} accessibilityLayer={false} barCategoryGap="22%"
                        margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--hairline)" />
                <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--hairline-strong)" }}
                       tick={{ fill: "var(--muted-ink)", fontSize: 12 }} interval="preserveStartEnd"
                       minTickGap={4} />
                <YAxis tickLine={false} axisLine={false} width={52}
                       tick={{ fill: "var(--muted-ink)", fontSize: 12 }}
                       tickFormatter={(v: number) => compactMoney(v, d.currency)} />
                <Tooltip cursor={{ fill: "var(--wash)" }} isAnimationActive={!reduced}
                         content={(p) => (
                           <TrendTooltip active={p.active} keys={keys} currency={d.currency}
                                         payload={p.payload as unknown as { payload: TrendRow }[]} />
                         )} />
                {keys.map((k, i) => (
                  <Bar key={k} dataKey={k} name={seriesLabel(k)} stackId="spend"
                       fill={colorFor(k, keys)} isAnimationActive={!reduced}
                       radius={i === keys.length - 1 ? [2, 2, 0, 0] : undefined} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
          <ul aria-label="Categories in the chart"
              className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5 text-sm text-muted-ink">
            {keys.map((k) => (
              <li key={k} className="flex items-center gap-2">
                <Swatch color={colorFor(k, keys)} />{seriesLabel(k)}
              </li>
            ))}
          </ul>
          <table className="sr-only">
            <caption>Spending by month and category, last 12 months</caption>
            <thead>
              <tr>
                <th scope="col">Month</th>
                {keys.map((k) => <th key={k} scope="col">{seriesLabel(k)}</th>)}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.month}>
                  <th scope="row">{r.full}</th>
                  {keys.map((k) => <td key={k}>{money(r[k] as number, d.currency)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function YoyFigure({ label, pair, currency }: { label: string; pair: YoyPair; currency: string }) {
  const diff = pair.current_cents - pair.last_year_cents;
  const text = diff === 0 ? "Same as last year"
    : `${money(Math.abs(diff), currency)} ${diff > 0 ? "more" : "less"} than last year`;
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted-ink">{label}</dt>
      <dd className="mt-2 [overflow-wrap:anywhere]">
        <Figure text={money(pair.current_cents, currency)} className="text-[1.6rem] sm:text-[2.1rem]" />
      </dd>
      <dd className="mt-2 text-sm text-muted-ink">Last year: {money(pair.last_year_cents, currency)}</dd>
      <dd className={cn("text-sm", diff > 0 ? "text-copper" : diff < 0 ? "text-treasury" : "text-muted-ink")}>
        {text}
      </dd>
    </div>
  );
}

export function SpendingPage() {
  const { period, start, end, setPeriod } = usePeriodParam();
  const q = useQuery({
    queryKey: ["spending", start, end],
    queryFn: () => api.spending({ start, end }),
    placeholderData: keepPreviousData,
  });

  const header = (
    <PageHeader title="Spending" aside={<PeriodPicker value={period} onChange={setPeriod} />}>
      {shortDate(start)} to {shortDate(end)}. Amounts follow your{" "}
      <Link to="/settings/rules" className={link}>spending rules</Link>; pending transactions
      aren&apos;t counted.
    </PageHeader>
  );
  if (!q.data) return <div>{header}<LoadState error={q.error} what="your spending" /></div>;

  const d = q.data;
  const items: BarItem[] = d.categories.map((c) => ({
    key: c.key,
    cents: c.total_cents,
    label: (
      <Link to={withPeriod(`/spending/${encodeURIComponent(c.key)}`, period)}
            className="font-medium underline-offset-[3px] decoration-muted-ink hover:underline">
        {humanize(c.key)}
      </Link>
    ),
    detail: (
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span>{pct(c.share)} of spending</span>
        <VsUsual c={c} currency={d.currency} />
      </span>
    ),
  }));
  const endMonth = monthFull(end.slice(0, 7)).split(" ")[0];

  return (
    <div>
      {header}
      <dl className="mb-12 border-t pt-5">
        <dt className="text-sm text-muted-ink">Spent in this period</dt>
        <dd className="mt-2 [overflow-wrap:anywhere]">
          <Figure text={money(d.total_cents, d.currency)} className="text-[2rem] sm:text-[2.6rem]" />
        </dd>
        {d.other_currencies.length > 0 && (
          <dd className="mt-2"><CurrencyNote others={d.other_currencies} /></dd>
        )}
      </dl>
      <div className="space-y-16">
        <Panel id="spending-categories" title="By category"
               caption={d.categories.length ? "Monthly average against the 6 months before" : undefined}>
          {d.categories.length === 0 ? <Empty>No spending in this period.</Empty> : (
            <RankedBars items={items} currency={d.currency} color="var(--chart-3)"
                        label="Spending by category" />
          )}
        </Panel>
        <TrendPanel d={d} />
        <Panel id="spending-yoy" title="Year over year">
          <dl className="grid grid-cols-1 gap-x-10 gap-y-8 border-t pt-5 sm:grid-cols-2">
            <YoyFigure label={`${endMonth} so far`} pair={d.yoy.month} currency={d.currency} />
            <YoyFigure label={`${end.slice(0, 4)} so far`} pair={d.yoy.ytd} currency={d.currency} />
          </dl>
        </Panel>
      </div>
    </div>
  );
}

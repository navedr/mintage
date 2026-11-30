import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { LoadState } from "@/components/Layout";
import { Segmented } from "@/components/Segmented";
import { api } from "@/lib/api";
import { longDate, money, signedMoney } from "@/lib/format";
import type { NetWorth, NetWorthRange } from "@/lib/types";
import { CurrencyNote, Empty, Figure, Panel, compactMoney, useReducedMotion } from "./shared";

const RANGES: { key: NetWorthRange; label: string }[] = [
  { key: "3m", label: "3 months" },
  { key: "1y", label: "1 year" },
  { key: "2y", label: "2 years" },
];

const CASH = "var(--chart-1)";
const WORTH = "var(--chart-2)";

const dayFmt = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });
const monthFmt = new Intl.DateTimeFormat("en", { month: "short", year: "2-digit" });

function localDate(ymd: string): Date {
  const [y, m, d] = ymd.split("-").map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

type Row = {
  date: string; full: string; estimated: boolean;
  cash: number; // every point, for the tooltip and table
  cashActual: number | null; // drawn solid
  cashEstimate: number | null; // drawn dashed (plus the first actual point, so the lines meet)
  worth: number | null;
};

function toRows(d: NetWorth): Row[] {
  return d.points.map((p, i) => {
    const prevEstimated = i > 0 && d.points[i - 1].estimated;
    return {
      date: p.date, full: longDate(p.date), estimated: p.estimated,
      cash: p.cash_minus_debts_cents,
      cashActual: p.estimated ? null : p.cash_minus_debts_cents,
      cashEstimate: p.estimated || prevEstimated ? p.cash_minus_debts_cents : null,
      worth: p.net_worth_cents,
    };
  });
}

/** At most `max` evenly spaced items, always keeping the first and the last. */
export function thinRows<T>(rows: T[], max: number): T[] {
  if (rows.length <= max) return rows;
  const step = Math.ceil((rows.length - 1) / (max - 1));
  const kept = rows.filter((_, i) => i % step === 0);
  if ((rows.length - 1) % step !== 0) kept.push(rows[rows.length - 1]);
  return kept;
}

/** A short line sample for the legend: solid or dashed, like the series it names. */
function LineKey({ color, dashed }: { color: string; dashed?: boolean }) {
  return (
    <svg aria-hidden width="18" height="6" className="shrink-0">
      <line x1="1" y1="3" x2="17" y2="3" stroke={color} strokeWidth="2.25" strokeLinecap="round"
            strokeDasharray={dashed ? "3 3" : undefined} />
    </svg>
  );
}

function ChartTooltip({ active, payload, currency }: {
  active?: boolean; payload?: { payload: Row }[]; currency: string;
}) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="rounded-md border bg-raised px-3 py-2 text-sm shadow-sm">
      <div className="mb-1 font-medium">{r.full}</div>
      <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-0.5">
        {r.worth !== null && (
          <>
            <LineKey color={WORTH} /><span className="text-muted-ink">Net worth</span>
            <span className="figures text-right">{money(r.worth, currency)}</span>
          </>
        )}
        <LineKey color={CASH} dashed={r.estimated} />
        <span className="text-muted-ink">Cash minus debts{r.estimated ? " (estimated)" : ""}</span>
        <span className="figures text-right">{money(r.cash, currency)}</span>
      </div>
    </div>
  );
}

export function NetWorthPanel() {
  const [range, setRange] = useState<NetWorthRange>("1y");
  const q = useQuery({
    queryKey: ["net-worth", range],
    queryFn: () => api.netWorth(range),
    placeholderData: keepPreviousData,
  });
  const picker = (
    <Segmented label="Range" options={RANGES} value={range} onChange={setRange} className="mb-5" />
  );
  const title = "Net worth over time";

  if (!q.data) {
    return (
      <Panel id="net-worth" title={title} aside={picker}>
        <LoadState error={q.error} what="net worth" />
      </Panel>
    );
  }
  if (q.data.points.length === 0) {
    return (
      <Panel id="net-worth" title={title} aside={picker}>
        <Empty>No balances or transactions yet.</Empty>
      </Panel>
    );
  }
  return (
    <Panel id="net-worth" title={title} aside={picker}>
      <NetWorthBody data={q.data} range={range} />
    </Panel>
  );
}

function NetWorthBody({ data, range }: { data: NetWorth; range: NetWorthRange }) {
  const reduced = useReducedMotion();
  const cur = data.currency;
  const rows = toRows(data);
  const last = rows[rows.length - 1];
  const hasWorth = last.worth !== null;
  const anyEstimate = rows.some((r) => r.estimated);
  const worthStartsLate = hasWorth && rows.some((r) => r.worth === null);
  const first = data.first_snapshot ? longDate(data.first_snapshot) : null;
  const tick = (ymd: string) => (range === "3m" ? dayFmt : monthFmt).format(localDate(ymd));

  return (
    <>
      <dl className="grid grid-cols-1 gap-x-8 gap-y-5 border-t pt-5 sm:grid-cols-[auto_auto] sm:justify-start">
        {hasWorth && (
          <div className="min-w-0">
            <dt className="flex items-center gap-2 text-sm text-muted-ink">
              <LineKey color={WORTH} />Net worth
            </dt>
            <dd className="mt-2 min-w-0 [overflow-wrap:anywhere]">
              <Figure text={signedOrPlain(last.worth!, cur)}
                      className="text-[2rem] sm:text-[2.6rem] lg:text-[3.2rem]" />
            </dd>
          </div>
        )}
        <div className="min-w-0">
          <dt className="flex items-center gap-2 text-sm text-muted-ink">
            <LineKey color={CASH} />Cash minus debts
          </dt>
          <dd className="mt-2 min-w-0 [overflow-wrap:anywhere]">
            <Figure text={signedOrPlain(last.cash, cur)}
                    className={hasWorth ? "text-[1.4rem] sm:text-[1.7rem]"
                                        : "text-[2rem] sm:text-[2.6rem] lg:text-[3.2rem]"} />
          </dd>
        </div>
      </dl>

      <div className="mt-8">
        <div role="img" aria-label="Net worth and cash minus debts over time" className="h-60 sm:h-72">
          <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 260 }}>
            <LineChart data={rows} accessibilityLayer={false} margin={{ top: 6, right: 4, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--hairline)" />
              <XAxis dataKey="date" tickLine={false} axisLine={{ stroke: "var(--hairline-strong)" }}
                     tick={{ fill: "var(--muted-ink)", fontSize: 12 }} tickFormatter={tick}
                     interval="preserveStartEnd" minTickGap={28} />
              <YAxis tickLine={false} axisLine={false} width={56} domain={["auto", "auto"]}
                     tick={{ fill: "var(--muted-ink)", fontSize: 12 }}
                     tickFormatter={(v: number) => compactMoney(v, cur)} />
              <Tooltip isAnimationActive={!reduced}
                       cursor={{ stroke: "var(--hairline-strong)", strokeWidth: 1 }}
                       content={(p) => (
                         <ChartTooltip active={p.active}
                                       payload={p.payload as unknown as { payload: Row }[]}
                                       currency={cur} />
                       )} />
              <Line dataKey="cashEstimate" name="Cash minus debts, estimated" stroke={CASH}
                    strokeWidth={1.75} strokeDasharray="4 4" dot={false} activeDot={false}
                    connectNulls={false} isAnimationActive={!reduced} />
              <Line dataKey="cashActual" name="Cash minus debts" stroke={CASH} strokeWidth={1.75}
                    dot={false} activeDot={{ r: 3 }} connectNulls={false} isAnimationActive={!reduced} />
              <Line dataKey="worth" name="Net worth" stroke={WORTH} strokeWidth={2.5}
                    dot={false} activeDot={{ r: 3.5 }} connectNulls={false} isAnimationActive={!reduced} />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <table className="sr-only">
          <caption>Net worth by date</caption>
          <thead>
            <tr><th scope="col">Date</th><th scope="col">Cash minus debts</th><th scope="col">Net worth</th></tr>
          </thead>
          <tbody>
            {thinRows(rows, 30).map((r) => (
              <tr key={r.date}>
                <th scope="row">{r.full}</th>
                <td>{money(r.cash, cur)}{r.estimated ? " (estimated)" : ""}</td>
                <td>{r.worth === null ? "No record" : money(r.worth, cur)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-2 space-y-0.5 text-sm text-muted-ink">
          {anyEstimate && (
            <p className="flex items-center gap-2">
              <LineKey color={CASH} dashed />
              {first ? `Estimated from transactions before ${first}`
                     : "Estimated from transactions. Net worth with investments starts once balances are recorded."}
            </p>
          )}
          {worthStartsLate && first && <p>Investments have no history before {first}</p>}
          <CurrencyNote others={data.other_currencies} />
        </div>
      </div>
    </>
  );
}

/** Positive amounts read plainly; a negative one keeps its true minus sign. */
function signedOrPlain(cents: number, currency: string): string {
  return cents < 0 ? signedMoney(cents, currency) : money(cents, currency);
}

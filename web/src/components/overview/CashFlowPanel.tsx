import {
  Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { money, signedMoney } from "@/lib/format";
import type { CashFlowMonth, CurrencyBlock } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Empty, Figure, Panel, useReducedMotion } from "./shared";

const monthShort = new Intl.DateTimeFormat("en", { month: "short" });
const monthLong = new Intl.DateTimeFormat("en", { month: "long", year: "numeric" });

function monthDate(ym: string): Date {
  const [y, m] = ym.split("-").map(Number);
  return new Date(y, (m || 1) - 1, 1);
}

type Row = { month: string; label: string; full: string; out: number; in: number; inPeriod: boolean };

function compact(cents: number, currency: string): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency, notation: "compact", maximumFractionDigits: 1,
    }).format(cents / 100);
  } catch {
    return String(Math.round(cents / 100));
  }
}

function Swatch({ color }: { color: string }) {
  return <span aria-hidden className="inline-block size-2.5 rounded-[2px]" style={{ background: color }} />;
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
        <Swatch color="var(--chart-3)" /><span className="text-muted-ink">Money out</span>
        <span className="figures text-right">{money(r.out, currency)}</span>
        <Swatch color="var(--chart-1)" /><span className="text-muted-ink">Money in</span>
        <span className="figures text-right">{money(r.in, currency)}</span>
      </div>
    </div>
  );
}

export function CashFlowPanel({ block, periodStart }: { block?: CurrencyBlock; periodStart: string }) {
  const reduced = useReducedMotion();
  if (!block) {
    return (
      <Panel id="cash-flow" title="Cash flow">
        <Empty>No transactions in the last 12 months.</Empty>
      </Panel>
    );
  }
  const cf = block.cash_flow;
  const cur = block.currency;
  const startMonth = periodStart.slice(0, 7);
  const rows: Row[] = cf.months.map((m: CashFlowMonth) => ({
    month: m.month,
    label: monthShort.format(monthDate(m.month)),
    full: monthLong.format(monthDate(m.month)),
    out: m.out_cents,
    in: m.in_cents,
    inPeriod: m.month >= startMonth,
  }));

  const figures = [
    { key: "out", label: "Money out", swatch: "var(--chart-3)", text: money(cf.out_cents, cur), tone: "" },
    { key: "in", label: "Money in", swatch: "var(--chart-1)", text: money(cf.in_cents, cur), tone: "" },
    {
      key: "net", label: "Net", swatch: null, text: signedMoney(cf.net_cents, cur),
      tone: cf.net_cents > 0 ? "text-treasury" : cf.net_cents < 0 ? "text-seal" : "",
    },
  ];

  return (
    <Panel id="cash-flow" title="Cash flow">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-6 border-t pt-5 sm:grid-cols-3">
        {figures.map((f) => (
          <div key={f.key}
               className={cn("min-w-0", f.key === "net" && "max-sm:col-span-2 max-sm:border-t max-sm:pt-5")}>
            <dt className="flex items-center gap-2 text-sm text-muted-ink">
              {f.swatch && <Swatch color={f.swatch} />}
              {f.label}
            </dt>
            <dd className={cn("mt-2 min-w-0 [overflow-wrap:anywhere]", f.tone)}>
              <Figure text={f.text} className="text-[1.6rem] sm:text-[2.35rem] lg:text-[2.9rem]" />
            </dd>
          </div>
        ))}
      </dl>

      <div className="mt-8">
        <div role="img" aria-label="Money in and out for the last 12 months" className="h-56 sm:h-64">
          <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 240 }}>
            <BarChart data={rows} accessibilityLayer={false} barGap={2} barCategoryGap="22%"
                      margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--hairline)" />
              <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--hairline-strong)" }}
                     tick={{ fill: "var(--muted-ink)", fontSize: 12 }} interval="preserveStartEnd"
                     minTickGap={4} />
              <YAxis tickLine={false} axisLine={false} width={52}
                     tick={{ fill: "var(--muted-ink)", fontSize: 12 }}
                     tickFormatter={(v: number) => compact(v, cur)} />
              <Tooltip cursor={{ fill: "var(--wash)" }} isAnimationActive={!reduced}
                       content={(p) => (
                         <ChartTooltip active={p.active}
                                       payload={p.payload as unknown as { payload: Row }[]}
                                       currency={cur} />
                       )} />
              <Bar dataKey="out" name="Money out" fill="var(--chart-3)" radius={[2, 2, 0, 0]}
                   isAnimationActive={!reduced}>
                {rows.map((r) => <Cell key={r.month} fillOpacity={r.inPeriod ? 1 : 0.4} />)}
              </Bar>
              <Bar dataKey="in" name="Money in" fill="var(--chart-1)" radius={[2, 2, 0, 0]}
                   isAnimationActive={!reduced}>
                {rows.map((r) => <Cell key={r.month} fillOpacity={r.inPeriod ? 1 : 0.4} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
        <table className="sr-only">
          <caption>Money in and out by month, last 12 months</caption>
          <thead>
            <tr><th scope="col">Month</th><th scope="col">Money out</th><th scope="col">Money in</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.month}>
                <th scope="row">{r.full}</th>
                <td>{money(r.out, cur)}</td>
                <td>{money(r.in, cur)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-sm text-muted-ink">
          Last 12 months. Months before the chosen period are dimmed.
        </p>
      </div>
    </Panel>
  );
}

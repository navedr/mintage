import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import {
  Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { LoadState, PageHeader } from "@/components/Layout";
import { MerchantLink } from "@/components/MerchantLink";
import { PeriodPicker } from "@/components/PeriodPicker";
import {
  CurrencyNote, Empty, Figure, Panel, RankedBars, compactMoney, monthFull, monthTick,
  useReducedMotion,
} from "@/components/overview/shared";
import { usePeriodParam } from "@/hooks/usePeriod";
import { api } from "@/lib/api";
import { humanize, money, plural, shortDate, subcategoryLabel } from "@/lib/format";
import { withPeriod } from "@/lib/period";
import type { CategoryDetail } from "@/lib/types";

type MonthRow = { month: string; label: string; full: string; cents: number; inPeriod: boolean };

function MonthTooltip({ active, payload, currency }: {
  active?: boolean; payload?: { payload: MonthRow }[]; currency: string;
}) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="rounded-md border bg-raised px-3 py-2 text-sm shadow-sm">
      <div className="font-medium">{r.full}</div>
      <div className="figures">{money(r.cents, currency)}</div>
    </div>
  );
}

function MonthsPanel({ d, name, periodStart }: { d: CategoryDetail; name: string; periodStart: string }) {
  const reduced = useReducedMotion();
  const startMonth = periodStart.slice(0, 7);
  const rows: MonthRow[] = d.months.map((m) => ({
    month: m.month, label: monthTick(m.month), full: monthFull(m.month), cents: m.cents,
    inPeriod: m.month >= startMonth,
  }));
  const hasData = rows.some((r) => r.cents !== 0);
  return (
    <Panel id="category-months" title="Last 24 months">
      {!hasData ? <Empty>No {name.toLowerCase()} spending in the last 24 months.</Empty> : (
        <div className="border-t pt-5">
          <div role="img" aria-label={`${name} spending by month, last 24 months`} className="h-56 sm:h-64">
            <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 240 }}>
              <BarChart data={rows} accessibilityLayer={false} barCategoryGap="18%"
                        margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--hairline)" />
                <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--hairline-strong)" }}
                       tick={{ fill: "var(--muted-ink)", fontSize: 12 }} interval="preserveStartEnd"
                       minTickGap={6} />
                <YAxis tickLine={false} axisLine={false} width={52}
                       tick={{ fill: "var(--muted-ink)", fontSize: 12 }}
                       tickFormatter={(v: number) => compactMoney(v, d.currency)} />
                <Tooltip cursor={{ fill: "var(--wash)" }} isAnimationActive={!reduced}
                         content={(p) => (
                           <MonthTooltip active={p.active} currency={d.currency}
                                         payload={p.payload as unknown as { payload: MonthRow }[]} />
                         )} />
                <Bar dataKey="cents" name="Spent" fill="var(--chart-3)" radius={[2, 2, 0, 0]}
                     isAnimationActive={!reduced}>
                  {rows.map((r) => <Cell key={r.month} fillOpacity={r.inPeriod ? 1 : 0.4} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <table className="sr-only">
            <caption>{name} spending by month, last 24 months</caption>
            <thead><tr><th scope="col">Month</th><th scope="col">Spent</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.month}><th scope="row">{r.full}</th><td>{money(r.cents, d.currency)}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-sm text-muted-ink">Months before the chosen period are dimmed.</p>
        </div>
      )}
    </Panel>
  );
}

export function CategoryPage() {
  const { category = "" } = useParams();
  const { period, start, end, setPeriod } = usePeriodParam();
  const name = humanize(category);
  const q = useQuery({
    queryKey: ["spending-category", category, start, end],
    queryFn: () => api.spendingCategory(category, { start, end }),
    placeholderData: keepPreviousData,
  });

  const header = (
    <>
      <Link to={withPeriod("/spending", period)}
            className="mb-3 inline-flex items-center gap-1.5 text-sm text-muted-ink hover:text-ink">
        <ArrowLeft className="size-4" aria-hidden />Spending
      </Link>
      <PageHeader title={name} aside={<PeriodPicker value={period} onChange={setPeriod} />}>
        {shortDate(start)} to {shortDate(end)}, following your spending rules. Pending transactions
        aren&apos;t counted.
      </PageHeader>
    </>
  );
  if (!q.data) return <div>{header}<LoadState error={q.error} what={`${name.toLowerCase()} spending`} /></div>;

  const d = q.data;
  const total = d.subcategories.reduce((n, s) => n + s.total_cents, 0);
  const txnsHref = withPeriod("/transactions", period, { category });

  return (
    <div>
      {header}
      <div className="mb-12 flex flex-wrap items-end justify-between gap-x-8 gap-y-3 border-t pt-5">
        <dl className="min-w-0">
          <dt className="text-sm text-muted-ink">Spent in this period</dt>
          <dd className="mt-2 [overflow-wrap:anywhere]">
            <Figure text={money(total, d.currency)} className="text-[2rem] sm:text-[2.6rem]" />
          </dd>
          {d.other_currencies.length > 0 && (
            <dd className="mt-2"><CurrencyNote others={d.other_currencies} /></dd>
          )}
        </dl>
        <Link to={txnsHref} className="text-treasury underline underline-offset-4">See transactions</Link>
      </div>
      <div className="space-y-16">
        <MonthsPanel d={d} name={name} periodStart={start} />
        <div className="grid grid-cols-1 gap-x-10 gap-y-16 lg:grid-cols-2">
          <Panel id="category-subs" title="Sub-categories">
            {d.subcategories.length === 0
              ? <Empty>No {name.toLowerCase()} spending in this period.</Empty>
              : (
                <RankedBars currency={d.currency} color="var(--chart-3)" label="Sub-categories"
                            items={d.subcategories.map((s) => ({
                              key: s.key, cents: s.total_cents,
                              label: subcategoryLabel(category, s.key),
                              detail: plural(s.count, "transaction"),
                            }))} />
              )}
          </Panel>
          <Panel id="category-merchants" title="Top merchants">
            {d.merchants.length === 0 ? <Empty>No merchants in this period.</Empty> : (
              <ol aria-label="Top merchants" className="divide-y border-y">
                {d.merchants.map((m) => (
                  <li key={m.key} className="flex items-baseline justify-between gap-4 py-2.5">
                    <div className="min-w-0">
                      <MerchantLink name={m.key} className="block truncate" />
                      <div className="text-sm text-muted-ink">{plural(m.count, "transaction")}</div>
                    </div>
                    <span className="figures shrink-0 whitespace-nowrap">{money(m.total_cents, d.currency)}</span>
                  </li>
                ))}
              </ol>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}

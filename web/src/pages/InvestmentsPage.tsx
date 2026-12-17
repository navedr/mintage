import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import { Fragment, useId, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { SettingsLink } from "@/components/OwnerOnly";
import { LoadState, PageHeader } from "@/components/Layout";
import { PeriodPicker } from "@/components/PeriodPicker";
import {
  CurrencyNote, Empty, Figure, Panel, RankedBars, Swatch, compactMoney, monthFull, monthTick,
  useReducedMotion, SrTable,
} from "@/components/overview/shared";
import { usePeriodParam } from "@/hooks/usePeriod";
import { api } from "@/lib/api";
import { money, plural, securityTypeLabel, shortDate, signedMoney } from "@/lib/format";
import type { InvestmentFigures, InvestmentHolding, Investments } from "@/lib/types";
import { cn } from "@/lib/utils";

type Field = keyof InvestmentFigures;
type Series = { key: Field; label: string; color: string };

const INCOME: Series[] = [
  { key: "dividends_cents", label: "Dividends", color: "var(--chart-1)" },
  { key: "interest_cents", label: "Interest", color: "var(--chart-2)" },
  { key: "fees_cents", label: "Fees", color: "var(--chart-3)" },
];
const CONTRIBUTIONS: Series[] = [
  { key: "deposits_cents", label: "Deposits", color: "var(--chart-1)" },
  { key: "withdrawals_cents", label: "Withdrawals", color: "var(--chart-3)" },
];

/** "+12.3%" / "−4.0%" with a true minus sign. */
function signedPct(ratio: number): string {
  const text = `${Math.abs(ratio * 100).toFixed(1)}%`;
  return ratio > 0 ? `+${text}` : ratio < 0 ? `−${text}` : text;
}

/** Whole-number share of a total: "67%", "<1%". */
function sharePct(ratio: number): string {
  const p = ratio * 100;
  return p > 0 && p < 1 ? "<1%" : `${Math.round(p)}%`;
}

/** Gains in treasury, losses in seal. */
const gainCls = (cents: number) => (cents > 0 ? "text-treasury" : cents < 0 ? "text-seal" : "");

/** A muted dash for a gain or cost basis the brokerage didn't share. */
function Unknown() {
  return (
    <>
      <span aria-hidden className="text-muted-ink">—</span>
      <span className="sr-only">Not known</span>
    </>
  );
}

function Headline({ d }: { d: Investments }) {
  const missing = d.holdings.filter((h) => h.cost_basis_cents === null).length;
  const partial = d.gain_cents !== null && missing > 0;
  return (
    <div className="mb-12 border-t pt-5">
      <dl className="grid grid-cols-1 gap-x-12 gap-y-6 sm:grid-cols-[auto_minmax(0,1fr)] sm:items-start">
        <div className="min-w-0">
          <dt className="text-sm text-muted-ink">Total value</dt>
          <dd className="mt-2 [overflow-wrap:anywhere]">
            <Figure text={money(d.value_cents, d.currency)} className="text-[2rem] sm:text-[2.6rem]" />
          </dd>
        </div>
        <div className="min-w-0">
          <dt className="text-sm text-muted-ink">Total gain</dt>
          {d.gain_cents === null ? (
            <dd className="mt-2 text-[1.6rem] leading-none sm:text-[2.1rem]"><Unknown /></dd>
          ) : (
            <dd className={cn("mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1", gainCls(d.gain_cents))}>
              <Figure text={signedMoney(d.gain_cents, d.currency)} className="text-[1.6rem] sm:text-[2.1rem]" />
              {d.cost_basis_cents ? (
                <span className="figures text-lg">{signedPct(d.gain_cents / d.cost_basis_cents)}</span>
              ) : null}
            </dd>
          )}
          <dd className="mt-2 text-sm text-muted-ink">
            {d.gain_cents === null
              ? "Your brokerage hasn't shared what you paid for these holdings."
              : partial
                ? `Against what you paid. Leaves out ${plural(missing, "holding")} without a cost basis.`
                : "Against what you paid."}
          </dd>
        </div>
      </dl>
      <div className="mt-4 space-y-1 text-sm text-muted-ink">
        {d.as_of && <p>Prices as of {shortDate(d.as_of.slice(0, 10))}.</p>}
        <CurrencyNote others={d.other_currencies} />
      </div>
    </div>
  );
}

function HoldingRow({ h, currency, open, onToggle }: {
  h: InvestmentHolding; currency: string; open: boolean; onToggle: () => void;
}) {
  const label = h.ticker ?? h.name;
  const splitId = useId();
  const rowIds = h.accounts.map((_, i) => `${splitId}-${i}`);
  return (
    <>
      <tr className="border-t align-baseline">
        <th scope="row" className="py-2.5 pr-2 text-left font-normal">
          <span className="font-medium [overflow-wrap:anywhere]">{label}</span>
          {h.ticker && h.name !== h.ticker && (
            <span className="block text-sm text-muted-ink [overflow-wrap:anywhere]">{h.name}</span>
          )}
          <span className="block text-sm text-muted-ink sm:hidden">{sharePct(h.share)} of portfolio</span>
          {h.accounts.length > 1 && (
            <button type="button" onClick={onToggle} aria-expanded={open} aria-controls={rowIds.join(" ")}
                    className="mt-0.5 inline-flex items-center gap-1 rounded-sm text-sm text-muted-ink outline-none hover:text-ink focus-visible:ring-2 focus-visible:ring-ring">
              <span><span className="sr-only">{label} in </span>{plural(h.accounts.length, "account")}</span>
              <ChevronDown aria-hidden
                           className={cn("size-3.5 transition-transform motion-reduce:transition-none", open && "rotate-180")} />
            </button>
          )}
        </th>
        <td className="figures py-2.5 pl-3 text-right whitespace-nowrap">{money(h.value_cents, currency)}</td>
        <td className="figures hidden py-2.5 pl-3 text-right whitespace-nowrap md:table-cell">
          {h.cost_basis_cents === null ? <Unknown /> : money(h.cost_basis_cents, currency)}
        </td>
        <td className="figures py-2.5 pl-3 text-right whitespace-nowrap">
          {h.gain_cents === null ? <Unknown /> : (
            <>
              <span className={cn("block", gainCls(h.gain_cents))}>{signedMoney(h.gain_cents, currency)}</span>
              {h.gain_pct !== null && (
                <span className={cn("block text-sm", gainCls(h.gain_cents))}>{signedPct(h.gain_pct)}</span>
              )}
            </>
          )}
        </td>
        <td className="figures hidden py-2.5 pl-3 text-right text-muted-ink sm:table-cell">{sharePct(h.share)}</td>
      </tr>
      {h.accounts.length > 1 && h.accounts.map((a, i) => (
        <tr key={a.account_id} id={rowIds[i]} hidden={!open} className="text-sm text-muted-ink">
          <td className="py-1.5 pr-2 pl-4">
            <span className="block [overflow-wrap:anywhere]">{a.name}{a.mask ? ` ••${a.mask}` : ""}</span>
          </td>
          <td className="figures py-1.5 pl-3 text-right whitespace-nowrap">{money(a.value_cents, currency)}</td>
          <td className="hidden md:table-cell" />
          <td />
          <td className="hidden sm:table-cell" />
        </tr>
      ))}
    </>
  );
}

function HoldingsPanel({ d }: { d: Investments }) {
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = (id: string) => setOpen((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  return (
    <Panel id="investments-holdings" title="Holdings"
           caption={d.holdings.length ? "Across all your investment accounts" : undefined}>
      {d.holdings.length === 0 ? <Empty>No holdings yet.</Empty> : (
        <table aria-label="Holdings" className="w-full border-b text-left">
          <thead>
            <tr className="text-sm text-muted-ink">
              <th scope="col" className="pb-2 font-normal">Holding</th>
              <th scope="col" className="pb-2 pl-3 text-right font-normal">Value</th>
              <th scope="col" className="hidden pb-2 pl-3 text-right font-normal md:table-cell">Cost basis</th>
              <th scope="col" className="pb-2 pl-3 text-right font-normal">Gain</th>
              <th scope="col" className="hidden pb-2 pl-3 text-right font-normal sm:table-cell">Share</th>
            </tr>
          </thead>
          <tbody>
            {d.holdings.map((h) => (
              <HoldingRow key={h.security_id} h={h} currency={d.currency}
                          open={open.has(h.security_id)} onToggle={() => toggle(h.security_id)} />
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}

function AllocationPanel({ d }: { d: Investments }) {
  const share = (cents: number) => sharePct(d.value_cents > 0 ? cents / d.value_cents : 0);
  const accounts = d.by_account.filter((a) => a.value_cents > 0);
  const types = d.by_type.filter((t) => t.value_cents > 0);
  return (
    <Panel id="investments-allocation" title="Allocation">
      {accounts.length === 0 && types.length === 0 ? <Empty>No holdings yet.</Empty> : (
        <div className="grid grid-cols-1 gap-x-10 gap-y-8 lg:grid-cols-2">
          <div className="min-w-0">
            <h3 className="mb-2 text-sm text-muted-ink">By account</h3>
            <RankedBars currency={d.currency} color="var(--chart-2)" label="Allocation by account"
                        items={accounts.map((a) => ({
                          key: a.account_id, cents: a.value_cents,
                          label: `${a.name}${a.mask ? ` ••${a.mask}` : ""}`,
                          detail: `${a.institution}, ${share(a.value_cents)}`,
                        }))} />
          </div>
          <div className="min-w-0">
            <h3 className="mb-2 text-sm text-muted-ink">By type</h3>
            <RankedBars currency={d.currency} color="var(--chart-2)" label="Allocation by type"
                        items={types.map((t) => ({
                          key: t.type, cents: t.value_cents, label: securityTypeLabel(t.type),
                          detail: share(t.value_cents),
                        }))} />
          </div>
        </div>
      )}
    </Panel>
  );
}

type MonthRow = { month: string; label: string; full: string } & InvestmentFigures;

function MonthTooltip({ active, payload, series, currency }: {
  active?: boolean; payload?: { payload: MonthRow }[]; series: Series[]; currency: string;
}) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="rounded-md border bg-raised px-3 py-2 text-sm shadow-sm">
      <div className="mb-1 font-medium">{r.full}</div>
      <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-0.5">
        {series.map((s) => (
          <Fragment key={s.key}>
            <Swatch color={s.color} />
            <span className="text-muted-ink">{s.label}</span>
            <span className="figures text-right">{money(r[s.key], currency)}</span>
          </Fragment>
        ))}
      </div>
    </div>
  );
}

/** Totals for the period (their swatches double as the chart legend), then grouped monthly bars. */
function MonthlyPanel({ id, title, d, series, chartLabel, empty, extra }: {
  id: string; title: string; d: Investments; series: Series[]; chartLabel: string; empty: string;
  extra?: { label: string; text: string };
}) {
  const reduced = useReducedMotion();
  const rows: MonthRow[] = d.months.map((m) => ({ ...m, label: monthTick(m.month), full: monthFull(m.month) }));
  const hasData = series.some((s) => d.totals[s.key] !== 0);
  return (
    <Panel id={id} title={title}>
      {!hasData ? <Empty>{empty}</Empty> : (
        <div className="border-t pt-5">
          <dl className="mb-6 flex flex-wrap gap-x-10 gap-y-4">
            {series.map((s) => (
              <div key={s.key} className="min-w-0">
                <dt className="flex items-center gap-2 text-sm text-muted-ink"><Swatch color={s.color} />{s.label}</dt>
                <dd className="mt-1.5"><Figure text={money(d.totals[s.key], d.currency)} className="text-[1.35rem]" /></dd>
              </div>
            ))}
            {extra && (
              <div className="min-w-0">
                <dt className="text-sm text-muted-ink">{extra.label}</dt>
                <dd className="mt-1.5"><Figure text={extra.text} className="text-[1.35rem]" /></dd>
              </div>
            )}
          </dl>
          <div role="img" aria-label={chartLabel} className="h-52 sm:h-60">
            <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 220 }}>
              <BarChart data={rows} accessibilityLayer={false} barCategoryGap="22%" barGap={2}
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
                           <MonthTooltip active={p.active} series={series} currency={d.currency}
                                         payload={p.payload as unknown as { payload: MonthRow }[]} />
                         )} />
                {series.map((s) => (
                  <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color}
                       radius={[2, 2, 0, 0]} isAnimationActive={!reduced} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
          <SrTable>
            <caption>{chartLabel}</caption>
            <thead>
              <tr>
                <th scope="col">Month</th>
                {series.map((s) => <th key={s.key} scope="col">{s.label}</th>)}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.month}>
                  <th scope="row">{r.full}</th>
                  {series.map((s) => <td key={s.key}>{money(r[s.key], d.currency)}</td>)}
                </tr>
              ))}
            </tbody>
          </SrTable>
        </div>
      )}
    </Panel>
  );
}

export function InvestmentsPage() {
  const { period, start, end, setPeriod } = usePeriodParam();
  const q = useQuery({
    queryKey: ["investments", start, end],
    queryFn: () => api.investments({ start, end }),
    placeholderData: keepPreviousData,
  });

  const header = (
    <PageHeader title="Investments" aside={<PeriodPicker value={period} onChange={setPeriod} />}>
      Holdings and gains as of the latest prices. Income, costs and contributions cover{" "}
      {shortDate(start)} to {shortDate(end)}.
    </PageHeader>
  );
  if (!q.data) return <div>{header}<LoadState error={q.error} what="your investments" /></div>;

  const d = q.data;
  const nothing = d.holdings.length === 0 && d.value_cents === 0
    && Object.values(d.totals).every((c) => c === 0);
  if (nothing) {
    return (
      <div>
        {header}
        <p className="border-t py-6 text-muted-ink">
          No investment accounts yet.{" "}
          <SettingsLink to="/settings/banks" className="text-treasury underline underline-offset-4">Add a bank</SettingsLink>{" "}
          with a brokerage or retirement account and its holdings appear here after the first sync.
        </p>
        <CurrencyNote others={d.other_currencies} />
      </div>
    );
  }

  const range = `${shortDate(start)} to ${shortDate(end)}`;
  const net = d.totals.deposits_cents - d.totals.withdrawals_cents;
  return (
    <div>
      {header}
      <Headline d={d} />
      <div className="space-y-16">
        <HoldingsPanel d={d} />
        <AllocationPanel d={d} />
        <MonthlyPanel id="investments-income" title="Income and costs" d={d} series={INCOME}
                      chartLabel={`Dividends, interest and fees by month, ${range}`}
                      empty="No dividends, interest or fees in this period." />
        <MonthlyPanel id="investments-contributions" title="Contributions" d={d} series={CONTRIBUTIONS}
                      chartLabel={`Deposits and withdrawals by month, ${range}`}
                      empty="No deposits or withdrawals in this period."
                      extra={{ label: "Net", text: signedMoney(net, d.currency) }} />
      </div>
    </div>
  );
}

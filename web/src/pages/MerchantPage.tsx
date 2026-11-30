import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import {
  Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { LoadState, PageHeader } from "@/components/Layout";
import { TransactionList } from "@/components/TransactionList";
import {
  CurrencyNote, Empty, Figure, Panel, SrTable, Swatch, compactMoney, monthFull, monthTick,
  useReducedMotion,
} from "@/components/overview/shared";
import { ApiError, api, errorText } from "@/lib/api";
import { humanize, longDate, money, signedMoney } from "@/lib/format";
import { periodRange } from "@/lib/period";
import type { Merchant } from "@/lib/types";
import { cn } from "@/lib/utils";

const link = "text-treasury underline underline-offset-4";

/** Totals are net money out: shown plainly, or as "+$50.00" in treasury when more came back. */
function NetFigure({ cents, currency, className }: { cents: number; currency: string; className: string }) {
  return (
    <span className={cn(cents < 0 && "text-treasury")}>
      <Figure text={cents < 0 ? signedMoney(-cents, currency) : money(cents, currency)} className={className} />
    </span>
  );
}

function howOften(m: Merchant): string {
  if (m.median_gap_days === null) return m.count <= 1 ? "Only once so far" : "All on one day";
  return m.median_gap_days <= 1 ? "About every day" : `About every ${m.median_gap_days} days`;
}

/** Five years back from `today` (the transactions endpoint's longest period), as YYYY-MM-DD. */
function fiveYearsBefore(today: string): string {
  const [y, m, d] = today.split("-").map(Number);
  const t = new Date(y - 5, m - 1, d + 1);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`;
}

type Row = { month: string; label: string; full: string; out: number; in: number };

function ChartTooltip({ active, payload, currency }: {
  active?: boolean; payload?: { payload: Row }[]; currency: string;
}) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="rounded-md border bg-raised px-3 py-2 text-sm shadow-sm">
      <div className="mb-1 font-medium">{r.full}</div>
      <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-0.5">
        <Swatch color="var(--chart-3)" /><span className="text-muted-ink">Spent</span>
        <span className="figures text-right">{money(r.out, currency)}</span>
        <Swatch color="var(--chart-1)" /><span className="text-muted-ink">Refunds and money in</span>
        <span className="figures text-right">{money(r.in, currency)}</span>
      </div>
    </div>
  );
}

function MonthsPanel({ m }: { m: Merchant }) {
  const reduced = useReducedMotion();
  const rows: Row[] = m.months.map((x) => ({
    month: x.month, label: monthTick(x.month), full: monthFull(x.month), out: x.out_cents, in: x.in_cents,
  }));
  const hasData = rows.some((r) => r.out || r.in);
  return (
    <Panel id="merchant-months" title="Last 24 months">
      {!hasData ? <Empty>Nothing from this merchant in the last 24 months.</Empty> : (
        <div className="border-t pt-5">
          <div role="img" aria-label={`Money to and from ${m.merchant} by month, last 24 months`}
               className="h-52 sm:h-60">
            <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 220 }}>
              <BarChart data={rows} accessibilityLayer={false} barGap={1} barCategoryGap="18%"
                        margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--hairline)" />
                <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--hairline-strong)" }}
                       tick={{ fill: "var(--muted-ink)", fontSize: 12 }} interval="preserveStartEnd"
                       minTickGap={6} />
                <YAxis tickLine={false} axisLine={false} width={52}
                       tick={{ fill: "var(--muted-ink)", fontSize: 12 }}
                       tickFormatter={(v: number) => compactMoney(v, m.currency)} />
                <Tooltip cursor={{ fill: "var(--wash)" }} isAnimationActive={!reduced}
                         content={(p) => (
                           <ChartTooltip active={p.active} currency={m.currency}
                                         payload={p.payload as unknown as { payload: Row }[]} />
                         )} />
                <Bar dataKey="out" name="Spent" fill="var(--chart-3)" radius={[2, 2, 0, 0]}
                     isAnimationActive={!reduced} />
                <Bar dataKey="in" name="Refunds and money in" fill="var(--chart-1)" radius={[2, 2, 0, 0]}
                     isAnimationActive={!reduced} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5 text-sm text-muted-ink" aria-hidden>
            <span className="flex items-center gap-2"><Swatch color="var(--chart-3)" />Spent</span>
            <span className="flex items-center gap-2"><Swatch color="var(--chart-1)" />Refunds and money in</span>
          </div>
          <SrTable>
            <caption>Money to and from {m.merchant} by month, last 24 months</caption>
            <thead>
              <tr><th scope="col">Month</th><th scope="col">Spent</th><th scope="col">Refunds and money in</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.month}>
                  <th scope="row">{r.full}</th>
                  <td>{money(r.out, m.currency)}</td>
                  <td>{money(r.in, m.currency)}</td>
                </tr>
              ))}
            </tbody>
          </SrTable>
        </div>
      )}
    </Panel>
  );
}

export function MerchantPage() {
  const { key = "" } = useParams();
  const q = useQuery({ queryKey: ["merchant", key], queryFn: () => api.merchant(key) });

  if (!q.data) {
    const unknown = q.error instanceof ApiError && q.error.code === "unknown_merchant";
    if (!unknown) {
      return <div><PageHeader title={key} /><LoadState error={q.error} what="this merchant" /></div>;
    }
    // No settled transactions, but there may be pending ones: list whatever there is.
    const today = periodRange("month").end;
    return (
      <div>
        <PageHeader title={key}>No settled transactions from this merchant yet.</PageHeader>
        <Panel id="merchant-transactions" title="Transactions" caption="Last 5 years, pending included">
          <TransactionList filter={{ start: fiveYearsBefore(today), end: today, merchant: key }} showAccount
                           empty={(
                             <div className="border-t py-6">
                               <p className="text-muted-ink">{errorText(q.error)}</p>
                               <Link to="/transactions" className={cn(link, "mt-3 inline-block")}>
                                 Search transactions
                               </Link>
                             </div>
                           )} />
        </Panel>
      </div>
    );
  }

  const m = q.data;
  const today = periodRange("month").end;
  const earliest = fiveYearsBefore(today);
  const txStart = m.first_date < earliest ? earliest : m.first_date;
  const big = "text-[1.6rem] sm:text-[2.35rem]";
  const small = "text-[1.35rem] sm:text-[1.6rem]";

  return (
    <div>
      <PageHeader title={m.merchant}>
        {m.category && (
          <><Link to={`/spending/${encodeURIComponent(m.category)}`} className={link}>{humanize(m.category)}</Link>. </>
        )}
        {m.count === 1
          ? `Once, on ${longDate(m.first_date)}.`
          : `Since ${longDate(m.first_date)}, most recently ${longDate(m.last_date)}.`}{" "}
        Pending transactions aren&apos;t counted in these figures.
      </PageHeader>

      <dl className="mb-14 grid grid-cols-2 gap-x-6 gap-y-6 border-t pt-5 sm:grid-cols-6">
        <div className="min-w-0 sm:col-span-3">
          <dt className="text-sm text-muted-ink">Last 12 months</dt>
          <dd className="mt-2 [overflow-wrap:anywhere]">
            <NetFigure cents={m.total_12m_cents} currency={m.currency} className={big} />
          </dd>
        </div>
        <div className="min-w-0 sm:col-span-3">
          <dt className="text-sm text-muted-ink">All time</dt>
          <dd className="mt-2 [overflow-wrap:anywhere]">
            <NetFigure cents={m.total_cents} currency={m.currency} className={big} />
          </dd>
        </div>
        <div className="min-w-0 sm:col-span-2">
          <dt className="text-sm text-muted-ink">Transactions</dt>
          <dd className="figures mt-2 text-[1.35rem] font-semibold leading-none sm:text-[1.6rem]">
            {m.count.toLocaleString("en-US")}
          </dd>
        </div>
        <div className="min-w-0 sm:col-span-2">
          <dt className="text-sm text-muted-ink">Average</dt>
          <dd className="mt-2 [overflow-wrap:anywhere]">
            <NetFigure cents={m.average_cents} currency={m.currency} className={small} />
          </dd>
        </div>
        <div className="col-span-2 min-w-0 sm:col-span-2">
          <dt className="text-sm text-muted-ink">How often</dt>
          <dd className="mt-2 text-lg font-medium leading-tight">{howOften(m)}</dd>
        </div>
      </dl>
      <CurrencyNote others={m.other_currencies} className="-mt-10 mb-14" />

      <div className="space-y-16">
        <MonthsPanel m={m} />
        <Panel id="merchant-accounts" title="Accounts">
          <ul aria-label="Accounts used" className="divide-y border-y">
            {m.accounts.map((a) => (
              <li key={a.account_id} className="py-2.5">{a.name}{a.mask ? ` ••${a.mask}` : ""}</li>
            ))}
          </ul>
        </Panel>
        <Panel id="merchant-transactions" title="Transactions"
               caption={txStart > m.first_date ? "Last 5 years, pending included" : "Pending included"}>
          <TransactionList filter={{ start: txStart, end: today, merchant: m.merchant }} showAccount
                           empty={<Empty>No transactions from this merchant.</Empty>} />
        </Panel>
      </div>
    </div>
  );
}

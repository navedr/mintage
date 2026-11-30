import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { LoadState, PageHeader } from "@/components/Layout";
import { MerchantLink } from "@/components/MerchantLink";
import { Segmented } from "@/components/Segmented";
import { CurrencyNote, Empty, Figure, Panel } from "@/components/overview/shared";
import { api } from "@/lib/api";
import { cadenceLabel, humanize, longDate, money, plural, shortDate } from "@/lib/format";
import type { RecurringItem } from "@/lib/types";
import { cn } from "@/lib/utils";

type SortKey = "monthly" | "next";
const SORTS: { key: SortKey; label: string }[] = [
  { key: "monthly", label: "Monthly cost" },
  { key: "next", label: "Next date" },
];

function sorted(items: RecurringItem[], by: SortKey): RecurringItem[] {
  if (by === "monthly") return items; // the API already orders by monthly cost
  return [...items].sort((a, b) => a.next_date.localeCompare(b.next_date) || b.monthly_cents - a.monthly_cents);
}

function accountsText(item: RecurringItem): string {
  return item.accounts.map((a) => `${a.name}${a.mask ? ` ••${a.mask}` : ""}`).join(", ");
}

function PriceChange({ item }: { item: RecurringItem }) {
  const d = item.price_change_cents;
  if (d === null) return null;
  const up = d > 0;
  return (
    <span className={cn("ml-2 inline-block rounded-sm border px-1.5 text-xs leading-5 whitespace-nowrap",
                        up && item.direction === "out" ? "border-seal/40 text-seal" : "text-muted-ink")}>
      {up ? "Up" : "Down"} {money(Math.abs(d), item.currency)}
    </span>
  );
}

const COLS = "md:grid-cols-[minmax(0,1fr)_8rem_8rem_7rem]";

function ItemList({ items, label, stopped }: { items: RecurringItem[]; label: string; stopped?: boolean }) {
  return (
    <>
      <div aria-hidden className={`hidden border-t pt-2 pb-1 text-sm text-muted-ink md:grid md:gap-x-4 ${COLS}`}>
        <span>{label}</span>
        <span className="text-right">Usually</span>
        <span className="text-right">Per month</span>
        <span className="text-right">{stopped ? "Last" : "Next"}</span>
      </div>
      <ul className="divide-y border-y">
        {items.map((it) => (
          <li key={`${it.merchant}|${it.direction}|${it.currency}`}
              className={`grid grid-cols-1 gap-x-4 gap-y-1 py-3 md:items-baseline ${COLS}`}>
            <div className="min-w-0">
              <MerchantLink name={it.merchant} className="font-medium [overflow-wrap:anywhere]" />
              <PriceChange item={it} />
              <div className="text-sm text-muted-ink">
                {cadenceLabel(it.cadence)}{it.category ? `, ${humanize(it.category).toLowerCase()}` : ""}
              </div>
              <div className="truncate text-sm text-muted-ink">{accountsText(it)}</div>
            </div>
            <div className="flex flex-wrap gap-x-4 text-sm md:contents md:text-base">
              <span className="figures md:text-right">
                <span className="text-muted-ink md:hidden">Usually </span>{money(it.typical_cents, it.currency)}
              </span>
              <span className="figures md:text-right">
                <span className="text-muted-ink md:hidden">Per month </span>{money(it.monthly_cents, it.currency)}
              </span>
              <span className="figures md:text-right">
                {stopped
                  ? <><span className="text-muted-ink md:hidden">Last </span>{longDate(it.last_date)}</>
                  : <><span className="text-muted-ink md:hidden">Next </span>{shortDate(it.next_date)}</>}
              </span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

export function RecurringPage() {
  const [sort, setSort] = useState<SortKey>("monthly");
  const q = useQuery({ queryKey: ["recurring"], queryFn: api.recurring });
  const header = (
    <PageHeader title="Recurring">
      Subscriptions, bills and regular income, found from charges that repeat at a steady amount.
    </PageHeader>
  );
  if (!q.data) {
    return <div>{header}<LoadState error={q.error} what="recurring charges" /></div>;
  }
  const d = q.data;
  const picker = <Segmented label="Sort by" options={SORTS} value={sort} onChange={setSort} className="mb-4" />;

  return (
    <div>
      {header}
      <dl className="mb-12 border-t pt-5">
        <dt className="text-sm text-muted-ink">Recurring charges each month</dt>
        <dd className="mt-2 [overflow-wrap:anywhere]">
          <Figure text={money(d.monthly_out_cents, d.currency)} className="text-[2rem] sm:text-[2.6rem]" />
        </dd>
        <dd className="mt-2 text-sm text-muted-ink">
          {d.out.length > 0 ? `${plural(d.out.length, "active charge")}.` : null}
          <CurrencyNote others={d.other_currencies} />
        </dd>
      </dl>
      <div className="space-y-14">
        <Panel id="recurring-out" title="Charges" aside={d.out.length > 1 ? picker : undefined}>
          {d.out.length === 0
            ? <Empty>No recurring charges found yet. A charge shows up here after three similar payments at a steady rhythm.</Empty>
            : <ItemList items={sorted(d.out, sort)} label="Merchant" />}
        </Panel>
        <Panel id="recurring-in" title="Income">
          {d.income.length === 0
            ? <Empty>No regular income found.</Empty>
            : <ItemList items={sorted(d.income, "monthly")} label="From" />}
        </Panel>
        <Panel id="recurring-stopped" title="Stopped" caption="Expected but not seen lately">
          {d.stopped.length === 0
            ? <Empty>Nothing has stopped in the last few months.</Empty>
            : <ItemList items={d.stopped} label="Merchant" stopped />}
        </Panel>
      </div>
    </div>
  );
}

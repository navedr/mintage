import { MerchantLink } from "@/components/MerchantLink";
import { humanize, money, plural } from "@/lib/format";
import { withPeriod, type PeriodKey } from "@/lib/period";
import type { CurrencyBlock } from "@/lib/types";
import { Empty, Panel, RankedBars, type BarItem } from "./shared";

export function SpendingPanel({ block, period }: { block?: CurrencyBlock; period: PeriodKey }) {
  const groups = block?.categories.groups ?? [];
  const other = block?.categories.other_cents ?? 0;
  if (!block || (groups.length === 0 && other <= 0)) {
    return (
      <Panel id="spending" title="Spending breakdown">
        <Empty>No spending in this period.</Empty>
      </Panel>
    );
  }
  const items: BarItem[] = groups.map((g) => ({
    key: g.key, label: humanize(g.key), cents: g.total_cents,
    href: withPeriod(`/spending/${encodeURIComponent(g.key)}`, period),
  }));
  // "Everything else" has no page of its own: the Spending page lists every category.
  if (other > 0) {
    items.push({ key: "__rest", label: "Everything else", cents: other, rest: true,
                 href: withPeriod("/spending", period) });
  }

  return (
    <Panel id="spending" title="Spending breakdown">
      <div className="grid grid-cols-1 gap-x-10 gap-y-8 lg:grid-cols-2">
        <div>
          <h3 className="mb-2 text-sm text-muted-ink">By category</h3>
          <RankedBars items={items} currency={block.currency} color="var(--chart-3)"
                      label="Spending by category" />
        </div>
        <div>
          <h3 className="mb-2 text-sm text-muted-ink">Top merchants</h3>
          {block.merchants.length === 0 ? (
            <Empty>No merchants in this period.</Empty>
          ) : (
            <ol aria-label="Top merchants" className="divide-y border-y">
              {block.merchants.map((m) => (
                <li key={m.key} className="flex items-baseline justify-between gap-4 py-2.5">
                  <div className="min-w-0">
                    <MerchantLink name={m.key} className="block truncate" />
                    <div className="text-sm text-muted-ink">{plural(m.count, "transaction")}</div>
                  </div>
                  <span className="figures shrink-0 whitespace-nowrap">
                    {money(m.total_cents, block.currency)}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </Panel>
  );
}

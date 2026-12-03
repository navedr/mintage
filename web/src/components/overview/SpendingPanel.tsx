import { Link } from "react-router";
import { UNKNOWN_MERCHANT, merchantHref } from "@/components/MerchantLink";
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
              {block.merchants.map((m) => {
                const href = merchantHref(m.key);
                const row = (
                  <>
                    <div className="min-w-0">
                      <span className={href
                        ? "block truncate underline-offset-[3px] group-hover:underline"
                        : "block truncate text-muted-ink"}>
                        {m.key === UNKNOWN_MERCHANT ? "Unknown merchant" : m.key}
                      </span>
                      <div className="text-sm text-muted-ink">{plural(m.count, "transaction")}</div>
                    </div>
                    <span className="figures shrink-0 whitespace-nowrap">
                      {money(m.total_cents, block.currency)}
                    </span>
                  </>
                );
                const rowCls = "flex items-baseline justify-between gap-4 py-2.5";
                return (
                  <li key={m.key}>
                    {href ? (
                      <Link to={href} className={`group ${rowCls} outline-offset-2 hover:bg-wash/60 focus-visible:outline-2`}>
                        {row}
                      </Link>
                    ) : (
                      <div className={rowCls}>{row}</div>
                    )}
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      </div>
    </Panel>
  );
}

import { Link } from "react-router";
import { money, plural } from "@/lib/format";
import type { PeriodKey } from "@/lib/period";
import type { CurrencyBlock } from "@/lib/types";
import { Empty, Panel, linkCls } from "./shared";

export function txnHref(accountId: string, period?: PeriodKey): string {
  const sp = new URLSearchParams({ account: accountId });
  if (period) sp.set("period", period);
  return `/transactions?${sp.toString()}`;
}

export function AccountsPanel({ block, period }: { block?: CurrencyBlock; period: PeriodKey }) {
  const accounts = block?.accounts ?? [];
  const caption = "Everything in and out, including transfers";
  if (!block || accounts.length === 0) {
    return (
      <Panel id="by-account" title="Transactions by account" caption={caption}>
        <Empty>No account activity in this period.</Empty>
      </Panel>
    );
  }
  const cols = "md:grid-cols-[minmax(0,1fr)_9rem_9rem_8rem]";
  return (
    <Panel id="by-account" title="Transactions by account" caption={caption}>
      <div aria-hidden className={`hidden border-t pt-2 pb-1 text-sm text-muted-ink md:grid md:gap-x-4 ${cols}`}>
        <span>Account</span>
        <span className="text-right">Money out</span>
        <span className="text-right">Money in</span>
        <span className="text-right">Count</span>
      </div>
      <ul className="divide-y border-y">
        {accounts.map((a) => (
          <li key={a.account_id} className={`grid grid-cols-1 gap-x-4 gap-y-1 py-3 md:items-baseline ${cols}`}>
            <div className="min-w-0">
              <Link to={txnHref(a.account_id, period)} className={linkCls}>
                {a.name}{a.mask ? ` ••${a.mask}` : ""}
              </Link>
              <div className="truncate text-sm text-muted-ink">{a.institution}</div>
            </div>
            <div className="flex flex-wrap gap-x-4 text-sm md:contents md:text-base">
              <span className="figures md:text-right">
                <span className="text-muted-ink md:hidden">Out </span>{money(a.out_cents, block.currency)}
              </span>
              <span className="figures md:text-right">
                <span className="text-muted-ink md:hidden">In </span>{money(a.in_cents, block.currency)}
              </span>
              <span className="text-muted-ink md:text-right md:text-ink">
                <span className="md:hidden">{plural(a.count, "transaction")}</span>
                <span className="figures max-md:hidden">{a.count.toLocaleString("en-US")}</span>
              </span>
            </div>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

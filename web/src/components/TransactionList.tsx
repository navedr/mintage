import { useInfiniteQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { LoadState } from "@/components/Layout";
import { MerchantLink } from "@/components/MerchantLink";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { shortDate, signedMoney, txnCategory } from "@/lib/format";
import type { TxnRow } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE = 50;

export type TxnFilter = {
  start: string; end: string; account_id?: string; q?: string; merchant?: string; category?: string; txn?: string;
};

function Row({ t, showAccount }: { t: TxnRow; showAccount: boolean }) {
  const income = t.amount_cents < 0;
  const title = t.merchant_name ?? t.name;
  const sub = t.merchant_name && t.merchant_name !== t.name ? t.name : null;
  const dot = "max-xl:before:mr-1.5 max-xl:before:content-['·'] xl:before:hidden";
  return (
    <li className={cn(
      "grid grid-cols-[1fr_auto] gap-x-4 gap-y-0.5 py-3.5 xl:items-baseline",
      showAccount
        ? "xl:grid-cols-[4.5rem_minmax(0,1fr)_9rem_11rem_8rem]"
        : "xl:grid-cols-[4.5rem_minmax(0,1fr)_9rem_8rem]")}>
      <div className="min-w-0 xl:order-2">
        <div className="flex items-center gap-2">
          <MerchantLink name={title} className="min-w-0 truncate font-medium" />
          {t.pending && (
            <span className="shrink-0 rounded-full border border-copper/50 px-2 py-px text-xs text-copper">
              Pending
            </span>
          )}
        </div>
        {sub && <div className="truncate text-sm text-muted-ink">{sub}</div>}
      </div>
      <div className={cn("figures text-right whitespace-nowrap xl:order-last",
                         t.pending ? "text-muted-ink" : income ? "text-treasury" : "text-ink")}>
        {signedMoney(-t.amount_cents, t.currency)}
      </div>
      <div className="col-span-2 flex flex-wrap text-sm text-muted-ink xl:contents">
        <span className="figures xl:order-1">{shortDate(t.date)}</span>
        <span className={cn("xl:order-3", t.category_primary && `${dot} before:ml-1.5`)}>
          {txnCategory(t.category_primary, t.category_detailed)}
        </span>
        {/* Phones: the account gets its own line, so a wrap never starts with a stray dot. */}
        {showAccount && (
          <span className="min-w-0 truncate max-xl:basis-full xl:order-4">
            {t.account_name}{t.account_mask ? ` ••${t.account_mask}` : ""}
          </span>
        )}
      </div>
    </li>
  );
}

/**
 * The paged transaction list shared by Transactions and the merchant page: a count, the rows
 * (deduplicated across pages, newest first, pending tagged) and a "Load N more" button.
 * `empty` is shown when nothing matches the filter. With `limit`, only the newest `limit` rows
 * show and there is no "Load more": the caller links to the full list instead.
 */
export function TransactionList({ filter, showAccount, empty, limit }: {
  filter: TxnFilter; showAccount: boolean; empty: ReactNode; limit?: number;
}) {
  const { start, end, account_id = "", q = "", merchant = "", category = "", txn = "" } = filter;
  const txns = useInfiniteQuery({
    queryKey: ["transactions", start, end, account_id, q, merchant, category, txn],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      api.transactions({ start, end, account_id, q, merchant, category, txn, offset: pageParam }),
    getNextPageParam: (last, all) => {
      if (last.rows.length === 0) return undefined;
      const loaded = all.reduce((n, p) => n + p.rows.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
  });

  if (!txns.data) return <LoadState error={txns.error} what="your transactions" />;

  const seen = new Set<string>();
  const rows = txns.data.pages.flatMap((p) => p.rows).filter((t) => {
    if (seen.has(t.id)) return false;
    seen.add(t.id);
    return true;
  });
  const total = txns.data.pages[0]?.total ?? 0;
  const remaining = total - rows.length;
  if (total === 0) return <>{empty}</>;

  return (
    <>
      <p className="figures mb-2 text-sm text-muted-ink" aria-live="polite">
        {`${total.toLocaleString("en-US")} ${total === 1 ? "transaction" : "transactions"}`}
      </p>
      <ul className="divide-y border-y">
        {(limit === undefined ? rows : rows.slice(0, limit)).map((t) =>
          <Row key={t.id} t={t} showAccount={showAccount} />)}
      </ul>
      {limit === undefined && txns.error && (
        <p role="alert" className="mt-3 text-seal">Couldn&apos;t load more. Try again.</p>
      )}
      {limit === undefined && txns.hasNextPage && (
        <Button variant="outline" className="mt-5" disabled={txns.isFetchingNextPage}
                onClick={() => txns.fetchNextPage()}>
          Load {Math.min(PAGE, remaining)} more
        </Button>
      )}
    </>
  );
}

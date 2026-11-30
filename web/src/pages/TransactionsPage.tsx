import { useInfiniteQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { LoadState, PageHeader } from "@/components/Layout";
import { MerchantLink } from "@/components/MerchantLink";
import { PeriodPicker } from "@/components/PeriodPicker";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useOverview } from "@/hooks/useAdmin";
import { api } from "@/lib/api";
import { shortDate, signedMoney, txnCategory } from "@/lib/format";
import { DEFAULT_PERIOD, isPeriodKey, periodRange, type PeriodKey } from "@/lib/period";
import type { Account, TxnRow } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE = 50;
const selectCls =
  "h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-3 py-1 text-base shadow-xs " +
  "outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring " +
  "focus-visible:ring-offset-2 focus-visible:ring-offset-background md:text-sm";

function AccountPicker({ accounts, value, onChange }: {
  accounts: Account[]; value: string; onChange: (id: string) => void;
}) {
  const byBank = new Map<string, Account[]>();
  for (const a of accounts) byBank.set(a.institution, [...(byBank.get(a.institution) ?? []), a]);
  return (
    <select aria-label="Account" className={selectCls} value={value}
            onChange={(e) => onChange(e.target.value)}>
      <option value="">All accounts</option>
      {[...byBank.entries()].map(([bank, list]) => (
        <optgroup key={bank} label={bank}>
          {list.map((a) => (
            <option key={a.id} value={a.id}>{a.name}{a.mask ? ` ••${a.mask}` : ""}</option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}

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

export function TransactionsPage() {
  const [params, setParams] = useSearchParams();
  const accountParam = params.get("account") ?? "";
  const periodParam = params.get("period");
  const period: PeriodKey = isPeriodKey(periodParam) ? periodParam : DEFAULT_PERIOD;
  const q = params.get("q") ?? "";
  const { start, end } = periodRange(period); // cheap; recomputed so `end` follows midnight

  const overview = useOverview();
  // An id the owner can't see (stale link, hidden account) counts as "All accounts".
  const known = overview.data?.accounts.some((a) => a.id === accountParam && !a.hidden);
  const account = overview.data && !known ? "" : accountParam;

  function patch(next: Record<string, string>) {
    setParams((prev) => {
      const sp = new URLSearchParams(prev);
      for (const [k, v] of Object.entries(next)) {
        if (v) sp.set(k, v); else sp.delete(k);
      }
      return sp;
    }, { replace: true });
  }

  // The box keeps what's typed; the URL (and the query) follow 300ms after typing stops.
  const [draft, setDraft] = useState(q);
  useEffect(() => setDraft((d) => (d.trim() === q ? d : q)), [q]);
  useEffect(() => {
    if (overview.data && accountParam && !known) patch({ account: "" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [overview.data, accountParam, known]);
  useEffect(() => {
    if (draft.trim() === q) return;
    const id = setTimeout(() => patch({ q: draft.trim() }), 300);
    return () => clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft, q]);

  const txns = useInfiniteQuery({
    queryKey: ["transactions", start, end, account, q],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      api.transactions({ start, end, account_id: account, q, offset: pageParam }),
    getNextPageParam: (last, all) => {
      if (last.rows.length === 0) return undefined;
      const loaded = all.reduce((n, p) => n + p.rows.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
  });

  if (!overview.data) return <LoadState error={overview.error} what="your transactions" />;
  const accounts = overview.data.accounts.filter((a) => !a.hidden);

  const seen = new Set<string>();
  const rows = (txns.data?.pages.flatMap((p) => p.rows) ?? []).filter((t) => {
    if (seen.has(t.id)) return false;
    seen.add(t.id);
    return true;
  });
  const total = txns.data?.pages[0]?.total ?? 0;
  const remaining = total - rows.length;

  let body;
  if (overview.data.accounts.length === 0) {
    body = (
      <p className="border-t py-6 text-muted-ink">
        No accounts yet. <Link to="/settings/banks" className="text-treasury underline underline-offset-4">Add a bank</Link>{" "}
        and its transactions appear here after the first sync.
      </p>
    );
  } else if (!txns.data) {
    body = <LoadState error={txns.error} what="your transactions" />;
  } else if (total === 0) {
    body = q ? (
      <div className="border-t py-6">
        <p className="text-muted-ink">Nothing matches “{q}”.</p>
        <Button variant="outline" size="sm" className="mt-3" onClick={() => patch({ q: "" })}>
          Clear search
        </Button>
      </div>
    ) : (
      <p className="border-t py-6 text-muted-ink">No transactions in this period.</p>
    );
  } else {
    body = (
      <>
        <ul className="divide-y border-y">
          {rows.map((t) => <Row key={t.id} t={t} showAccount={!account} />)}
        </ul>
        {txns.error && (
          <p role="alert" className="mt-3 text-seal">Couldn&apos;t load more. Try again.</p>
        )}
        {txns.hasNextPage && (
          <Button variant="outline" className="mt-5" disabled={txns.isFetchingNextPage}
                  onClick={() => txns.fetchNextPage()}>
            Load {Math.min(PAGE, remaining)} more
          </Button>
        )}
      </>
    );
  }

  return (
    <div>
      <PageHeader title="Transactions">
        Money in and out as your bank shows it, newest first. Pending transactions are included.
      </PageHeader>

      <div className="mb-6 grid grid-cols-1 gap-3 md:grid-cols-[minmax(0,16rem)_minmax(0,1fr)] md:items-start">
        <AccountPicker accounts={accounts} value={account}
                       onChange={(id) => patch({ account: id })} />
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-ink"
                  aria-hidden />
          <Input type="search" aria-label="Search transactions" placeholder="Search merchant or description"
                 className="pl-9" value={draft} onChange={(e) => setDraft(e.target.value)} />
        </div>
        <div className="md:col-span-2">
          <PeriodPicker value={period} onChange={(k) => patch({ period: k === DEFAULT_PERIOD ? "" : k })} />
        </div>
      </div>

      {txns.data && total > 0 && (
        <p className="figures mb-2 text-sm text-muted-ink" aria-live="polite">
          {`${total.toLocaleString("en-US")} ${total === 1 ? "transaction" : "transactions"}`}
        </p>
      )}
      {body}
    </div>
  );
}

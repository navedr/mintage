import { Search, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { SettingsLink } from "@/components/OwnerOnly";
import { AlertList, useAlerts, useDismissAlert } from "@/components/AlertList";
import { LoadState, PageHeader } from "@/components/Layout";
import { PeriodPicker } from "@/components/PeriodPicker";
import { TransactionList } from "@/components/TransactionList";
import { Empty, Panel, linkCls } from "@/components/overview/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useOverview } from "@/hooks/useAdmin";
import { humanize } from "@/lib/format";
import { DEFAULT_PERIOD, isPeriodKey, periodRange, type PeriodKey } from "@/lib/period";
import type { Account } from "@/lib/types";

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

const CATEGORY_CODE = /^[A-Z_]{1,64}$/;

/** One removable filter from the URL: "Merchant  Trader Joe's  ×". */
function FilterChip({ kind, label, onRemove }: { kind: string; label: string; onRemove: () => void }) {
  return (
    <span className="inline-flex max-w-full min-w-0 items-center gap-1.5 rounded-full border border-hairline-strong bg-wash py-0.5 pr-1 pl-3 text-sm">
      <span className="text-muted-ink">{kind}</span>
      <span className="min-w-0 truncate font-medium">{label}</span>
      <button type="button" onClick={onRemove}
              aria-label={`Remove ${kind.toLowerCase()} filter: ${label}`}
              className="grid size-6 shrink-0 place-items-center rounded-full text-muted-ink outline-none hover:bg-hairline hover:text-ink focus-visible:ring-2 focus-visible:ring-ring">
        <X className="size-3.5" aria-hidden />
      </button>
    </span>
  );
}

/** Every current "Worth a look" alert, shown at the top when the URL has `?alerts=1`. */
function AlertsSection({ hideHref }: { hideHref: string }) {
  const q = useAlerts();
  const dismiss = useDismissAlert();
  const hide = <Link to={hideHref} className={`text-sm ${linkCls}`}>Hide this list</Link>;
  return (
    <div className="mb-12">
      <Panel id="worth-a-look" title="Worth a look" caption={hide}>
        {!q.data ? <LoadState error={q.error} what="unusual activity" />
          : q.data.items.length === 0 ? <Empty>Nothing unusual in the last 30 days.</Empty>
          : <AlertList items={q.data.items} onDismiss={(key) => dismiss.mutate(key)} />}
      </Panel>
    </div>
  );
}

export function TransactionsPage() {
  const [params, setParams] = useSearchParams();
  const accountParam = params.get("account") ?? "";
  const periodParam = params.get("period");
  const period: PeriodKey = isPeriodKey(periodParam) ? periodParam : DEFAULT_PERIOD;
  const q = params.get("q") ?? "";
  // Exact filters from links elsewhere (merchant page, category detail); removable chips.
  const merchant = params.get("merchant") ?? "";
  const txn = params.get("txn") ?? "";
  const categoryParam = params.get("category") ?? "";
  const category = CATEGORY_CODE.test(categoryParam) ? categoryParam : "";
  const { start, end } = periodRange(period); // cheap; recomputed so `end` follows midnight
  const showAlerts = params.get("alerts") === "1";
  const withoutAlerts = new URLSearchParams(params);
  withoutAlerts.delete("alerts");
  const rest = withoutAlerts.toString(); // not .size: Safari before 17 lacks it
  const hideHref = rest ? `/transactions?${rest}` : "/transactions";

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

  if (!overview.data) return <LoadState error={overview.error} what="your transactions" />;
  const accounts = overview.data.accounts.filter((a) => !a.hidden);

  let body;
  if (overview.data.accounts.length === 0) {
    body = (
      <p className="border-t py-6 text-muted-ink">
        No accounts yet. <SettingsLink to="/settings/banks" className="text-treasury underline underline-offset-4">Add a bank</SettingsLink>{" "}
        and its transactions appear here after the first sync.
      </p>
    );
  } else {
    const empty = q ? (
      <div className="border-t py-6">
        <p className="text-muted-ink">Nothing matches “{q}”.</p>
        <Button variant="outline" size="sm" className="mt-3" onClick={() => patch({ q: "" })}>
          Clear search
        </Button>
      </div>
    ) : merchant ? (
      <p className="border-t py-6 text-muted-ink">No transactions from this merchant in this period.</p>
    ) : category ? (
      <p className="border-t py-6 text-muted-ink">
        No {humanize(category).toLowerCase()} transactions in this period.
      </p>
    ) : (
      <p className="border-t py-6 text-muted-ink">No transactions in this period.</p>
    );
    body = (
      <TransactionList filter={{ start, end, account_id: account, q, merchant, category, txn }}
                       showAccount={!account} empty={empty} />
    );
  }

  return (
    <div>
      <PageHeader title="Transactions">
        Money in and out as your bank shows it, newest first. Pending transactions are included.
      </PageHeader>

      {showAlerts && <AlertsSection hideHref={hideHref} />}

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

      {(merchant || category || txn) && (
        <div role="group" aria-label="Filters" className="-mt-2 mb-5 flex flex-wrap gap-2">
          {merchant && <FilterChip kind="Merchant" label={merchant} onRemove={() => patch({ merchant: "" })} />}
          {category && (
            <FilterChip kind="Category" label={humanize(category)} onRemove={() => patch({ category: "" })} />
          )}
          {txn && <FilterChip kind="Transaction" label="One transaction" onRemove={() => patch({ txn: "" })} />}
        </div>
      )}
      {body}
    </div>
  );
}

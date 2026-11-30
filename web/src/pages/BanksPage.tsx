import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { BankCoin, ConnectionCoins } from "@/components/ConnectionCoins";
import { LoadState } from "@/components/Layout";
import { PlaidLinkButton } from "@/components/PlaidLinkButton";
import { RemoveBankDialog } from "@/components/RemoveBankDialog";
import { StatusPill } from "@/components/StatusPill";
import { OVERVIEW_KEY, useAdminAction, useOverview } from "@/hooks/useAdmin";
import { api } from "@/lib/api";
import { plural, relativeTime } from "@/lib/format";
import type { Item } from "@/lib/types";

const PROBLEM_TEXT: Partial<Record<Item["status"], string>> = {
  login_required: "The bank signed Mintage out. Use Fix connection to sign in again; it keeps your history and doesn't spend a new connection.",
  pending_expiration: "Access expires soon. Use Fix connection to renew it before syncing stops.",
  error: "The last sync failed. Try Sync now; if it keeps failing, use Fix connection.",
};

export function BanksPage() {
  const { data, error } = useOverview();
  const qc = useQueryClient();
  const refresh = () => void qc.invalidateQueries({ queryKey: OVERVIEW_KEY });
  const sync = useAdminAction((id: number) => api.syncItem(id), "Sync started");
  const remove = useAdminAction((id: number, name: string) => api.removeItem(id, name), "Bank removed");

  if (!data) return <LoadState error={error} what="your banks" />;
  const atCap = data.slots_used >= data.slots_cap;
  const left = Math.max(0, data.slots_cap - data.slots_used);

  return (
    <div>
      <section aria-labelledby="slots-heading" className="mb-12">
        <h1 id="slots-heading"
            className="figures font-display text-[2.1rem] leading-[1.1] tracking-tight [word-spacing:0.16em] sm:text-[2.6rem]">
          {data.slots_used} of {data.slots_cap} Plaid connections used
        </h1>
        <div className="mt-5">
          <ConnectionCoins cap={data.slots_cap} used={data.slots_used} items={data.items} />
        </div>
        <div className="mt-6 flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <p className="max-w-[60ch] text-muted-ink">
            {atCap
              ? "Connection limit reached. To repair a bank that stopped syncing, use Fix connection on its row."
              : `Each new bank spends one connection for good, even if you remove it later. ${plural(left, "connection")} left in Plaid ${data.plaid_env}.`}
          </p>
          <PlaidLinkButton label="Add bank" request={{ mode: "add" }} disabled={atCap}
            onDone={refresh}
            confirmText={`Linking a new bank spends 1 of your ${data.slots_cap} Plaid connections (${data.slots_used} used so far). If the bank is already listed, use Fix connection instead. Continue?`} />
        </div>
      </section>

      <section aria-labelledby="banks-heading">
        <h2 id="banks-heading" className="mb-1 text-lg font-semibold">Linked banks</h2>
        {data.items.length === 0 ? (
          <p className="border-t py-6 text-muted-ink">
            No banks linked yet. Use Add bank to connect your first one.
          </p>
        ) : (
          <ul className="divide-y border-y">
            {data.items.map((item) => (
              <li key={item.id}
                  className="grid grid-cols-1 gap-x-5 gap-y-3 py-5 lg:grid-cols-[auto_minmax(0,1fr)_auto] lg:items-center">
                <div className="flex items-start gap-4 lg:contents">
                  <BankCoin as="span" decorative item={item} className="coin-sm" />
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span className="text-[1.05rem] font-semibold">{item.institution}</span>
                      <StatusPill status={item.status} errorCode={item.error_code} />
                      {item.investments === "yes" && (
                        <span title="This bank also holds investment accounts"
                              className="inline-flex items-center rounded-full px-2.5 py-0.5 text-sm font-medium text-indigo bg-indigo/10 ring-1 ring-inset ring-indigo/20">
                          Investments
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 text-sm text-muted-ink">
                      <span>{plural(item.account_count, "account")}</span>
                      <span aria-hidden className="mx-2 inline-block h-3 w-px translate-y-0.5 bg-hairline-strong" />
                      <span>
                        {item.last_success_at
                          ? `Synced ${relativeTime(item.last_success_at)}`
                          : "Not synced yet"}
                      </span>
                    </p>
                    {PROBLEM_TEXT[item.status] && (
                      <p className={item.status === "pending_expiration"
                        ? "mt-2 max-w-[62ch] text-sm text-copper"
                        : "mt-2 max-w-[62ch] text-sm text-seal"}>
                        {PROBLEM_TEXT[item.status]}
                      </p>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 max-lg:pl-[3.25rem]">
                  <PlaidLinkButton label="Fix connection"
                    variant={item.status === "ok" ? "outline" : "default"}
                    request={{ mode: "update", item_id: item.id }} onDone={refresh} />
                  <Button size="sm" variant="outline" disabled={sync.isPending}
                          onClick={() => sync.mutate([item.id])}>
                    Sync now
                  </Button>
                  <RemoveBankDialog institution={item.institution}
                    onConfirm={(name) => remove.mutateAsync([item.id, name]).then(() => undefined)} />
                </div>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-4 max-w-[62ch] text-sm text-muted-ink">
          Removing a bank does not free a Plaid connection. When a bank stops syncing, use Fix
          connection rather than removing and re-adding it.
        </p>
      </section>
    </div>
  );
}

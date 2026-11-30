import { LoadState, PageHeader } from "@/components/Layout";
import { Switch } from "@/components/ui/switch";
import { useAdminAction, useOverview } from "@/hooks/useAdmin";
import { api } from "@/lib/api";
import { humanize, plural } from "@/lib/format";
import type { Account } from "@/lib/types";
import { cn } from "@/lib/utils";

export function AccountsPage() {
  const { data, error } = useOverview();
  const toggle = useAdminAction((id: string, hidden: boolean) => api.setHidden(id, hidden));
  if (!data) return <LoadState error={error} what="your accounts" />;

  const byBank = new Map<string, Account[]>();
  for (const a of data.accounts) byBank.set(a.institution, [...(byBank.get(a.institution) ?? []), a]);
  const visible = data.accounts.filter((a) => !a.hidden).length;

  return (
    <div>
      <PageHeader title="Accounts">
        Claude can see {plural(visible, "account")} of {data.accounts.length}. Hiding an account
        removes its balances and transactions from every answer; nothing is deleted.
      </PageHeader>

      {data.accounts.length === 0 && (
        <p className="border-t py-6 text-muted-ink">
          No accounts yet. They appear here after a bank finishes its first sync.
        </p>
      )}

      <div className="space-y-10">
        {[...byBank.entries()].map(([bank, accounts]) => (
          <section key={bank} aria-label={bank}>
            <h2 className="mb-1 font-semibold">{bank}</h2>
            <ul className="divide-y border-y">
              {accounts.map((a) => {
                const kind = a.subtype ?? a.type;
                return (
                  <li key={a.id} className="flex items-center justify-between gap-4 py-3.5">
                    <div className={cn("min-w-0", a.hidden && "text-muted-ink")}>
                      <div className="font-medium">
                        {a.name}
                        {a.mask && <span className="figures ml-2 text-muted-ink">ending {a.mask}</span>}
                      </div>
                      <div className="text-sm text-muted-ink">
                        {kind ? humanize(kind) : "Account"}
                        {a.hidden && <span className="ml-2">Hidden from Claude</span>}
                      </div>
                    </div>
                    <Switch checked={!a.hidden} aria-label={`${a.name} visible to Claude`}
                            disabled={toggle.isPending}
                            onCheckedChange={(on) => toggle.mutate([a.id, !on])} />
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

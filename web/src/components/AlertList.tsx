import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { MerchantLink } from "@/components/MerchantLink";
import { Button } from "@/components/ui/button";
import { useIsOwner } from "@/hooks/useAdmin";
import { api, errorText } from "@/lib/api";
import { money, shortDate } from "@/lib/format";
import type { Alert, Alerts } from "@/lib/types";

export const ALERTS_KEY = ["alerts"];

/** Current "Worth a look" alerts; shared by the Overview panel and the Transactions page. */
export function useAlerts(enabled = true) {
  return useQuery({ queryKey: ALERTS_KEY, queryFn: () => api.alerts(), enabled });
}

/** "Looks fine": takes the row away at once and puts it back if the server says no. */
export function useDismissAlert() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => api.dismissAlert(key),
    onMutate: async (key) => {
      await qc.cancelQueries({ queryKey: ALERTS_KEY });
      const before = qc.getQueryData<Alerts>(ALERTS_KEY);
      if (before) {
        qc.setQueryData<Alerts>(ALERTS_KEY, {
          ...before, items: before.items.filter((a) => a.key !== key),
        });
      }
      return { before };
    },
    onError: (err, _key, ctx) => {
      if (ctx?.before) qc.setQueryData(ALERTS_KEY, ctx.before);
      toast.error(errorText(err));
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ALERTS_KEY }),
  });
}

/** Alert rows: date, merchant, reason, account, amount and, for the owner, a "Looks fine" button. */
export function AlertList({ items, onDismiss }: { items: Alert[]; onDismiss: (key: string) => void }) {
  const owner = useIsOwner();
  return (
    <ul className="divide-y border-y">
      {items.map((a) => (
        <li key={a.key}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-2 py-3 sm:grid-cols-[4.5rem_minmax(0,1fr)_auto_auto] sm:items-baseline">
          <span className="figures text-sm text-muted-ink max-sm:col-span-2">{shortDate(a.date)}</span>
          <div className="min-w-0">
            <MerchantLink name={a.merchant} className="font-medium [overflow-wrap:anywhere]" />
            <div className="text-sm text-muted-ink [overflow-wrap:anywhere]">{a.reason}</div>
            <div className="truncate text-sm text-muted-ink">
              {a.account_name}{a.account_mask ? ` ••${a.account_mask}` : ""}
            </div>
          </div>
          <span className="figures text-right whitespace-nowrap">{money(a.amount_cents, a.currency)}</span>
          {owner && <Button variant="outline" size="sm" className="max-sm:col-span-2 max-sm:justify-self-start"
                  onClick={() => onDismiss(a.key)}>
            Looks fine<span className="sr-only">, {a.merchant} on {shortDate(a.date)}</span>
          </Button>}
        </li>
      ))}
    </ul>
  );
}

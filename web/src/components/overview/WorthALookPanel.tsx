import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { toast } from "sonner";
import { LoadState } from "@/components/Layout";
import { MerchantLink } from "@/components/MerchantLink";
import { Button } from "@/components/ui/button";
import { api, errorText } from "@/lib/api";
import { money, shortDate } from "@/lib/format";
import type { Alerts } from "@/lib/types";
import { Empty, Panel, linkCls } from "./shared";

export const ALERTS_KEY = ["alerts"];
const SHOWN = 5;

export function WorthALookPanel() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ALERTS_KEY, queryFn: () => api.alerts() });
  const dismiss = useMutation({
    mutationFn: (key: string) => api.dismissAlert(key),
    // Take the row away at once; put it back if the server says no.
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

  const title = "Worth a look";
  if (!q.data) {
    return (
      <Panel id="worth-a-look" title={title}>
        <LoadState error={q.error} what="unusual activity" />
      </Panel>
    );
  }
  const items = q.data.items;
  if (items.length === 0) {
    return (
      <Panel id="worth-a-look" title={title}>
        <Empty>Nothing unusual in the last 30 days.</Empty>
      </Panel>
    );
  }
  const seeAll = <Link to="/transactions?alerts=1" className={`text-sm ${linkCls}`}>See all</Link>;
  return (
    <Panel id="worth-a-look" title={title} caption={seeAll}>
      <ul className="divide-y border-y">
        {items.slice(0, SHOWN).map((a) => (
          <li key={a.key}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-2 py-3 sm:grid-cols-[4.5rem_minmax(0,1fr)_auto_auto] sm:items-baseline">
            <span className="figures text-sm text-muted-ink max-sm:col-span-2">{shortDate(a.date)}</span>
            <div className="min-w-0">
              <MerchantLink name={a.merchant} className="font-medium" />
              <div className="text-sm text-muted-ink">{a.reason}</div>
              <div className="truncate text-sm text-muted-ink">
                {a.account_name}{a.account_mask ? ` ••${a.account_mask}` : ""}
              </div>
            </div>
            <span className="figures text-right whitespace-nowrap">{money(a.amount_cents, a.currency)}</span>
            <Button variant="outline" size="sm" className="max-sm:col-span-2 max-sm:justify-self-start"
                    onClick={() => dismiss.mutate(a.key)}>
              Looks fine<span className="sr-only">, {a.merchant} on {shortDate(a.date)}</span>
            </Button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

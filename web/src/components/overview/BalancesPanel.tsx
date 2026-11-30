import { Link } from "react-router";
import { money, relativeTime } from "@/lib/format";
import type { Balances } from "@/lib/types";
import { CurrencyNote, Empty, Figure, Panel, linkCls } from "./shared";
import { txnHref } from "./AccountsPanel";

const GROUP_LABEL: Record<string, string> = {
  depository: "Cash",
  investment: "Investments",
  credit: "Credit cards",
  loan: "Loans",
  other: "Other",
};

/** "As of 2 hours ago", or "Oldest update 9 days ago" when banks last reported at different times. */
function asOfCaption(b: Balances): string | undefined {
  const times = b.groups.flatMap((g) => g.accounts.map((a) => a.as_of)).filter((t): t is string => !!t);
  if (times.length === 0) return b.as_of ? `As of ${relativeTime(b.as_of)}` : undefined;
  const ms = times.map((t) => new Date(t).getTime()).filter((n) => !Number.isNaN(n));
  if (ms.length === 0) return undefined;
  const oldest = new Date(Math.min(...ms)).toISOString();
  const newest = new Date(Math.max(...ms)).toISOString();
  return relativeTime(oldest) === relativeTime(newest)
    ? `As of ${relativeTime(newest)}`
    : `Oldest update ${relativeTime(oldest)}`;
}

export function BalancesPanel({ balances }: { balances: Balances }) {
  const b = balances;
  const caption = asOfCaption(b);
  if (b.groups.length === 0) {
    return (
      <Panel id="balances" title="Balances now" caption={caption}>
        <Empty>No balances yet. They appear after a bank finishes its first sync.</Empty>
        <CurrencyNote others={b.other_currencies} className="mt-2" />
      </Panel>
    );
  }
  const figures = [
    { key: "have", label: "What you have", text: money(b.assets_cents, b.currency) },
    { key: "owe", label: "What you owe", text: money(b.liabilities_cents, b.currency) },
    { key: "net", label: "Net worth", text: money(b.net_worth_cents, b.currency) },
  ];
  return (
    <Panel id="balances" title="Balances now" caption={caption}>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-5 border-t pt-5 sm:grid-cols-3">
        {figures.map((f) => (
          <div key={f.key} className={f.key === "net" ? "max-sm:col-span-2" : undefined}>
            <dt className="text-sm text-muted-ink">{f.label}</dt>
            <dd className="mt-1.5"><Figure text={f.text} className="text-[1.6rem] sm:text-[1.85rem]" /></dd>
          </div>
        ))}
      </dl>
      <CurrencyNote others={b.other_currencies} className="mt-3" />

      <div className="mt-7 grid grid-cols-1 gap-x-10 gap-y-7 lg:grid-cols-2">
        {b.groups.map((g) => (
          <section key={g.type} aria-label={GROUP_LABEL[g.type] ?? g.type}>
            <div className="mb-1 flex items-baseline justify-between gap-4">
              <h3 className="font-semibold">{GROUP_LABEL[g.type] ?? g.type}</h3>
              <span className="figures text-sm text-muted-ink">{money(g.total_cents, b.currency)}</span>
            </div>
            <ul className="divide-y border-y">
              {g.accounts.map((a) => (
                <li key={a.account_id} className="flex items-baseline justify-between gap-4 py-2.5">
                  <div className="min-w-0">
                    <Link to={txnHref(a.account_id)} className={linkCls}>
                      {a.name}{a.mask ? ` ••${a.mask}` : ""}
                    </Link>
                    <div className="truncate text-sm text-muted-ink">
                      {a.institution}
                      {a.as_of && <> · updated {relativeTime(a.as_of)}</>}
                    </div>
                  </div>
                  <span className="figures shrink-0 whitespace-nowrap">{money(a.balance_cents, b.currency)}</span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </Panel>
  );
}

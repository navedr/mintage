import { humanize, money, shortDate } from "@/lib/format";
import type { Portfolio } from "@/lib/types";
import { CurrencyNote, Empty, Figure, Panel, RankedBars, type BarItem } from "./shared";

const TYPE_COLORS = ["var(--chart-2)", "var(--chart-1)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];

/** Plaid security types in plain words; "etf" is an acronym, the rest humanize cleanly. */
function typeLabel(t: string): string {
  return t.toLowerCase() === "etf" ? "ETF" : humanize(t);
}

function pct(part: number, whole: number): string {
  if (whole <= 0) return "0%";
  const p = (part / whole) * 100;
  return p > 0 && p < 1 ? "<1%" : `${Math.round(p)}%`;
}

export function PortfolioPanel({ portfolio }: { portfolio: Portfolio }) {
  const p = portfolio;
  const caption = p.as_of ? `Prices as of ${shortDate(p.as_of)}` : undefined;
  if (p.holdings.length === 0 && p.value_cents === 0) {
    return (
      <Panel id="portfolio" title="Portfolio">
        <Empty>No investment accounts linked.</Empty>
        <CurrencyNote others={p.other_currencies} className="mt-2" />
      </Panel>
    );
  }
  const items: BarItem[] = p.holdings.map((h) => ({
    key: h.security_id,
    label: h.ticker ?? h.name,
    detail: h.ticker && h.name !== h.ticker ? h.name : undefined,
    cents: h.value_cents,
  }));
  if (p.other_cents > 0) items.push({ key: "__rest", label: "Everything else", cents: p.other_cents, rest: true });
  const types = p.by_type.filter((t) => t.value_cents > 0);
  const summary = types.map((t) => `${typeLabel(t.type)} ${pct(t.value_cents, p.value_cents)}`).join(", ");

  return (
    <Panel id="portfolio" title="Portfolio" caption={caption}>
      <dl className="border-t pt-5">
        <dt className="text-sm text-muted-ink">Total value</dt>
        <dd className="mt-1.5"><Figure text={money(p.value_cents, p.currency)} className="text-[1.6rem] sm:text-[1.85rem]" /></dd>
      </dl>
      <CurrencyNote others={p.other_currencies} className="mt-3" />

      <div className="mt-7 grid grid-cols-1 gap-x-10 gap-y-8 lg:grid-cols-2">
        <div>
          <h3 className="mb-2 text-sm text-muted-ink">Top holdings</h3>
          <RankedBars items={items} currency={p.currency} color="var(--chart-2)" label="Top holdings" />
        </div>
        {types.length > 0 && (
          <div>
            <h3 className="mb-2 text-sm text-muted-ink">By type</h3>
            <div role="img" aria-label={`Portfolio by type: ${summary}`}
                 className="flex h-3 gap-px overflow-hidden rounded-full bg-wash">
              {types.map((t, i) => (
                <div key={t.type} style={{
                  width: `${(t.value_cents / p.value_cents) * 100}%`,
                  background: TYPE_COLORS[i % TYPE_COLORS.length],
                }} />
              ))}
            </div>
            <ul className="mt-3 divide-y border-y">
              {types.map((t, i) => (
                <li key={t.type} className="flex items-baseline justify-between gap-4 py-2.5">
                  <span className="flex min-w-0 items-center gap-2">
                    <span aria-hidden className="inline-block size-2.5 shrink-0 rounded-[2px]"
                          style={{ background: TYPE_COLORS[i % TYPE_COLORS.length] }} />
                    <span className="truncate">{typeLabel(t.type)}</span>
                  </span>
                  <span className="flex shrink-0 gap-4 whitespace-nowrap">
                    <span className="figures text-muted-ink">{pct(t.value_cents, p.value_cents)}</span>
                    <span className="figures">{money(t.value_cents, p.currency)}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Panel>
  );
}

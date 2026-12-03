import { useMemo, type ReactNode } from "react";
import { Link } from "react-router";
import { money } from "@/lib/format";
import { cn } from "@/lib/utils";

/** One dashboard panel: a quiet heading, an optional caption, then the content. */
export function Panel({ id, title, caption, aside, children }: {
  id: string; title: string; caption?: ReactNode; aside?: ReactNode; children: ReactNode;
}) {
  return (
    <section aria-labelledby={id}>
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id={id} className="text-lg font-semibold">{title}</h2>
        {caption && <p className="text-sm text-muted-ink">{caption}</p>}
      </div>
      {aside}
      {children}
    </section>
  );
}

/** A chart's data table for screen readers. The wrapper is what hides it: `sr-only` on a
 *  <table> itself doesn't shrink it, so a wide table would widen the page on phones. */
export function SrTable({ children }: { children: ReactNode }) {
  return <div className="sr-only"><table>{children}</table></div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="border-t py-6 text-muted-ink">{children}</p>;
}

/** "Amounts in EUR, GBP aren't included." — one muted line, or nothing. */
export function CurrencyNote({ others, className }: { others: string[]; className?: string }) {
  if (others.length === 0) return null;
  return (
    <p className={cn("text-sm text-muted-ink", className)}>
      Amounts in {others.join(", ")} aren&apos;t included.
    </p>
  );
}

/** A money figure with the cents set smaller, so the dollars carry the weight. */
export function Figure({ text, className }: { text: string; className?: string }) {
  const dot = text.lastIndexOf(".");
  const whole = dot > 0 ? text.slice(0, dot) : text;
  const cents = dot > 0 ? text.slice(dot + 1) : "";
  // The body sans in semibold with proportional figures (the display serif crowded long amounts,
  // and the tabular set widens commas; a headline figure needs no column alignment);
  // cents small and raised like a printed price, with the point kept for screen readers.
  return (
    <span className={cn("font-sans font-semibold leading-none tracking-[-0.015em] [font-variant-numeric:lining-nums_proportional-nums]", className)}>
      {whole}
      {cents && (
        <>
          <span className="sr-only">.</span>
          <span className="ml-[0.06em] align-[0.55em] text-[0.5em] font-medium tracking-normal opacity-70">
            {cents}
          </span>
        </>
      )}
    </span>
  );
}

/** `href` makes the whole row (label, amount and bar) one link. */
export type BarItem = {
  key: string; label: ReactNode; cents: number; detail?: ReactNode; rest?: boolean; href?: string;
};

/** Ranked horizontal bars drawn with plain boxes: label and amount on one line, bar beneath. */
export function RankedBars({ items, currency, color, label }: {
  items: BarItem[]; currency: string; color: string; label: string;
}) {
  const max = Math.max(1, ...items.map((i) => i.cents));
  return (
    <ul aria-label={label} className="divide-y border-y">
      {items.map((i) => {
        const row = (
          <>
            <div className="flex items-baseline justify-between gap-4">
              <span className={cn("min-w-0 truncate", i.rest && "text-muted-ink",
                                  i.href && "underline-offset-[3px] group-hover:underline")}>
                {i.label}
              </span>
              <span className="figures shrink-0 whitespace-nowrap">{money(i.cents, currency)}</span>
            </div>
            {i.detail && <div className="text-sm text-muted-ink">{i.detail}</div>}
            <div aria-hidden className="mt-1.5 h-1.5 rounded-full bg-wash">
              <div className="h-full rounded-full"
                   style={{
                     width: `${Math.max(0.5, (i.cents / max) * 100)}%`,
                     background: i.rest ? "var(--hairline-strong)" : color,
                   }} />
            </div>
          </>
        );
        return (
          <li key={i.key}>
            {i.href ? (
              <Link to={i.href}
                    className="group block py-2.5 outline-offset-2 hover:bg-wash/60 focus-visible:outline-2">
                {row}
              </Link>
            ) : (
              <div className="py-2.5">{row}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function useReducedMotion(): boolean {
  return useMemo(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }, []);
}

export const linkCls = "font-medium underline-offset-4 hover:text-treasury hover:underline";

/** "$12.3K": short axis labels. */
export function compactMoney(cents: number, currency: string): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency, notation: "compact", maximumFractionDigits: 1,
    }).format(cents / 100);
  } catch {
    return String(Math.round(cents / 100));
  }
}

/** A small colour key for a chart series. */
export function Swatch({ color }: { color: string }) {
  return <span aria-hidden className="inline-block size-2.5 rounded-[2px]" style={{ background: color }} />;
}

const monthShortFmt = new Intl.DateTimeFormat("en", { month: "short" });
const monthLongFmt = new Intl.DateTimeFormat("en", { month: "long", year: "numeric" });

function monthDate(ym: string): Date {
  const [y, m] = ym.split("-").map(Number);
  return new Date(y, (m || 1) - 1, 1);
}

/** "2026-01" -> "Jan" (axis ticks). */
export const monthTick = (ym: string) => monthShortFmt.format(monthDate(ym));
/** "2026-01" -> "January 2026" (tooltips and tables). */
export const monthFull = (ym: string) => monthLongFmt.format(monthDate(ym));

import { useMemo, type ReactNode } from "react";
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
  const cents = dot > 0 ? text.slice(dot) : "";
  return (
    <span className={cn("figures font-display leading-none tracking-tight", className)}>
      {whole}
      {cents && <span className="text-[0.55em] align-[0.62em] opacity-70">{cents}</span>}
    </span>
  );
}

export type BarItem = { key: string; label: ReactNode; cents: number; detail?: ReactNode; rest?: boolean };

/** Ranked horizontal bars drawn with plain boxes: label and amount on one line, bar beneath. */
export function RankedBars({ items, currency, color, label }: {
  items: BarItem[]; currency: string; color: string; label: string;
}) {
  const max = Math.max(1, ...items.map((i) => i.cents));
  return (
    <ul aria-label={label} className="divide-y border-y">
      {items.map((i) => (
        <li key={i.key} className="py-2.5">
          <div className="flex items-baseline justify-between gap-4">
            <span className={cn("min-w-0 truncate", i.rest && "text-muted-ink")}>{i.label}</span>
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
        </li>
      ))}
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

import type { CSSProperties } from "react";
import { initials, initialsColor } from "@/lib/format";
import type { Item } from "@/lib/types";
import { cn } from "@/lib/utils";

type CoinStyle = CSSProperties & { "--i"?: number };

/** One bank as a struck coin: its logo, or its initials on the brand colour. */
export function BankCoin({ item, className, index, as: Tag = "li", decorative = false }: {
  item: Item; className?: string; index?: number; as?: "li" | "span";
  /** Hide from assistive tech when the bank name is already printed beside the coin. */
  decorative?: boolean;
}) {
  const style: CoinStyle = { "--i": index };
  if (!item.logo && item.brand_color) {
    // A brand colour is the same in both themes; without one the CSS uses the theme's treasury.
    style.backgroundColor = item.brand_color;
    style.color = initialsColor(item.brand_color);
  }
  return (
    <Tag className={cn("coin coin-used", className)} style={style}
         aria-hidden={decorative || undefined}
         aria-label={item.logo || decorative ? undefined : item.institution}>
      {item.logo ? <img src={item.logo} alt={decorative ? "" : item.institution} /> : initials(item.institution)}
    </Tag>
  );
}

/**
 * The Plaid Trial budget as a row of coins: one struck coin per linked bank, plain spent coins
 * for connections used by banks that were later removed, and dashed outlines for the rest.
 */
export function ConnectionCoins({ cap, used, items }: { cap: number; used: number; items: Item[] }) {
  const spent = Math.max(0, used - items.length);
  const blank = Math.max(0, cap - Math.max(used, items.length));
  let i = 0;
  return (
    <ul className="coin-row flex flex-wrap gap-3 p-1" aria-label={`${used} of ${cap} Plaid connections used`}>
      {items.map((it) => <BankCoin key={it.id} item={it} index={i++} />)}
      {Array.from({ length: spent }, (_, n) => (
        <li key={`spent-${n}`} className="coin coin-spent" style={{ "--i": i++ } as CoinStyle}
            aria-label="Connection used by a removed bank" title="Used by a removed bank" />
      ))}
      {Array.from({ length: blank }, (_, n) => (
        <li key={`blank-${n}`} className="coin coin-blank" style={{ "--i": i++ } as CoinStyle}
            aria-label="Unused connection" />
      ))}
    </ul>
  );
}

import { Link } from "react-router";
import { cn } from "@/lib/utils";

/** The backend's stand-in key for a transaction with no merchant name or description. */
export const UNKNOWN_MERCHANT = "UNKNOWN";

/** The merchant page for a merchant key, or null for the placeholder, which has none. */
export function merchantHref(name: string): string | null {
  return name === UNKNOWN_MERCHANT ? null : `/merchants/${encodeURIComponent(name)}`;
}

/** A merchant name that opens its merchant page. `name` is the exact merchant key. */
export function MerchantLink({ name, className }: { name: string; className?: string }) {
  // The placeholder has no merchant page (the endpoint would answer 404), so it stays plain text.
  const href = merchantHref(name);
  if (href === null) {
    return <span className={cn("text-muted-ink", className)}>Unknown merchant</span>;
  }
  return (
    <Link to={href}
          className={cn("underline-offset-[3px] decoration-muted-ink hover:underline", className)}>
      {name}
    </Link>
  );
}

import { Link } from "react-router";
import { cn } from "@/lib/utils";

/** A merchant name that opens its merchant page. `name` is the exact merchant key. */
export function MerchantLink({ name, className }: { name: string; className?: string }) {
  return (
    <Link to={`/merchants/${encodeURIComponent(name)}`}
          className={cn("underline-offset-[3px] decoration-muted-ink hover:underline", className)}>
      {name}
    </Link>
  );
}

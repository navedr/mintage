import type { ItemStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

export const STATUS_TEXT: Record<ItemStatus, string> = {
  ok: "Healthy",
  login_required: "Login required",
  pending_expiration: "Expiring soon",
  error: "Sync error",
};

const TONE: Record<ItemStatus, string> = {
  ok: "text-treasury bg-treasury/10",
  pending_expiration: "text-copper bg-copper/12",
  login_required: "text-seal bg-seal/10",
  error: "text-seal bg-seal/10",
};

export function StatusPill({ status, errorCode }: { status: ItemStatus; errorCode: string | null }) {
  return (
    <span title={errorCode ?? undefined}
          className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-sm font-medium",
                        TONE[status])}>
      <span aria-hidden className="size-1.5 rounded-full bg-current" />
      {STATUS_TEXT[status]}
    </span>
  );
}

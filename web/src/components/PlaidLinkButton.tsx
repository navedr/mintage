import { useCallback, useEffect, useState } from "react";
import { usePlaidLink } from "react-plaid-link";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { api, errorText, plaidExitText } from "@/lib/api";
import type { LinkTokenRequest } from "@/lib/types";

interface Props {
  label: string;
  request: LinkTokenRequest;
  confirmText?: string;
  disabled?: boolean;
  variant?: "default" | "outline";
  onDone: () => void;
}

/** Fetches a link token on click, then opens Plaid Link (add or update mode). */
export function PlaidLinkButton({ label, request, confirmText, disabled, variant, onDone }: Props) {
  const [token, setToken] = useState<string | null>(null);
  const [fetching, setFetching] = useState(false);

  const onSuccess = useCallback(
    async (publicToken: string, metadata: { institution: { institution_id: string; name: string } | null }) => {
      try {
        if (request.mode === "add") {
          await api.exchange(publicToken, metadata.institution?.institution_id ?? null,
                             metadata.institution?.name ?? "Unknown institution");
          toast.success("Bank linked. First sync is running.");
        } else {
          await api.repaired(request.item_id);
          toast.success("Connection fixed. Syncing now.");
        }
        onDone();
      } catch (err) {
        toast.error(errorText(err));
      } finally {
        setToken(null);
      }
    },
    [request, onDone],
  );

  const { open, ready } = usePlaidLink({
    token,
    onSuccess,
    onExit: (err) => {
      if (err) toast.error(plaidExitText(err));
      setToken(null);
    },
  });

  useEffect(() => {
    if (token && ready) open();
  }, [token, ready, open]);

  async function start() {
    if (fetching || token) return; // a link token is already on its way or Link is open
    if (confirmText && !window.confirm(confirmText)) return;
    setFetching(true);
    try {
      setToken((await api.linkToken(request)).link_token);
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setFetching(false);
    }
  }

  return (
    <Button variant={variant} size="sm" disabled={disabled || fetching || token !== null}
            aria-busy={fetching || undefined} onClick={start}>
      {label}
    </Button>
  );
}

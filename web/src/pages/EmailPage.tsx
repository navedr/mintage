import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useSearchParams } from "react-router";
import { toast } from "sonner";
import { LoadState, PageHeader } from "@/components/Layout";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { api, errorText } from "@/lib/api";
import { goTo } from "@/lib/navigate";
import { cn } from "@/lib/utils";

const EMAIL_KEY = ["email"];
const CONNECT_TOAST = "gmail-connect-result";
const RESULT_TEXT: Record<string, string> = {
  cancelled: "Gmail wasn't connected: the Google sign-in was cancelled.",
  scope: "Gmail wasn't connected: Mintage needs read-only Gmail access and nothing more. Tick only the read-only box.",
  failed: "Gmail wasn't connected. Try again.",
};

export function EmailPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const { data, error } = useQuery({ queryKey: EMAIL_KEY, queryFn: api.emailAccounts });

  useEffect(() => {
    const err = params.get("error");
    // A fixed id makes the toast idempotent: StrictMode runs effects twice in development.
    if (params.get("connected")) toast.success("Gmail connected.", { id: CONNECT_TOAST });
    else if (err) toast.error(RESULT_TEXT[err] ?? RESULT_TEXT.failed, { id: CONNECT_TOAST });
    if (params.has("connected") || params.has("error")) setParams({}, { replace: true });
  }, [params, setParams]);

  const refresh = () => qc.invalidateQueries({ queryKey: EMAIL_KEY });
  const connect = useMutation({
    mutationFn: api.connectEmail,
    onSuccess: ({ url }) => goTo(url),
    onError: (e) => toast.error(errorText(e)),
  });
  const hide = useMutation({
    mutationFn: ([id, hidden]: [number, boolean]) => api.setEmailHidden(id, hidden),
    onSuccess: refresh,
    onError: (e) => toast.error(errorText(e)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.removeEmail(id),
    onSuccess: () => { toast.success("Gmail account removed."); void refresh(); },
    onError: (e) => toast.error(errorText(e)),
  });

  if (!data) return <LoadState error={error} what="your Gmail accounts" />;

  if (!data.enabled) {
    return (
      <div>
        <PageHeader title="Email">Email access is off.</PageHeader>
        <p className="max-w-prose text-muted-ink">
          To let Claude search and read Gmail, create a Google OAuth client (see the README's
          Gmail section), set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in Mintage's .env and
          restart it.
        </p>
      </div>
    );
  }

  return (
    <div>
      <PageHeader title="Email">
        Claude can search and read these Gmail accounts, read-only. Mintage stores only an
        encrypted sign-in token, never your mail.
      </PageHeader>

      <Button onClick={() => connect.mutate()} disabled={connect.isPending}>Connect Gmail</Button>

      {data.accounts.length === 0 ? (
        <p className="mt-6 border-t py-6 text-muted-ink">No Gmail accounts connected yet.</p>
      ) : (
        <ul className="mt-6 divide-y border-y">
          {data.accounts.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center justify-between gap-4 py-3.5">
              <div className={cn("min-w-0", a.hidden && "text-muted-ink")}>
                <div className="font-medium">{a.address}</div>
                <div className="text-sm text-muted-ink">
                  {a.status === "ok" ? "Connected" : "Needs reconnecting"}
                  {a.hidden && <span className="ml-2">Hidden from Claude</span>}
                </div>
              </div>
              <div className="flex items-center gap-3">
                {a.status !== "ok" && (
                  <Button variant="outline" size="sm" disabled={connect.isPending}
                          aria-label={`Reconnect ${a.address}`}
                          onClick={() => connect.mutate()}>Reconnect</Button>
                )}
                <Button variant="ghost" size="sm" disabled={remove.isPending}
                        aria-label={`Remove ${a.address}`}
                        onClick={() => {
                          if (window.confirm(`Remove ${a.address}? Claude loses access to it and Mintage revokes its Google token.`)) {
                            remove.mutate(a.id);
                          }
                        }}>Remove</Button>
                <Switch checked={!a.hidden} aria-label={`${a.address} visible to Claude`}
                        disabled={hide.isPending}
                        onCheckedChange={(on) => hide.mutate([a.id, !on])} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

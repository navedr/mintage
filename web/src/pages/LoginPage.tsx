import { useEffect, useId, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { isStandalone } from "@/lib/pwa";

/** Where the GitHub sign-in starts (server route; it sets the PKCE/state cookie and redirects). */
export const GITHUB_START = "/admin/login/github";

type Note = { text: string; tone: "info" | "error" };

/** One plain sentence for whatever brought the owner here; nothing on a first visit. */
export function loginNote(params: URLSearchParams): Note | null {
  switch (params.get("error")) {
    case "not_allowed":
      return { tone: "error", text: "That GitHub account can't use this Mintage. Sign in with the owner's account." };
    case "cancelled":
      return { tone: "info", text: "Sign-in was cancelled. Nothing changed." };
    case "failed":
      return { tone: "error", text: "Sign-in didn't finish. Try again." };
  }
  if (params.get("expired")) return { tone: "info", text: "Your session timed out. Sign in again to continue." };
  if (params.get("signed_out")) return { tone: "info", text: "You're signed out." };
  return null;
}

function GitHubMark() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden className="size-[1.1rem] fill-current">
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38
        0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52
        -.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2
        -3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18
        1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82
        1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15
        .46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

/** Where the checkbox choice is kept, so the installed app knows it once sign-in is done. */
export const REMEMBER_KEY = "mintage.remember";

function storeRemember(on: boolean) {
  try {
    localStorage.setItem(REMEMBER_KEY, on ? "1" : "0");
  } catch {
    // storage unavailable: the app then keeps its default
  }
}

export function LoginPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const note = loginNote(params);
  const [standalone] = useState(isStandalone);
  const [remember, setRemember] = useState(true);
  const rememberId = useId();
  const href = standalone && remember ? `${GITHUB_START}?remember=1` : GITHUB_START;

  // Set at first render and on every change, so the choice is there whichever way sign-in goes.
  useEffect(() => { if (standalone) storeRemember(remember); }, [standalone, remember]);

  // Already signed in (e.g. an old bookmark): go straight to the Overview. Plain fetch, not the
  // api client, whose 401 handling would send us back here.
  useEffect(() => {
    let live = true;
    fetch("/admin/api/session", { credentials: "same-origin" })
      .then((r) => { if (live && r.ok) navigate("/dashboard", { replace: true }); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [navigate]);

  return (
    <main className="grid min-h-dvh place-items-center px-4 py-12">
      <div className="w-full max-w-[24rem]">
        <span aria-hidden className="coin coin-used mb-7 font-display text-[1.15rem]">M</span>
        <h1 className="font-display text-[3rem] leading-none tracking-tight">Mintage</h1>
        <p className="mt-3 text-muted-ink">
          Your bank, card and investment data, for you and Claude.
        </p>

        {note && (
          <p role={note.tone === "error" ? "alert" : "status"}
             className={note.tone === "error"
               ? "mt-7 border-l-2 border-seal pl-3 text-seal"
               : "mt-7 border-l-2 border-hairline-strong pl-3"}>
            {note.text}
          </p>
        )}

        {standalone && (
          <div className="mt-7">
            <div className="flex items-center gap-2.5">
              <Checkbox id={rememberId} checked={remember}
                        onCheckedChange={(v) => setRemember(v === true)} />
              <label htmlFor={rememberId} className="text-[0.95rem]">Remember this device</label>
            </div>
            <p className="mt-1.5 pl-7 text-sm text-muted-ink">
              Stay signed in on this phone for 30 days after you last use Mintage. You&apos;ll
              sign in with GitHub again at least every 90 days.
            </p>
          </div>
        )}

        <Button asChild size="lg" className="mt-8 w-full gap-2.5 text-[0.95rem]">
          <a href={href}>
            <GitHubMark />
            Sign in with GitHub
          </a>
        </Button>
        <p className="mt-4 text-sm text-muted-ink">
          Only the owner&apos;s GitHub account can sign in.
        </p>
      </div>
    </main>
  );
}

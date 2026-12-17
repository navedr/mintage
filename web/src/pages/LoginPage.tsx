import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { Button } from "@/components/ui/button";

/** Where the GitHub sign-in starts (server route; it sets the PKCE/state cookie and redirects). */
export const GITHUB_START = "/admin/login/github";

/** Where Google sign-in starts: viewers, and the owner once the server is set up for it. */
export const GOOGLE_START = "/admin/login/google";

type Note = { text: string; tone: "info" | "error" };

/** One plain sentence for whatever brought the owner here; nothing on a first visit. */
export function loginNote(params: URLSearchParams): Note | null {
  switch (params.get("error")) {
    case "not_allowed":
      return { tone: "error", text: "That account can't use this Mintage. Ask the owner for access." };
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

function GoogleMark() {
  return (
    <svg viewBox="0 0 18 18" aria-hidden className="size-[1.1rem]">
      <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z" />
      <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.33-1.58-5.04-3.71H.96v2.33A9 9 0 0 0 9 18z" />
      <path fill="#FBBC05" d="M3.96 10.71a5.41 5.41 0 0 1 0-3.42V4.96H.96a9 9 0 0 0 0 8.08l3-2.33z" />
      <path fill="#EA4335" d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58A9 9 0 0 0 .96 4.96l3 2.33C4.67 5.16 6.66 3.58 9 3.58z" />
    </svg>
  );
}

function whoCanSignIn({ github, google }: { github: boolean; google: boolean }): string {
  if (github && google) return "GitHub is for the owner. Google is for people the owner has given view-only access.";
  return google ? "Only Google accounts the owner has allowed can sign in." : "Only the owner's GitHub account can sign in.";
}

export function LoginPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const note = loginNote(params);
  const [ways, setWays] = useState<{ github: boolean; google: boolean } | null>(null);

  // Already signed in (e.g. an old bookmark): go straight to the Overview. Plain fetch, not the
  // api client, whose 401 handling would send us back here.
  useEffect(() => {
    let live = true;
    fetch("/admin/api/session", { credentials: "same-origin" })
      .then((r) => { if (live && r.ok) navigate("/dashboard", { replace: true }); })
      .catch(() => undefined);
    fetch("/admin/api/sign-in", { credentials: "same-origin" })
      .then((r) => r.json())
      .then((b) => { if (live) setWays({ github: b.github !== false, google: b.google === true }); })
      .catch(() => { if (live) setWays({ github: true, google: false }); });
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

        {/* Empty until the server says which buttons apply; the height is kept so nothing jumps. */}
        <div className="mt-8 flex min-h-20 flex-col gap-3">
          {ways?.github && (
            <Button asChild size="lg" className="w-full gap-2.5 text-[0.95rem]">
              <a href={GITHUB_START}>
                <GitHubMark />
                Sign in with GitHub
              </a>
            </Button>
          )}
          {ways?.google && (
            <Button asChild size="lg" variant="outline" className="w-full gap-2.5 text-[0.95rem]">
              <a href={GOOGLE_START}>
                <GoogleMark />
                Sign in with Google
              </a>
            </Button>
          )}
          {ways && <p className="mt-1 text-sm text-muted-ink">{whoCanSignIn(ways)}</p>}
        </div>
      </div>
    </main>
  );
}

import type { ReactNode } from "react";
import { ChartArea, Landmark, ListChecks, LogOut, Receipt, SlidersHorizontal, Wallet } from "lucide-react";
import { NavLink, Outlet } from "react-router";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

const links = [
  { to: "/", label: "Banks", short: "Banks", icon: Landmark, end: true },
  { to: "/accounts", label: "Accounts", short: "Accounts", icon: Wallet },
  { to: "/history", label: "Sync history", short: "History", icon: ListChecks },
  { to: "/settings", label: "Spending rules", short: "Rules", icon: SlidersHorizontal },
];

/*
 * Phone: a two-row top bar. Row one is the wordmark and Log out; row two is a six-up tab strip
 * (icon over a short label) that always fits 390px, Dashboards included as a muted, inert tab.
 * Desktop (md+): a left sidebar with full labels and Log out pinned to the bottom.
 */
const tab = cn(
  "flex min-w-0 flex-col items-center justify-center gap-1 rounded-md px-1 py-1.5 text-[0.72rem] leading-none",
  "md:flex-row md:justify-start md:gap-2.5 md:px-3 md:py-2 md:text-[0.95rem] md:leading-normal",
  "transition-colors",
);

export function Layout() {
  async function logout() {
    await api.logout().catch(() => undefined);
    window.location.assign("/admin/login");
  }

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[15rem_1fr]">
      <aside
        className="sticky top-0 z-20 grid grid-cols-[1fr_auto] items-center gap-x-2 gap-y-1.5 border-b
                   bg-paper/95 px-3 pt-2.5 pb-1.5 backdrop-blur
                   md:flex md:h-dvh md:flex-col md:items-stretch md:gap-8 md:border-r md:border-b-0 md:px-4 md:py-7">
        <div className="px-1 md:px-3">
          <span className="font-display text-[1.6rem] leading-none tracking-tight md:text-[1.9rem]">
            Mintage
          </span>
        </div>

        <nav aria-label="Main"
             className="col-span-2 row-start-2 grid grid-cols-6 gap-0.5 md:flex md:flex-1 md:flex-col">
          {links.map(({ to, label, short, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end}
              className={({ isActive }) => cn(
                tab,
                isActive
                  ? "bg-treasury/10 font-semibold text-treasury"
                  : "text-muted-ink hover:bg-accent hover:text-ink")}>
              <Icon className="size-[1.15rem] md:size-4" aria-hidden />
              <span className="truncate md:hidden">{short}</span>
              <span className="max-md:hidden">{label}</span>
            </NavLink>
          ))}
          <span title="Dashboards are coming in a later version"
                className={cn(tab, "cursor-default text-muted-ink/65 md:mt-3 md:items-start")}>
            <ChartArea className="size-[1.15rem] md:mt-1 md:size-4" aria-hidden />
            <span className="flex flex-col items-center leading-none md:items-start md:leading-tight">
              <span className="truncate">Dashboards</span>
              <span className="sr-only"> (coming later)</span>
              <span aria-hidden className="text-xs max-md:hidden">Coming later</span>
            </span>
          </span>
          <NavLink to="/transactions"
            className={({ isActive }) => cn(
              tab,
              isActive
                ? "bg-treasury/10 font-semibold text-treasury"
                : "text-muted-ink hover:bg-accent hover:text-ink")}>
            <Receipt className="size-[1.15rem] md:size-4" aria-hidden />
            <span className="truncate md:hidden">Activity</span>
            <span className="max-md:hidden">Transactions</span>
          </NavLink>
        </nav>

        <button type="button" onClick={logout}
                className="col-start-2 row-start-1 flex items-center gap-2 rounded-md px-2.5 py-1.5 text-sm
                           text-muted-ink transition-colors hover:bg-accent hover:text-ink
                           md:px-3 md:py-2 md:text-[0.95rem]">
          <LogOut className="size-4" aria-hidden />
          Log out
        </button>
      </aside>

      <main className="min-w-0 px-4 py-8 md:px-12 md:py-12">
        <div className="max-w-[1100px]">
          <Outlet />
        </div>
      </main>
    </div>
  );
}

/** Page title + one line of context. Left-aligned, sentence case. */
export function PageHeader({ title, children, aside }: {
  title: string; children?: ReactNode; aside?: ReactNode;
}) {
  return (
    <header className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-[62ch]">
        <h1 className="text-[1.7rem] leading-tight font-semibold tracking-tight">{title}</h1>
        {children && <p className="mt-1.5 text-muted-ink">{children}</p>}
      </div>
      {aside}
    </header>
  );
}

export function LoadState({ error, what }: { error: unknown; what: string }) {
  if (!error) return <p className="text-muted-ink">Loading {what}…</p>;
  return (
    <p role="alert" className="text-seal">
      Couldn&apos;t load {what}. Check that Mintage is running, then reload the page.
    </p>
  );
}

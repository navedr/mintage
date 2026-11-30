import type { ReactNode } from "react";
import {
  ChartArea, Landmark, ListChecks, LogOut, Receipt, Settings, SlidersHorizontal, Wallet,
} from "lucide-react";
import { Link, NavLink, Outlet, useLocation } from "react-router";
import { ThemeSwitch } from "@/components/ThemeSwitch";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

export const SETTINGS_LINKS = [
  { to: "/settings/banks", label: "Banks", icon: Landmark },
  { to: "/settings/accounts", label: "Accounts", icon: Wallet },
  { to: "/settings/history", label: "Sync history", icon: ListChecks },
  { to: "/settings/rules", label: "Spending rules", icon: SlidersHorizontal },
];

const active = "bg-treasury/10 font-semibold text-treasury";
const idle = "text-muted-ink hover:bg-accent hover:text-ink";

/*
 * Phone: a two-row top bar. Row one is the wordmark and Log out; row two is a three-up tab strip
 * (Overview, Transactions, Settings); the settings pages add their own sub-menu (SettingsLayout).
 * Desktop (md+): a left sidebar with Overview and Transactions, then the four settings pages under a
 * plain "Settings" heading, and Log out pinned to the bottom.
 */
const phoneTab = cn(
  "flex min-w-0 flex-col items-center justify-center gap-1 rounded-md px-1 py-1.5 text-[0.72rem] leading-none",
  "transition-colors",
);
const sideLink = "flex items-center gap-2.5 rounded-md px-3 py-2 text-[0.95rem] transition-colors";

export function Layout() {
  const { pathname } = useLocation();
  const inSettings = pathname === "/settings" || pathname.startsWith("/settings/");

  async function logout() {
    await api.logout().catch(() => undefined);
    window.location.assign("/admin/login?signed_out=1");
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

        {/* Phone: three tabs */}
        <nav aria-label="Main" className="col-span-2 row-start-2 grid grid-cols-3 gap-0.5 md:hidden">
          <NavLink to="/dashboard" className={({ isActive }) => cn(phoneTab, isActive ? active : idle)}>
            <ChartArea className="size-[1.15rem]" aria-hidden />
            <span className="truncate">Overview</span>
          </NavLink>
          <NavLink to="/transactions" className={({ isActive }) => cn(phoneTab, isActive ? active : idle)}>
            <Receipt className="size-[1.15rem]" aria-hidden />
            <span className="truncate">Transactions</span>
          </NavLink>
          <Link to="/settings/banks" aria-current={inSettings ? "page" : undefined}
                className={cn(phoneTab, inSettings ? active : idle)}>
            <Settings className="size-[1.15rem]" aria-hidden />
            <span className="truncate">Settings</span>
          </Link>
        </nav>

        {/* Desktop: sidebar */}
        <nav aria-label="Sidebar" className="flex-1 flex-col gap-0.5 max-md:hidden md:flex">
          <NavLink to="/dashboard" className={({ isActive }) => cn(sideLink, isActive ? active : idle)}>
            <ChartArea className="size-4" aria-hidden />
            Overview
          </NavLink>
          <NavLink to="/transactions" className={({ isActive }) => cn(sideLink, isActive ? active : idle)}>
            <Receipt className="size-4" aria-hidden />
            Transactions
          </NavLink>
          <p id="nav-settings" className="mt-6 mb-1 px-3 text-sm text-muted-ink">Settings</p>
          <ul aria-labelledby="nav-settings" className="flex flex-col gap-0.5">
            {SETTINGS_LINKS.map(({ to, label, icon: Icon }) => (
              <li key={to}>
                <NavLink to={to} className={({ isActive }) => cn(sideLink, "pl-5", isActive ? active : idle)}>
                  <Icon className="size-4" aria-hidden />
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>

        {/* Desktop only; on phones the switch sits at the foot of the Settings pages. */}
        <ThemeSwitch className="max-md:hidden md:mx-1" />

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

import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, Suspense, useEffect, useId, useState } from "react";
import {
  Bell, ChartArea, Landmark, ListChecks, LogOut, Mail, Menu, PieChart, Receipt, Repeat, SlidersHorizontal,
  TrendingUp, Wallet, X,
} from "lucide-react";
import { Dialog as DialogPrimitive } from "radix-ui";
import { NavLink, Outlet, useLocation } from "react-router";
import { ReloadBoundary } from "@/components/ReloadBoundary";
import { useHashScroll } from "@/hooks/useHashScroll";
import { ThemeSwitch } from "@/components/ThemeSwitch";
import { api } from "@/lib/api";
import { isStandalone } from "@/lib/pwa";
import { cn } from "@/lib/utils";

export const MAIN_LINKS = [
  { to: "/dashboard", label: "Overview", icon: ChartArea },
  { to: "/spending", label: "Spending", icon: PieChart },
  { to: "/recurring", label: "Recurring", icon: Repeat },
  { to: "/investments", label: "Investments", icon: TrendingUp },
  { to: "/transactions", label: "Transactions", icon: Receipt },
];

export const SETTINGS_LINKS = [
  { to: "/settings/banks", label: "Banks", icon: Landmark },
  { to: "/settings/accounts", label: "Accounts", icon: Wallet },
  { to: "/settings/email", label: "Email", icon: Mail },
  { to: "/settings/notifications", label: "Notifications", icon: Bell },
  { to: "/settings/history", label: "Sync history", icon: ListChecks },
  { to: "/settings/rules", label: "Spending rules", icon: SlidersHorizontal },
];

const active = "bg-treasury/10 font-semibold text-treasury";
const idle = "text-muted-ink hover:bg-accent hover:text-ink";
const sideLink = "flex items-center gap-2.5 rounded-md px-3 py-2 text-[0.95rem] transition-colors";
const logoutClass = cn(sideLink, "w-full text-muted-ink hover:bg-accent hover:text-ink");

async function logout() {
  await api.logout().catch(() => undefined);
  window.location.assign("/admin/login?signed_out=1");
}

/** Every page in menu order, the settings pages under a plain "Settings" label. */
function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const settingsId = useId();
  const link = ({ isActive }: { isActive: boolean }) => cn(sideLink, isActive ? active : idle);
  return (
    <>
      {MAIN_LINKS.map(({ to, label, icon: Icon }) => (
        <NavLink key={to} to={to} className={link} onClick={onNavigate}>
          <Icon className="size-4" aria-hidden />
          {label}
        </NavLink>
      ))}
      <p id={settingsId} className="mt-6 mb-1 px-3 text-sm text-muted-ink">Settings</p>
      <ul aria-labelledby={settingsId} className="flex flex-col gap-0.5">
        {SETTINGS_LINKS.map(({ to, label, icon: Icon }) => (
          <li key={to}>
            <NavLink to={to} className={({ isActive }) => cn(link({ isActive }), "pl-5")}
                     onClick={onNavigate}>
              <Icon className="size-4" aria-hidden />
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
    </>
  );
}

function Wordmark({ className }: { className?: string }) {
  return (
    <span className={cn("font-display text-[1.6rem] leading-none tracking-tight", className)}>
      Mintage
    </span>
  );
}

/*
 * Phone (< md): a slim top bar with the wordmark and a Menu button that opens a left drawer
 * holding every page, the appearance switch and Log out. The drawer is tied to the location it
 * was opened on, so any navigation (a link, Back) closes it; Radix traps focus, closes on
 * Escape or a scrim tap, and returns focus to the Menu button.
 * Desktop (md+): a left sidebar with the same links, the switch and Log out pinned to the bottom.
 */
function PhoneBar() {
  const location = useLocation();
  const [openedAt, setOpenedAt] = useState<string | null>(null);
  const open = openedAt === location.key;
  const close = () => setOpenedAt(null);
  const drawerId = useId();

  return (
    <header className="sticky top-0 z-20 flex items-center justify-between border-b bg-paper/95 px-4 py-2.5
                       backdrop-blur md:hidden">
      <Wordmark />
      <DialogPrimitive.Root open={open} onOpenChange={(next) => setOpenedAt(next ? location.key : null)}>
        {/* Radix only sets aria-controls while open; the drawer's id is stable, so set it always. */}
        <DialogPrimitive.Trigger
          aria-controls={drawerId}
          className="-mr-1.5 flex items-center gap-2 rounded-md px-2.5 py-1.5 text-sm text-muted-ink
                     transition-colors hover:bg-accent hover:text-ink aria-expanded:bg-accent aria-expanded:text-ink">
          <Menu className="size-[1.15rem]" aria-hidden />
          Menu
        </DialogPrimitive.Trigger>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="drawer-scrim fixed inset-0 z-50 bg-ink/35 dark:bg-black/60" />
          <DialogPrimitive.Content
            id={drawerId}
            aria-describedby={undefined}
            className="drawer-panel fixed inset-y-0 left-0 z-50 flex h-dvh max-h-dvh w-[min(18.5rem,calc(100vw-3.5rem))]
                       flex-col overflow-hidden border-r border-hairline-strong bg-paper px-3 pt-3 pb-4 outline-none">
            <DialogPrimitive.Title className="sr-only">Menu</DialogPrimitive.Title>
            <div className="mb-5 flex shrink-0 items-center justify-between pl-1">
              <Wordmark />
              <DialogPrimitive.Close aria-label="Close menu"
                className="grid size-9 place-items-center rounded-md text-muted-ink transition-colors
                           hover:bg-accent hover:text-ink">
                <X className="size-[1.15rem]" aria-hidden />
              </DialogPrimitive.Close>
            </div>
            {/* Only the links scroll; the switch and Log out stay pinned to the bottom. */}
            <nav aria-label="Menu" className="-mx-1 flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-1">
              <NavLinks onNavigate={close} />
            </nav>
            <div className="mt-4 flex shrink-0 flex-col gap-2 border-t pt-4">
              <ThemeSwitch className="w-full" />
              <button type="button" onClick={logout} className={logoutClass}>
                <LogOut className="size-4" aria-hidden />
                Log out
              </button>
            </div>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </header>
  );
}

/** The remember flag does not survive iOS's GitHub round trip, so the installed app upgrades its
 * own session once it is signed in, unless the owner unticked Remember this device. */
function upgradeToRemembered(onUpgraded: () => void) {
  try {
    if (!isStandalone() || localStorage.getItem("mintage.remember") === "0") return;
  } catch {
    return;
  }
  api.session()
    .then((s) => (s.remembered ? undefined : api.rememberSession().then(onUpgraded)))
    .catch(() => undefined);
}

export function Layout() {
  const { pathname } = useLocation();
  useHashScroll();
  const qc = useQueryClient();
  useEffect(() => {
    // The Notifications page says a push lives only as long as the sign-in: refresh what it shows.
    upgradeToRemembered(() => {
      void qc.invalidateQueries({ queryKey: ["notifications"] });
      void qc.invalidateQueries({ queryKey: ["devices"] });
    });
  }, [qc]);
  return (
    <div className="min-h-dvh md:grid md:grid-cols-[15rem_1fr]">
      <PhoneBar />
      <aside className="sticky top-0 flex h-dvh flex-col gap-8 border-r px-4 py-7 max-md:hidden">
        <Wordmark className="px-3 md:text-[1.9rem]" />
        <nav aria-label="Sidebar" className="flex flex-1 flex-col gap-0.5">
          <NavLinks />
        </nav>
        <ThemeSwitch className="mx-1" />
        <button type="button" onClick={logout} className={logoutClass}>
          <LogOut className="size-4" aria-hidden />
          Log out
        </button>
      </aside>

      <main className="min-w-0 px-4 py-8 md:px-12 md:py-12">
        <div className="max-w-[1100px]">
          {/* Keyed by page, so going to another page clears a failed load. */}
          <ReloadBoundary key={pathname}>
            <Suspense fallback={<p className="text-muted-ink">Loading…</p>}>
              <Outlet />
            </Suspense>
          </ReloadBoundary>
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
        <h1 className="text-[1.7rem] leading-tight font-semibold tracking-tight [overflow-wrap:anywhere]">{title}</h1>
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

import { NavLink, Outlet } from "react-router";
import { SETTINGS_LINKS } from "@/components/Layout";
import { ThemeSwitch } from "@/components/ThemeSwitch";
import { cn } from "@/lib/utils";

/** Settings pages: on phones a compact, scrollable sub-menu of the four pages sits above the page. */
export function SettingsLayout() {
  return (
    <>
      <nav aria-label="Settings"
           className="-mx-4 -mt-4 mb-7 overflow-x-auto border-b px-4 md:hidden">
        <ul className="flex gap-1 whitespace-nowrap">
          {SETTINGS_LINKS.map(({ to, label }) => (
            <li key={to}>
              <NavLink to={to}
                className={({ isActive }) => cn(
                  "-mb-px inline-block border-b-2 px-2.5 pt-1 pb-2.5 text-sm transition-colors",
                  isActive
                    ? "border-treasury font-semibold text-treasury"
                    : "border-transparent text-muted-ink hover:text-ink")}>
                {label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <Outlet />
      <section aria-labelledby="appearance-heading" className="mt-12 border-t pt-6 md:hidden">
        <h2 id="appearance-heading" className="mb-1 font-semibold">Appearance</h2>
        <p className="mb-3 text-sm text-muted-ink">
          System follows your phone's light or dark setting.
        </p>
        <ThemeSwitch />
      </section>
    </>
  );
}

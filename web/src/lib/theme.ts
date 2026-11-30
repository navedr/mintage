import { useSyncExternalStore } from "react";

/** "system" follows the device setting; "light"/"dark" override it (remembered per browser). */
export type ThemeChoice = "system" | "light" | "dark";

// Same key and logic as public/assets/theme-init-v1.js, which applies it before first paint.
export const THEME_KEY = "mintage-theme";
const QUERY = "(prefers-color-scheme: dark)";

export function readChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

function systemDark(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia(QUERY).matches;
}

export function resolveTheme(choice: ThemeChoice, dark = systemDark()): "light" | "dark" {
  return choice === "system" ? (dark ? "dark" : "light") : choice;
}

export function applyTheme(choice: ThemeChoice): void {
  document.documentElement.classList.toggle("dark", resolveTheme(choice) === "dark");
}

// A tiny shared store so every switch on the page (desktop sidebar, phone settings) agrees.
let current: ThemeChoice = readChoice();
const listeners = new Set<() => void>();
let mq: MediaQueryList | null = null;
const onSystemChange = () => applyTheme(current);

export function setThemeChoice(choice: ThemeChoice): void {
  current = choice;
  try {
    if (choice === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, choice);
  } catch {
    // Storage blocked (private mode): the choice still applies for this visit.
  }
  applyTheme(choice);
  listeners.forEach((l) => l());
}

/** Start following the device setting while the choice is "system". Call once at startup. */
export function initTheme(): void {
  current = readChoice();
  applyTheme(current);
  if (typeof window.matchMedia === "function" && !mq) {
    mq = window.matchMedia(QUERY);
    mq.addEventListener("change", onSystemChange);
  }
}

export function useThemeChoice(): ThemeChoice {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => current,
  );
}

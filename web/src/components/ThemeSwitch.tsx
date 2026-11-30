import { useRef } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import { setThemeChoice, type ThemeChoice, useThemeChoice } from "@/lib/theme";
import { cn } from "@/lib/utils";

const OPTIONS: { key: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { key: "system", label: "System", icon: Monitor },
  { key: "light", label: "Light", icon: Sun },
  { key: "dark", label: "Dark", icon: Moon },
];

/** System / Light / Dark as a small radiogroup; arrow keys move and select. */
export function ThemeSwitch({ className }: { className?: string }) {
  const choice = useThemeChoice();
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  function onKeyDown(e: React.KeyboardEvent, i: number) {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (i + step + OPTIONS.length) % OPTIONS.length;
    setThemeChoice(OPTIONS[next].key);
    refs.current[next]?.focus();
  }

  return (
    <div role="radiogroup" aria-label="Appearance"
         className={cn("inline-flex rounded-md border bg-paper p-0.5", className)}>
      {OPTIONS.map(({ key, label, icon: Icon }, i) => {
        const checked = choice === key;
        return (
          <button key={key} type="button" role="radio" aria-checked={checked}
                  ref={(el) => { refs.current[i] = el; }}
                  tabIndex={checked ? 0 : -1} title={label}
                  onClick={() => setThemeChoice(key)} onKeyDown={(e) => onKeyDown(e, i)}
                  className={cn(
                    "flex flex-1 items-center justify-center gap-1.5 rounded px-2.5 py-1.5 text-sm transition-colors",
                    checked ? "bg-accent font-medium text-ink" : "text-muted-ink hover:text-ink")}>
            <Icon className="size-3.5" aria-hidden />
            {label}
          </button>
        );
      })}
    </div>
  );
}

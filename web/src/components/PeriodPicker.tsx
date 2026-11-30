import { useRef } from "react";
import { PERIODS, type PeriodKey } from "@/lib/period";
import { cn } from "@/lib/utils";

/** Segmented radiogroup: arrow keys move and select, Tab enters on the checked option. */
export function PeriodPicker({ value, onChange }: { value: PeriodKey; onChange: (k: PeriodKey) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  function onKeyDown(e: React.KeyboardEvent, i: number) {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (i + step + PERIODS.length) % PERIODS.length;
    onChange(PERIODS[next].key);
    refs.current[next]?.focus();
  }

  return (
    <div role="radiogroup" aria-label="Period"
         className="grid grid-cols-2 gap-px overflow-hidden rounded-md border bg-hairline sm:inline-grid sm:grid-cols-4">
      {PERIODS.map((p, i) => {
        const checked = p.key === value;
        return (
          <button key={p.key} type="button" role="radio" aria-checked={checked}
                  tabIndex={checked ? 0 : -1}
                  ref={(el) => { refs.current[i] = el; }}
                  onClick={() => onChange(p.key)}
                  onKeyDown={(e) => onKeyDown(e, i)}
                  className={cn(
                    "px-3.5 py-2 text-sm whitespace-nowrap transition-colors outline-none",
                    "focus-visible:relative focus-visible:ring-2 focus-visible:ring-ring",
                    checked ? "bg-treasury font-medium text-primary-foreground" : "bg-paper text-muted-ink hover:text-ink")}>
            {p.label}
          </button>
        );
      })}
    </div>
  );
}

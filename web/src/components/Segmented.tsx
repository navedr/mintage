import { useRef } from "react";
import { cn } from "@/lib/utils";

export type SegmentOption<K extends string> = { key: K; label: string };

/** A small segmented radiogroup: arrow keys move and select, Tab enters on the checked option. */
export function Segmented<K extends string>({ label, options, value, onChange, className }: {
  label: string; options: SegmentOption<K>[]; value: K; onChange: (k: K) => void; className?: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  function onKeyDown(e: React.KeyboardEvent, i: number) {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (i + step + options.length) % options.length;
    onChange(options[next].key);
    refs.current[next]?.focus();
  }

  return (
    <div role="radiogroup" aria-label={label}
         className={cn("inline-flex gap-px overflow-hidden rounded-md border bg-hairline", className)}>
      {options.map((o, i) => {
        const checked = o.key === value;
        return (
          <button key={o.key} type="button" role="radio" aria-checked={checked}
                  tabIndex={checked ? 0 : -1}
                  ref={(el) => { refs.current[i] = el; }}
                  onClick={() => onChange(o.key)}
                  onKeyDown={(e) => onKeyDown(e, i)}
                  className={cn(
                    "px-3 py-1.5 text-sm whitespace-nowrap transition-colors outline-none",
                    "focus-visible:relative focus-visible:ring-2 focus-visible:ring-ring",
                    checked ? "bg-wash font-medium text-ink" : "bg-paper text-muted-ink hover:text-ink")}>
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

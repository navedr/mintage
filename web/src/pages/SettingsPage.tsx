import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { LoadState, PageHeader } from "@/components/Layout";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { SETTINGS_KEY } from "@/hooks/useAdmin";
import { api, errorText, isValidationError } from "@/lib/api";
import { categoryLabel, humanize, plural } from "@/lib/format";
import type { CategoryRow, SettingsPayload } from "@/lib/types";

const lines = (text: string) => text.split("\n").map((s) => s.trim()).filter(Boolean);

function RuleCheck({ row, kind, onChange }: {
  row: CategoryRow; kind: "spending" | "income"; onChange: (v: boolean) => void;
}) {
  const id = `${row.detailed}-${kind}`;
  return (
    <div className="flex items-center gap-2">
      <Checkbox id={id} checked={row[kind]} aria-label={`${row.detailed} counts as ${kind}`}
                onCheckedChange={(v) => onChange(v === true)} />
      <label htmlFor={id} aria-hidden className="text-sm text-muted-ink md:hidden">
        {kind === "spending" ? "Spending" : "Income"}
      </label>
    </div>
  );
}

export function SettingsPage() {
  const qc = useQueryClient();
  const { data, error: loadError } = useQuery({ queryKey: SETTINGS_KEY, queryFn: api.settings });
  const [rows, setRows] = useState<CategoryRow[]>([]);
  const [netRefunds, setNetRefunds] = useState(false);
  const [never, setNever] = useState("");
  const [always, setAlways] = useState("");
  const [error, setError] = useState<string | null>(null);
  const showError = (err: unknown) => {
    const text = errorText(err).replace(/[.!?]?$/, ".");
    setError(isValidationError(err) ? `${text} Fix the rule and save again.` : text);
  };

  const load = (s: SettingsPayload) => {
    setRows(s.categories);
    setNetRefunds(s.net_refunds);
    setNever(s.never_count.join("\n"));
    setAlways(s.always_count.join("\n"));
  };
  useEffect(() => { if (data) load(data); }, [data]);

  const save = useMutation({
    mutationFn: () => api.saveSettings({
      categories: rows.map(({ primary, detailed, spending, income }) =>
        ({ primary, detailed, spending, income })),
      net_refunds: netRefunds,
      never_count: lines(never),
      always_count: lines(always),
    }),
    onSuccess: (s) => { setError(null); load(s); qc.setQueryData(SETTINGS_KEY, s); toast.success("Rules saved"); },
    onError: showError,
  });
  const reset = useMutation({
    mutationFn: api.resetSettings,
    onSuccess: (s) => { setError(null); load(s); qc.setQueryData(SETTINGS_KEY, s); toast.success("Rules reset to defaults"); },
    onError: showError,
  });

  const groups = useMemo(() => {
    const out = new Map<string, CategoryRow[]>();
    for (const r of rows) {
      const key = r.primary ?? "Other";
      out.set(key, [...(out.get(key) ?? []), r]);
    }
    return [...out.entries()];
  }, [rows]);

  const update = (detailed: string, patch: Partial<CategoryRow>) =>
    setRows((rs) => rs.map((r) => (r.detailed === detailed ? { ...r, ...patch } : r)));

  if (!data) return <LoadState error={loadError} what="spending rules" />;
  const changed = rows.filter((r) => r.spending !== r.default_spending || r.income !== r.default_income).length;

  return (
    <div>
      <PageHeader title="Spending rules">
        These rules decide what Claude&apos;s <code>spending_summary</code> counts as spending and
        income. Searching transactions is never affected.
      </PageHeader>

      <section aria-labelledby="cat-heading" className="mb-12">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="cat-heading" className="text-lg font-semibold">Categories</h2>
          <p className="text-sm text-muted-ink">
            {changed === 0 ? "All categories use the defaults." : `${plural(changed, "category", "categories")} changed from the defaults.`}
          </p>
        </div>
        {rows.length === 0 && (
          <p className="border-t py-6 text-muted-ink">
            No categorized transactions yet. Categories appear here after your first sync.
          </p>
        )}
        {rows.length > 0 && (
          <div className="hidden grid-cols-[minmax(0,1fr)_5.5rem_5.5rem] gap-4 border-b pb-2 text-sm text-muted-ink md:grid">
            <span>Category</span><span className="text-center">Spending</span><span className="text-center">Income</span>
          </div>
        )}
        {groups.map(([primary, items]) => (
          <div key={primary} className="mt-6 first-of-type:mt-3">
            <h3 className="mb-1 font-semibold">{humanize(primary)}</h3>
            <ul className="divide-y border-y">
              {items.map((r) => {
                const isDefault = r.spending === r.default_spending && r.income === r.default_income;
                return (
                  <li key={r.detailed}
                      className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-x-4 gap-y-1 py-3 md:grid-cols-[minmax(0,1fr)_5.5rem_5.5rem]">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-baseline gap-x-2">
                        <span className="font-medium">{categoryLabel(r.primary, r.detailed)}</span>
                        {!isDefault && <span className="text-sm text-copper">Changed</span>}
                      </div>
                      <div className="text-sm break-words text-muted-ink">
                        {r.example
                          ? `${plural(r.count, "transaction")}, for example `
                          : plural(r.count, "transaction")}
                        {r.example && <span className="text-ink/80">{r.example}</span>}
                      </div>
                      <div className="text-xs break-all text-muted-ink/80">{r.detailed}</div>
                    </div>
                    <div className="flex justify-center">
                      <RuleCheck row={r} kind="spending" onChange={(v) => update(r.detailed, { spending: v })} />
                    </div>
                    <div className="flex justify-center">
                      <RuleCheck row={r} kind="income" onChange={(v) => update(r.detailed, { income: v })} />
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </section>

      <section aria-labelledby="desc-heading" className="mb-10">
        <h2 id="desc-heading" className="mb-4 text-lg font-semibold">Refunds and description rules</h2>
        <div className="mb-6 flex items-start gap-3">
          <Switch id="net-refunds" className="mt-0.5" checked={netRefunds} onCheckedChange={setNetRefunds} />
          <div>
            <Label htmlFor="net-refunds" className="text-[0.95rem]">Refunds reduce spending</Label>
            <p className="mt-1 text-sm text-muted-ink">
              When on, money returned in a spending category is subtracted from that category&apos;s total.
            </p>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          <div className="space-y-2">
            <Label htmlFor="never">Never count transactions containing</Label>
            <Textarea id="never" rows={5} value={never} onChange={(e) => setNever(e.target.value)}
                      spellCheck={false} className="bg-raised" />
          </div>
          <div className="space-y-2">
            <Label htmlFor="always">Always count transactions containing</Label>
            <Textarea id="always" rows={5} value={always} onChange={(e) => setAlways(e.target.value)}
                      spellCheck={false} className="bg-raised" />
          </div>
        </div>
        <p className="mt-3 max-w-[70ch] text-sm text-muted-ink">
          One phrase per line, matched without regard to case against the description or merchant.
          A Never phrase wins over an Always phrase, and both apply to spending and income.
        </p>
      </section>

      <div className="sticky bottom-0 -mx-4 border-t bg-paper/95 px-4 py-4 backdrop-blur md:-mx-12 md:px-12">
        {error && (
          <p role="alert" className="mb-3 text-sm text-seal">
            Not saved: {error}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => save.mutate()} disabled={save.isPending}>Save rules</Button>
          <Button variant="outline" disabled={reset.isPending}
                  onClick={() => window.confirm("Reset all spending rules to the defaults? Your changes and phrases will be cleared.") && reset.mutate()}>
            Reset to defaults
          </Button>
        </div>
      </div>
    </div>
  );
}

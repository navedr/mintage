import { LoadState, PageHeader } from "@/components/Layout";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { useOverview } from "@/hooks/useAdmin";
import { plural, shortDateTime, syncResultText, triggerPhrase, triggerText } from "@/lib/format";

const num = "figures text-right";

export function HistoryPage() {
  const { data, error } = useOverview();
  if (!data) return <LoadState error={error} what="sync history" />;
  return (
    <div>
      <PageHeader title="Sync history">
        Your most recent {plural(data.runs.length, "sync", "syncs")} across all banks. Counts are transactions added,
        changed, or removed by the bank in that sync.
      </PageHeader>
      {data.runs.length === 0 ? (
        <p className="border-t py-6 text-muted-ink">
          No syncs yet. Link a bank and its first sync shows up here.
        </p>
      ) : (
        <>
          <ul className="divide-y border-y lg:hidden">
          {data.runs.map((r, i) => (
            <li key={i} className="py-3.5">
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-medium">{r.institution}</span>
                <span title={r.error_code ?? undefined}
                      className={r.error_code ? "text-sm text-seal" : "text-sm text-treasury"}>
                  {syncResultText(r.error_code)}
                </span>
              </div>
              <div className="mt-0.5 text-sm text-muted-ink">
                {`${shortDateTime(r.finished_at)}, synced ${triggerPhrase(r.trigger)}`}
              </div>
              <div className="mt-1 text-sm">
                {`${r.added} added, ${r.modified} changed, ${r.removed} removed`}
              </div>
            </li>
          ))}
        </ul>
        <Table className="text-[0.95rem] max-lg:hidden">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="text-muted-ink">When</TableHead>
              <TableHead className="text-muted-ink">Bank</TableHead>
              <TableHead className="text-muted-ink">Started by</TableHead>
              <TableHead className={`${num} text-muted-ink`}>Added</TableHead>
              <TableHead className={`${num} text-muted-ink`}>Changed</TableHead>
              <TableHead className={`${num} text-muted-ink`}>Removed</TableHead>
              <TableHead className="text-muted-ink">Result</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.runs.map((r, i) => (
              <TableRow key={i} className="hover:bg-wash">
                <TableCell>{shortDateTime(r.finished_at)}</TableCell>
                <TableCell className="font-medium">{r.institution}</TableCell>
                <TableCell>{triggerText(r.trigger)}</TableCell>
                <TableCell className={num}>{r.added}</TableCell>
                <TableCell className={num}>{r.modified}</TableCell>
                <TableCell className={num}>{r.removed}</TableCell>
                <TableCell title={r.error_code ?? undefined}
                           className={r.error_code ? "text-seal" : "text-treasury"}>
                  {syncResultText(r.error_code)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        </>
      )}
    </div>
  );
}

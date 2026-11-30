import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { LoadState, PageHeader } from "@/components/Layout";
import { PeriodPicker } from "@/components/PeriodPicker";
import { AccountsPanel } from "@/components/overview/AccountsPanel";
import { BalancesPanel } from "@/components/overview/BalancesPanel";
import { CashFlowPanel } from "@/components/overview/CashFlowPanel";
import { NetWorthPanel } from "@/components/overview/NetWorthPanel";
import { PortfolioPanel } from "@/components/overview/PortfolioPanel";
import { CurrencyNote } from "@/components/overview/shared";
import { SpendingPanel } from "@/components/overview/SpendingPanel";
import { WorthALookPanel } from "@/components/overview/WorthALookPanel";
import { useOverview } from "@/hooks/useAdmin";
import { api } from "@/lib/api";
import { shortDate } from "@/lib/format";
import { DEFAULT_PERIOD, isPeriodKey, periodRange, type PeriodKey } from "@/lib/period";

const link = "text-treasury underline underline-offset-4";

export function OverviewPage() {
  const [params, setParams] = useSearchParams();
  const periodParam = params.get("period");
  const period: PeriodKey = isPeriodKey(periodParam) ? periodParam : DEFAULT_PERIOD;
  const { start, end } = periodRange(period);

  const overview = useOverview();
  const dash = useQuery({
    queryKey: ["dashboard", start, end],
    queryFn: () => api.dashboard({ start, end }),
    placeholderData: keepPreviousData,
  });

  function setPeriod(k: PeriodKey) {
    setParams((prev) => {
      const sp = new URLSearchParams(prev);
      if (k === DEFAULT_PERIOD) sp.delete("period"); else sp.set("period", k);
      return sp;
    }, { replace: true });
  }

  const header = (
    <PageHeader title="Overview" aside={<PeriodPicker value={period} onChange={setPeriod} />}>
      {shortDate(start)} to {shortDate(end)}. Spending and income follow your{" "}
      <Link to="/settings/rules" className={link}>spending rules</Link>; pending transactions
      aren&apos;t counted.
    </PageHeader>
  );

  if (overview.data && overview.data.items.length === 0) {
    return (
      <div>
        <PageHeader title="Overview" />
        <p className="border-t py-6 text-muted-ink">
          Nothing to show yet. <Link to="/settings/banks" className={link}>Link a bank</Link> and
          your cash flow, spending and balances appear here after the first sync.
        </p>
      </div>
    );
  }

  if (!dash.data) {
    return (
      <div>
        {header}
        <LoadState error={dash.error} what="your overview" />
      </div>
    );
  }

  const d = dash.data;
  const [main, ...rest] = d.currencies;

  return (
    <div>
      {header}
      <CurrencyNote others={rest.map((c) => c.currency)} className="-mt-5 mb-8" />
      <div className="space-y-16">
        <NetWorthPanel />
        <CashFlowPanel block={main} periodStart={start} />
        <WorthALookPanel />
        <SpendingPanel block={main} />
        <AccountsPanel block={main} period={period} />
        <BalancesPanel balances={d.balances} />
        <PortfolioPanel portfolio={d.portfolio} />
      </div>
    </div>
  );
}

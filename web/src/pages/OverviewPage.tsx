import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { SettingsLink } from "@/components/OwnerOnly";
import { LoadState, PageHeader } from "@/components/Layout";
import { PeriodPicker } from "@/components/PeriodPicker";
import { ReloadBoundary } from "@/components/ReloadBoundary";
import { AccountsPanel } from "@/components/overview/AccountsPanel";
import { BalancesPanel } from "@/components/overview/BalancesPanel";
import { PortfolioPanel } from "@/components/overview/PortfolioPanel";
import { RecentPanel } from "@/components/overview/RecentPanel";
import { CurrencyNote } from "@/components/overview/shared";
import { SpendingPanel } from "@/components/overview/SpendingPanel";
import { WorthALookPanel } from "@/components/overview/WorthALookPanel";
import { useOverview } from "@/hooks/useAdmin";
import { usePeriodParam } from "@/hooks/usePeriod";
import { api } from "@/lib/api";
import { shortDate } from "@/lib/format";

// The two chart panels load recharts after the rest of the Overview has rendered.
const NetWorthPanel = lazy(() =>
  import("@/components/overview/NetWorthPanel").then((m) => ({ default: m.NetWorthPanel })));
const CashFlowPanel = lazy(() =>
  import("@/components/overview/CashFlowPanel").then((m) => ({ default: m.CashFlowPanel })));

function ChartLoading() {
  return <p className="text-muted-ink">Loading chart…</p>;
}

const link = "text-treasury underline underline-offset-4";

export function OverviewPage() {
  const { period, start, end, setPeriod } = usePeriodParam();

  const overview = useOverview();
  const dash = useQuery({
    queryKey: ["dashboard", start, end],
    queryFn: () => api.dashboard({ start, end }),
    placeholderData: keepPreviousData,
  });

  const header = (
    <PageHeader title="Overview" aside={<PeriodPicker value={period} onChange={setPeriod} />}>
      {shortDate(start)} to {shortDate(end)}. Spending and income follow your{" "}
      <SettingsLink to="/settings/rules" className={link}>spending rules</SettingsLink>; pending transactions
      aren&apos;t counted.
    </PageHeader>
  );

  if (overview.data && overview.data.items.length === 0) {
    return (
      <div>
        <PageHeader title="Overview" />
        <p className="border-t py-6 text-muted-ink">
          Nothing to show yet. <SettingsLink to="/settings/banks" className={link}>Link a bank</SettingsLink> and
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
        <WorthALookPanel />
        <RecentPanel />
        <ReloadBoundary>
          <Suspense fallback={<ChartLoading />}><CashFlowPanel block={main} periodStart={start} /></Suspense>
        </ReloadBoundary>
        <SpendingPanel block={main} period={period} />
        <AccountsPanel block={main} period={period} />
        <BalancesPanel balances={d.balances} />
        <ReloadBoundary>
          <Suspense fallback={<ChartLoading />}><NetWorthPanel /></Suspense>
        </ReloadBoundary>
        <PortfolioPanel portfolio={d.portfolio} />
      </div>
    </div>
  );
}

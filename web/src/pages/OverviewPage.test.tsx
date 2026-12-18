import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import { lastDays } from "@/lib/period";
import type { Dashboard, Overview, TxnPage, TxnRow } from "@/lib/types";
import { OverviewPage } from "./OverviewPage";

const chart = vi.hoisted(() => ({ fail: false }));
vi.mock("@/components/overview/NetWorthPanel", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/components/overview/NetWorthPanel")>();
  return {
    NetWorthPanel: () => {
      if (chart.fail) throw new TypeError("Failed to fetch dynamically imported module");
      return <real.NetWorthPanel />;
    },
  };
});

const overview: Overview = {
  plaid_env: "sandbox", slots_used: 1, slots_cap: 10, runs: [],
  items: [{ id: 1, institution: "Chase", status: "ok", error_code: null, last_success_at: null,
            account_count: 2, logo: null, brand_color: null, investments: "yes" }],
  accounts: [],
};

const months = Array.from({ length: 12 }, (_, i) => {
  const m = ((11 + i) % 12) + 1;
  const y = i === 0 ? 2025 : 2026;
  return { month: `${y}-${String(m).padStart(2, "0")}`, out_cents: 10000 * (i + 1), in_cents: 20000 };
});

const hoursAgo = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();

const dashboard: Dashboard = {
  period: { start: "2026-09-01", end: "2026-11-29" },
  currencies: [
    {
      currency: "USD", count: 120,
      cash_flow: { out_cents: 421055, in_cents: 600000, net_cents: 178945, months },
      categories: { groups: [{ key: "FOOD_AND_DRINK", total_cents: 52000, count: 14 }], other_cents: 9000 },
      merchants: [{ key: "Trader Joe's", total_cents: 31000, count: 3 }],
      accounts: [{ account_id: "acc-1", name: "Checking", mask: "0001", institution: "Chase",
                   out_cents: 500000, in_cents: 600000, count: 42 }],
    },
    {
      currency: "EUR", count: 2,
      cash_flow: { out_cents: 0, in_cents: 0, net_cents: 0, months },
      categories: { groups: [], other_cents: 0 }, merchants: [], accounts: [],
    },
  ],
  balances: {
    currency: "USD", other_currencies: [], as_of: "2026-11-29T01:00:00+00:00",
    assets_cents: 1500000, liabilities_cents: 250000, net_worth_cents: 1250000,
    groups: [
      { type: "depository", kind: "asset", total_cents: 1500000,
        accounts: [{ account_id: "acc-1", name: "Checking", mask: "0001", institution: "Chase",
                     balance_cents: 1500000, as_of: hoursAgo(2) }] },
      { type: "credit", kind: "liability", total_cents: 250000,
        accounts: [{ account_id: "acc-2", name: "Sapphire", mask: "4444", institution: "Chase",
                     balance_cents: 250000, as_of: hoursAgo(72) }] },
    ],
  },
  portfolio: {
    currency: "USD", other_currencies: [], as_of: "2026-11-27", value_cents: 9000000,
    holdings: [{ security_id: "sec-vti", name: "Vanguard Total Stock Market ETF", ticker: "VTI",
                 value_cents: 8000000 }],
    other_cents: 1000000,
    by_type: [{ type: "etf", value_cents: 8000000 }, { type: "mutual_fund", value_cents: 1000000 }],
  },
};

function txn(i: number): TxnRow {
  return {
    id: `t-${i}`, date: "2026-11-28", amount_cents: 1000 + i, currency: "USD", name: `Shop ${i}`,
    merchant_name: null, category_primary: null, category_detailed: null, pending: i === 0,
    account_id: "acc-1", account_name: "Checking", account_mask: "0001", institution: "Chase",
  };
}

function renderPage(ov: Overview = overview, url = "/dashboard",
                    recent: TxnPage = { total: 0, rows: [] }) {
  vi.spyOn(apiModule.api, "transactions").mockResolvedValue(recent);
  vi.spyOn(apiModule.api, "overview").mockResolvedValue(ov);
  const dash = vi.spyOn(apiModule.api, "dashboard").mockResolvedValue(dashboard);
  vi.spyOn(apiModule.api, "netWorth").mockResolvedValue({
    currency: "USD", other_currencies: [], first_snapshot: "2026-11-01",
    points: [{ date: "2026-11-29", cash_minus_debts_cents: 1250000, net_worth_cents: 10250000,
               estimated: false }],
  });
  vi.spyOn(apiModule.api, "alerts").mockResolvedValue({ items: [], dismissed_count: 0 });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}><OverviewPage /></MemoryRouter>
    </QueryClientProvider>,
  );
  return dash;
}

/** Figures set their cents in a nested span, so match on the element's whole text. */
const figure = (text: string) => (_: string, el: Element | null) =>
  el?.tagName === "DD" && el.textContent === text;

beforeEach(() => {
  vi.spyOn(apiModule.api, "session").mockResolvedValue({ csrf: "t", role: "owner" });
});

afterEach(() => {
  chart.fail = false;
  vi.restoreAllMocks();
});

describe("OverviewPage", () => {
  it("spending rows link to their category for the chosen period", async () => {
    renderPage(overview, "/dashboard?period=12m");
    const spending = await screen.findByRole("region", { name: "Spending breakdown" });
    expect(await within(spending).findByRole("link", { name: /Food and drink.*\$520\.00/ }))
      .toHaveAttribute("href", "/spending/FOOD_AND_DRINK?period=12m");
    expect(within(spending).getByRole("link", { name: /Everything else/ }))
      .toHaveAttribute("href", "/spending?period=12m");
  });

  it("renders every panel from the dashboard", async () => {
    const dash = renderPage();
    const cash = await screen.findByRole("region", { name: "Cash flow" });
    expect(within(cash).getByText(figure("$4,210.55"))).toBeInTheDocument();
    expect(within(cash).getByText(figure("$6,000.00"))).toBeInTheDocument();
    expect(within(cash).getByText(figure("+$1,789.45"))).toBeInTheDocument();
    expect(within(cash).getByRole("img", { name: /money in and out for the last 12 months/i }))
      .toBeInTheDocument();
    const table = within(cash).getByRole("table", { name: /money in and out by month/i });
    expect(table.parentElement).toHaveClass("sr-only");
    expect(within(table).getAllByRole("row")).toHaveLength(13);
    expect(dash).toHaveBeenCalledWith(expect.objectContaining({ start: expect.any(String) }));

    const spending = screen.getByRole("region", { name: "Spending breakdown" });
    expect(within(spending).getByRole("link", { name: /Food and drink/ }))
      .toHaveAttribute("href", "/spending/FOOD_AND_DRINK");
    expect(within(spending).getByRole("link", { name: /Everything else/ }))
      .toHaveAttribute("href", "/spending");
    expect(within(spending).getByRole("link", { name: /Trader Joe's.*3 transactions.*\$310\.00/ }))
      .toHaveAttribute("href", "/merchants/Trader%20Joe's");
    expect(screen.getByText("3 transactions")).toBeInTheDocument();

    const byAccount = screen.getByRole("region", { name: "Transactions by account" });
    const link = within(byAccount).getByRole("link", { name: "Checking ••0001" });
    expect(link.getAttribute("href")).toContain("account=acc-1");
    expect(link.getAttribute("href")).toContain("period=3m");

    const balances = screen.getByRole("region", { name: "Balances now" });
    expect(within(balances).getByText(figure("$12,500.00"))).toBeInTheDocument();
    expect(within(balances).getByText("Credit cards")).toBeInTheDocument();
    expect(within(balances).getByText("Chase · updated 2 hours ago")).toBeInTheDocument();
    expect(within(balances).getByText("Chase · updated 3 days ago")).toBeInTheDocument();
    expect(within(balances).getByText("Oldest update 3 days ago")).toBeInTheDocument();

    const portfolio = screen.getByRole("region", { name: "Portfolio" });
    expect(within(portfolio).getByText("VTI")).toBeInTheDocument();
    expect(within(portfolio).getByText("Mutual fund")).toBeInTheDocument();

    expect(screen.getByText("Amounts in EUR aren't included.")).toBeInTheDocument();
  });

  it("leads with what changed and keeps net worth near the end", async () => {
    renderPage();
    await screen.findByRole("region", { name: "Cash flow" });
    expect(await screen.findByText("Nothing unusual in the last 30 days.")).toBeInTheDocument();
    expect(await screen.findByText("No transactions in the last 7 days.")).toBeInTheDocument();
    await screen.findByRole("region", { name: /net worth/i });
    // Panels are labelled by their heading; groups inside Balances are labelled regions too.
    const names = screen.getAllByRole("region").map((r) => r.getAttribute("aria-labelledby"))
      .filter((n) => n !== null);
    expect(names).toEqual(["worth-a-look", "recent", "cash-flow", "spending", "by-account", "balances",
                           "net-worth", "portfolio"]);
  });

  it("shows the newest ten transactions of the last 7 days, whatever the period", async () => {
    renderPage(overview, "/dashboard?period=12m",
               { total: 12, rows: Array.from({ length: 12 }, (_, i) => txn(i)) });
    const recent = await screen.findByRole("region", { name: "Last 7 days" });
    expect(await within(recent).findAllByRole("listitem")).toHaveLength(10);
    expect(within(recent).getByText("12 transactions")).toBeInTheDocument();
    expect(within(recent).getByText("Pending")).toBeInTheDocument();
    expect(within(recent).queryByRole("button", { name: /Load/ })).not.toBeInTheDocument();
    expect(within(recent).getByRole("link", { name: "See all" })).toHaveAttribute("href", "/transactions");
    expect(apiModule.api.transactions).toHaveBeenCalledWith(expect.objectContaining(lastDays(7)));
  });

  it("offers a reload when a chart panel fails to load, and shows the rest", async () => {
    chart.fail = true;
    vi.spyOn(console, "error").mockImplementation(() => undefined); // React reports the throw
    renderPage();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Mintage was updated.");
    expect(within(alert).getByRole("button", { name: "Reload" })).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Cash flow" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Balances now" })).toBeInTheDocument();
  });

  it("points to Banks when no bank is linked", async () => {
    renderPage({ ...overview, items: [] });
    const link = await screen.findByRole("link", { name: "Link a bank" });
    expect(link.getAttribute("href")).toMatch(/\/settings\/banks$/);
    expect(screen.queryByRole("region", { name: "Cash flow" })).not.toBeInTheDocument();
  });

  it("asks for the period in the URL", async () => {
    const dash = renderPage(overview, "/dashboard?period=12m");
    await screen.findByRole("region", { name: "Cash flow" });
    expect(screen.getByRole("radio", { name: "Last 12 months" })).toHaveAttribute("aria-checked", "true");
    const { start } = dash.mock.calls[0][0];
    const s = new Date(`${start}T00:00:00`);
    const now = new Date();
    expect((now.getFullYear() - s.getFullYear()) * 12 + now.getMonth() - s.getMonth()).toBe(11);
  });
});

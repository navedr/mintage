import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { InvestmentFigures, Investments } from "@/lib/types";
import { InvestmentsPage } from "./InvestmentsPage";

const zero: InvestmentFigures = {
  dividends_cents: 0, interest_cents: 0, fees_cents: 0, deposits_cents: 0, withdrawals_cents: 0,
};

const data: Investments = {
  currency: "USD", other_currencies: ["CAD"], as_of: "2026-11-27",
  value_cents: 1_500_000, cost_basis_cents: 1_000_000, gain_cents: 200_000,
  holdings: [
    {
      security_id: "s1", name: "Total Market Index", ticker: "VTI", type: "etf",
      value_cents: 1_000_000, cost_basis_cents: 800_000, gain_cents: 200_000, gain_pct: 0.25,
      share: 0.6667,
      accounts: [
        { account_id: "a1", name: "Brokerage", mask: "1111", value_cents: 700_000 },
        { account_id: "a2", name: "IRA", mask: "2222", value_cents: 300_000 },
      ],
    },
    {
      security_id: "s2", name: "Bond Fund", ticker: null, type: "mutual fund",
      value_cents: 300_000, cost_basis_cents: 320_000, gain_cents: -20_000, gain_pct: -0.0625,
      share: 0.2,
      accounts: [{ account_id: "a1", name: "Brokerage", mask: "1111", value_cents: 300_000 }],
    },
    {
      security_id: "s3", name: "Cash", ticker: null, type: "cash",
      value_cents: 200_000, cost_basis_cents: null, gain_cents: null, gain_pct: null, share: 0.1333,
      accounts: [{ account_id: "a1", name: "Brokerage", mask: "1111", value_cents: 200_000 }],
    },
  ],
  by_account: [
    { account_id: "a1", name: "Brokerage", mask: "1111", institution: "Fidelity", value_cents: 1_200_000 },
    { account_id: "a2", name: "IRA", mask: "2222", institution: "Vanguard", value_cents: 300_000 },
  ],
  by_type: [
    { type: "etf", value_cents: 1_000_000 },
    { type: "mutual fund", value_cents: 300_000 },
    { type: "cash", value_cents: 200_000 },
  ],
  months: [
    { month: "2026-09", ...zero, dividends_cents: 1200, fees_cents: 300, deposits_cents: 50_000 },
    { month: "2026-10", ...zero, interest_cents: 450 },
    { month: "2026-11", ...zero, dividends_cents: 800, withdrawals_cents: 20_000 },
  ],
  totals: {
    dividends_cents: 2000, interest_cents: 450, fees_cents: 300, deposits_cents: 50_000,
    withdrawals_cents: 20_000,
  },
};

function renderPage(d: Investments = data, url = "/investments") {
  const spy = vi.spyOn(apiModule.api, "investments").mockResolvedValue(d);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}><InvestmentsPage /></MemoryRouter>
    </QueryClientProvider>,
  );
  return spy;
}

const dd = (text: string) => (_: string, el: Element | null) => el?.tagName === "DD" && el.textContent === text;

beforeEach(() => {
  vi.spyOn(apiModule.api, "session").mockResolvedValue({ csrf: "t", role: "owner" });
});

afterEach(() => vi.restoreAllMocks());

describe("InvestmentsPage", () => {
  it("shows the total value and the gain in treasury, with the currency note", async () => {
    const spy = renderPage(data, "/investments?period=12m");
    expect(await screen.findByText(dd("$15,000.00"))).toBeInTheDocument();
    const gain = screen.getByText(dd("+$2,000.00+20.0%"));
    expect(gain).toHaveClass("text-treasury");
    expect(screen.getByText(/Leaves out 1 holding without a cost basis/)).toBeInTheDocument();
    expect(screen.getByText("Amounts in CAD aren't included.")).toBeInTheDocument();
    expect(screen.getByText(/Prices as of Nov 27/)).toBeInTheDocument();
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ start: expect.any(String), end: expect.any(String) }));
  });

  it("shows a loss in seal", async () => {
    renderPage({ ...data, gain_cents: -5000, cost_basis_cents: 100_000 });
    const loss = await screen.findByText(dd("−$50.00−5.0%"));
    expect(loss).toHaveClass("text-seal");
  });

  it("shows a dash when no holding has a cost basis", async () => {
    renderPage({ ...data, gain_cents: null, cost_basis_cents: null });
    const unknown = await screen.findByText(dd("—Not known"));
    expect(unknown.querySelector(".text-muted-ink")).not.toBeNull();
  });

  it("lists holdings with cost basis, gain and share, and expands the account split", async () => {
    renderPage();
    const table = await screen.findByRole("table", { name: "Holdings" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4); // header + 3 holdings
    const vti = rows[1];
    expect(vti).toHaveTextContent("VTI");
    expect(vti).toHaveTextContent("Total Market Index");
    expect(vti).toHaveTextContent("$10,000.00");
    expect(vti).toHaveTextContent("$8,000.00");
    expect(vti).toHaveTextContent("+$2,000.00");
    expect(vti).toHaveTextContent("+25.0%");
    expect(vti).toHaveTextContent("67%");
    expect(within(rows[2]).getByText("−$200.00").className).toContain("text-seal");
    expect(rows[2]).toHaveTextContent("−6.3%");
    expect(rows[3]).toHaveTextContent("Not known");

    // Only multi-account holdings expand.
    expect(within(rows[2]).queryByRole("button")).toBeNull();
    const toggle = within(vti).getByRole("button", { name: /VTI in 2 accounts/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    const controlled = toggle.getAttribute("aria-controls")!.split(" ");
    expect(controlled).toHaveLength(2);
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const split = within(table).getAllByRole("row");
    expect(split).toHaveLength(6);
    expect(split[2]).toHaveTextContent("Brokerage ••1111");
    expect(split[2]).toHaveTextContent("$7,000.00");
    expect(split[3]).toHaveTextContent("IRA ••2222");
    expect(controlled.map((id) => document.getElementById(id))).toEqual([split[2], split[3]]);
    expect(split[2].querySelector(".truncate")).toBeNull();
    fireEvent.click(toggle);
    expect(within(table).getAllByRole("row")).toHaveLength(4);
  });

  it("shows allocation by account and by type", async () => {
    renderPage();
    const byAccount = await screen.findByRole("list", { name: "Allocation by account" });
    const acc = within(byAccount).getAllByRole("listitem");
    expect(acc[0]).toHaveTextContent("Brokerage ••1111");
    expect(acc[0]).toHaveTextContent("Fidelity, 80%");
    expect(acc[0]).toHaveTextContent("$12,000.00");
    const byType = screen.getByRole("list", { name: "Allocation by type" });
    const types = within(byType).getAllByRole("listitem");
    expect(types).toHaveLength(3);
    expect(types[0]).toHaveTextContent(/^ETF\$10,000\.0067%$/);
    expect(types[1]).toHaveTextContent(/^Mutual fund\$3,000\.0020%$/);
    expect(types[2]).toHaveTextContent(/^Cash\$2,000\.0013%$/);
  });

  it("charts income and costs and contributions with totals and tables", async () => {
    renderPage();
    const income = await screen.findByRole("region", { name: "Income and costs" });
    expect(within(income).getByText(dd("$20.00"))).toBeInTheDocument();
    expect(within(income).getByText(dd("$4.50"))).toBeInTheDocument();
    expect(within(income).getByText(dd("$3.00"))).toBeInTheDocument();
    expect(within(income).getByRole("img", { name: /dividends, interest and fees by month/i })).toBeInTheDocument();
    const t1 = within(income).getByRole("table");
    expect(t1.parentElement).toHaveClass("sr-only");
    const r1 = within(t1).getAllByRole("row");
    expect(r1).toHaveLength(4);
    expect(r1[0]).toHaveTextContent("MonthDividendsInterestFees");
    expect(r1[1]).toHaveTextContent("September 2026$12.00$0.00$3.00");

    const contrib = screen.getByRole("region", { name: "Contributions" });
    expect(within(contrib).getByText(dd("$500.00"))).toBeInTheDocument();
    expect(within(contrib).getByText(dd("$200.00"))).toBeInTheDocument();
    expect(within(contrib).getByText(dd("+$300.00"))).toBeInTheDocument();
    const r2 = within(within(contrib).getByRole("table")).getAllByRole("row");
    expect(r2[0]).toHaveTextContent("MonthDepositsWithdrawals");
    expect(r2[3]).toHaveTextContent("November 2026$0.00$200.00");
  });

  it("has empty states for the monthly sections", async () => {
    renderPage({ ...data, months: data.months.map((m) => ({ ...m, ...zero })), totals: zero });
    expect(await screen.findByText("No dividends, interest or fees in this period.")).toBeInTheDocument();
    expect(screen.getByText("No deposits or withdrawals in this period.")).toBeInTheDocument();
  });

  it("says so when there are no investments at all", async () => {
    renderPage({
      ...data, other_currencies: [], as_of: null, value_cents: 0, cost_basis_cents: null,
      gain_cents: null, holdings: [], by_account: [], by_type: [],
      months: data.months.map((m) => ({ ...m, ...zero })), totals: zero,
    });
    expect(await screen.findByText(/No investment accounts yet/)).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Add a bank" })).toHaveAttribute("href", "/settings/banks");
    expect(screen.queryByRole("table", { name: "Holdings" })).toBeNull();
  });
});

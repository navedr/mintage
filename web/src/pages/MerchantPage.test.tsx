import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import { ApiError } from "@/lib/api";
import type { Merchant, TxnRow } from "@/lib/types";
import { MerchantPage } from "./MerchantPage";

const months = Array.from({ length: 24 }, (_, i) => {
  const d = new Date(2024, 11 + i, 1);
  return {
    month: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`,
    out_cents: i === 23 ? 4210 : 2000, in_cents: i === 20 ? 500 : 0,
  };
});

const data: Merchant = {
  merchant: "Trader Joe's", currency: "USD", other_currencies: [],
  total_cents: 123456, total_12m_cents: 65432, count: 40, average_cents: 3086,
  median_gap_days: 9, first_date: "2024-03-02", last_date: "2026-11-28",
  months,
  accounts: [{ account_id: "acc-1", name: "Sapphire", mask: "4444" },
             { account_id: "acc-2", name: "Checking", mask: null }],
  category: "FOOD_AND_DRINK",
};

const txn: TxnRow = {
  id: "t1", date: "2026-11-28", amount_cents: 4210, currency: "USD", name: "TRADER JOE'S #12",
  merchant_name: "Trader Joe's", category_primary: "FOOD_AND_DRINK",
  category_detailed: "FOOD_AND_DRINK_GROCERIES", pending: false, account_id: "acc-1",
  account_name: "Sapphire", account_mask: "4444", institution: "Chase",
};

function renderPage(url = "/merchants/Trader%20Joe's") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes><Route path="/merchants/:key" element={<MerchantPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const dd = (text: string) => (_: string, el: Element | null) =>
  el?.tagName === "DD" && el.textContent === text;

afterEach(() => vi.restoreAllMocks());

describe("MerchantPage", () => {
  it("shows the figures, category, accounts and chart", async () => {
    const spy = vi.spyOn(apiModule.api, "merchant").mockResolvedValue(data);
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn] });
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Trader Joe's" })).toBeInTheDocument();
    expect(await screen.findByText(dd("$654.32"))).toBeInTheDocument();
    expect(spy).toHaveBeenCalledWith("Trader Joe's");
    expect(screen.getByText(dd("$1,234.56"))).toBeInTheDocument();
    expect(screen.getByText(dd("40"))).toBeInTheDocument();
    expect(screen.getByText(dd("$30.86"))).toBeInTheDocument();
    expect(screen.getByText("About every 9 days")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Food and drink" }))
      .toHaveAttribute("href", "/spending/FOOD_AND_DRINK");
    expect(screen.getByText(/Since Mar 2, 2024/)).toBeInTheDocument();

    const accounts = screen.getByRole("list", { name: "Accounts used" });
    expect(within(accounts).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Sapphire ••4444", "Checking"]);

    const chart = screen.getByRole("region", { name: "Last 24 months" });
    expect(within(chart).getByRole("img", { name: /money to and from trader joe's by month/i }))
      .toBeInTheDocument();
    const table = within(chart).getByRole("table");
    expect(table.parentElement).toHaveClass("sr-only");
    expect(within(table).getAllByRole("row")).toHaveLength(25);
    expect(within(table).getByText("$42.10")).toBeInTheDocument();
  });

  it("lists the merchant's transactions with the shared list", async () => {
    vi.spyOn(apiModule.api, "merchant").mockResolvedValue(data);
    const spy = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn] });
    renderPage();
    const panel = await screen.findByRole("region", { name: "Transactions" });
    expect(await within(panel).findByText("TRADER JOE'S #12")).toBeInTheDocument();
    expect(within(panel).getByText("−$42.10")).toBeInTheDocument();
    expect(within(panel).getByText("Groceries")).toBeInTheDocument();
    expect(within(panel).getByText("Sapphire ••4444")).toBeInTheDocument();
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({
      merchant: "Trader Joe's", start: "2024-03-02", offset: 0,
    }));
  });

  it("says when a merchant has no gap yet and when money came back", async () => {
    vi.spyOn(apiModule.api, "merchant").mockResolvedValue({
      ...data, count: 1, median_gap_days: null, total_cents: -5000, total_12m_cents: -5000,
      average_cents: -5000, category: null,
    });
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage();
    expect(await screen.findByText("Only once so far")).toBeInTheDocument();
    expect(screen.getAllByText(dd("+$50.00")).length).toBeGreaterThan(0);
  });

  it("lists pending charges for a merchant with no settled ones", async () => {
    vi.spyOn(apiModule.api, "merchant").mockRejectedValue(new ApiError(404, "unknown_merchant"));
    const spy = vi.spyOn(apiModule.api, "transactions")
      .mockResolvedValue({ total: 1, rows: [{ ...txn, pending: true }] });
    renderPage();
    expect(await screen.findByText("No settled transactions from this merchant yet.")).toBeInTheDocument();
    const panel = screen.getByRole("region", { name: "Transactions" });
    expect(await within(panel).findByText("TRADER JOE'S #12")).toBeInTheDocument();
    expect(within(panel).getByText("Pending")).toBeInTheDocument();
    const call = spy.mock.calls[0][0];
    expect(call).toMatchObject({ merchant: "Trader Joe's", offset: 0 });
    const years = Number(call.end!.slice(0, 4)) - Number(call.start!.slice(0, 4));
    expect(years).toBeGreaterThanOrEqual(4);
  });

  it("explains an unknown merchant", async () => {
    vi.spyOn(apiModule.api, "merchant").mockRejectedValue(new ApiError(404, "unknown_merchant"));
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage("/merchants/Nobody");
    expect(await screen.findByText("There are no transactions from that merchant."))
      .toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Search transactions" })).toHaveAttribute("href", "/transactions");
  });
});

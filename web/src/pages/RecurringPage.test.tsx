import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { Recurring, RecurringItem } from "@/lib/types";
import { RecurringPage } from "./RecurringPage";

function item(merchant: string, extra: Partial<RecurringItem> = {}): RecurringItem {
  return {
    merchant, direction: "out", currency: "USD", category: "ENTERTAINMENT", cadence: "monthly",
    typical_cents: 1599, monthly_cents: 1599, last_date: "2026-11-15", last_cents: 1599,
    previous_cents: 1599, next_date: "2026-12-15", status: "active", price_change_cents: null,
    accounts: [{ account_id: "acc-1", name: "Sapphire", mask: "4444" }], count: 12,
    last_transaction_id: `t-${merchant}`, ...extra,
  };
}

const data: Recurring = {
  currency: "USD", other_currencies: ["EUR"], monthly_out_cents: 23432,
  out: [
    item("Rent Co", { typical_cents: 20000, monthly_cents: 20000, next_date: "2026-12-28" }),
    item("Streamly", { price_change_cents: 200, last_cents: 1799, previous_cents: 1599 }),
    item("Gym", { cadence: "biweekly", typical_cents: 800, monthly_cents: 1733, next_date: "2026-12-02",
                  accounts: [{ account_id: "a", name: "Checking", mask: "0001" },
                             { account_id: "b", name: "Savings", mask: null }] }),
  ],
  income: [item("Employer", { direction: "in", cadence: "twice_monthly", typical_cents: 300000,
                              monthly_cents: 600000, next_date: "2026-12-31" }),
           item("Side gig", { direction: "in", typical_cents: 5000, monthly_cents: 5000,
                              next_date: "2026-12-01" })],
  stopped: [item("Old Paper", { status: "stopped", cadence: "yearly", last_date: "2025-09-01" })],
};

function renderPage(d: Recurring = data) {
  vi.spyOn(apiModule.api, "recurring").mockResolvedValue(d);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><RecurringPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

const figure = (text: string) => (_: string, el: Element | null) =>
  el?.tagName === "DD" && el.textContent === text;

afterEach(() => vi.restoreAllMocks());

describe("RecurringPage", () => {
  it("shows the monthly total and each charge", async () => {
    renderPage();
    expect(await screen.findByText(figure("$234.32"))).toBeInTheDocument();
    expect(screen.getByText("Amounts in EUR aren't included.")).toBeInTheDocument();
    const charges = screen.getByRole("region", { name: "Charges" });
    const rows = within(charges).getAllByRole("listitem");
    expect(rows.map((r) => within(r).getAllByRole("link")[0].textContent))
      .toEqual(["Rent Co", "Streamly", "Gym"]);
    expect(within(rows[1]).getByRole("link", { name: "Streamly" }))
      .toHaveAttribute("href", "/merchants/Streamly");
    expect(rows[1]).toHaveTextContent("Up $2.00");
    expect(rows[1]).toHaveTextContent("Monthly");
    expect(rows[2]).toHaveTextContent("Every 2 weeks");
    expect(rows[2]).toHaveTextContent("$8.00");
    expect(rows[2]).toHaveTextContent("$17.33");
    expect(rows[2]).toHaveTextContent("Dec 2");
    expect(rows[2]).toHaveTextContent("Checking ••0001, Savings");
  });

  it("sorts by next date", async () => {
    renderPage();
    const charges = await screen.findByRole("region", { name: "Charges" });
    fireEvent.click(screen.getByRole("radio", { name: "Next date" }));
    const rows = within(charges).getAllByRole("listitem");
    expect(rows.map((r) => within(r).getAllByRole("link")[0].textContent))
      .toEqual(["Gym", "Streamly", "Rent Co"]);
    // Income keeps its biggest-first order.
    const income = screen.getByRole("region", { name: "Income" });
    expect(within(income).getAllByRole("listitem").map((r) => within(r).getAllByRole("link")[0].textContent))
      .toEqual(["Employer", "Side gig"]);
  });

  it("wraps long merchant names", async () => {
    renderPage();
    const charges = await screen.findByRole("region", { name: "Charges" });
    expect(within(charges).getByRole("link", { name: "Rent Co" })).toHaveClass("[overflow-wrap:anywhere]");
  });

  it("lists income and stopped charges separately", async () => {
    renderPage();
    const income = await screen.findByRole("region", { name: "Income" });
    expect(within(income).getByText("Employer")).toBeInTheDocument();
    expect(within(income).getByText(/Twice a month/)).toBeInTheDocument();
    const stopped = screen.getByRole("region", { name: "Stopped" });
    expect(within(stopped).getByText("Old Paper")).toBeInTheDocument();
    expect(stopped).toHaveTextContent("Last Sep 1, 2025");
  });

  it("explains empty lists", async () => {
    renderPage({ currency: "USD", other_currencies: [], monthly_out_cents: 0, out: [], income: [], stopped: [] });
    expect(await screen.findByText(/No recurring charges found/)).toBeInTheDocument();
    expect(screen.getByText(/No regular income found/)).toBeInTheDocument();
    expect(screen.getByText(/Nothing has stopped/)).toBeInTheDocument();
  });
});

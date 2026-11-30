import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { Spending } from "@/lib/types";
import { SpendingPage } from "./SpendingPage";

const months = Array.from({ length: 12 }, (_, i) => `20${i < 1 ? "25-12" : `26-${String(i).padStart(2, "0")}`}`);

const data: Spending = {
  currency: "USD", other_currencies: ["EUR"], total_cents: 300000,
  categories: [
    { key: "FOOD_AND_DRINK", total_cents: 126000, share: 0.42, usual_monthly_cents: 35600, vs_usual: 0.18 },
    { key: "TRANSPORTATION", total_cents: 90000, share: 0.3, usual_monthly_cents: 31600, vs_usual: -0.05 },
    { key: "GENERAL_MERCHANDISE", total_cents: 84000, share: 0.28, usual_monthly_cents: null, vs_usual: null },
  ],
  trend: {
    months,
    series: [
      { key: "FOOD_AND_DRINK", cents: months.map(() => 40000) },
      { key: "TRANSPORTATION", cents: months.map(() => 30000) },
      { key: "Everything else", cents: months.map((_, i) => (i === 11 ? 12345 : 1000)) },
    ],
  },
  yoy: {
    month: { current_cents: 150000, last_year_cents: 120000 },
    ytd: { current_cents: 1000000, last_year_cents: 1100000 },
  },
};

function renderPage(url = "/spending", d: Spending = data) {
  const spy = vi.spyOn(apiModule.api, "spending").mockResolvedValue(d);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}><SpendingPage /></MemoryRouter>
    </QueryClientProvider>,
  );
  return spy;
}

afterEach(() => vi.restoreAllMocks());

describe("SpendingPage", () => {
  it("ranks categories with links, shares and vs-usual chips", async () => {
    const spy = renderPage("/spending?period=12m");
    const list = await screen.findByRole("list", { name: "Spending by category" });
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ start: expect.any(String), end: expect.any(String) }));
    expect(within(list).getByRole("link", { name: "Food and drink" }))
      .toHaveAttribute("href", "/spending/FOOD_AND_DRINK?period=12m");
    expect(within(list).getByText("42% of spending")).toBeInTheDocument();
    const up = within(list).getByText("+18% vs usual");
    expect(up).toHaveClass("text-copper");
    const down = within(list).getByText("−5% vs usual");
    expect(down).toHaveClass("text-treasury");
    // No complete month to compare: no chip at all, never "0%".
    const items = within(list).getAllByRole("listitem");
    expect(items[2]).not.toHaveTextContent(/usual|0%/);
    expect(screen.getByText("Amounts in EUR aren't included.")).toBeInTheDocument();
  });

  it("leaves the period out of category links on the default period", async () => {
    renderPage();
    const list = await screen.findByRole("list", { name: "Spending by category" });
    expect(within(list).getByRole("link", { name: "Transportation" }))
      .toHaveAttribute("href", "/spending/TRANSPORTATION");
  });

  it("colours the trend with theme tokens only", async () => {
    const keys = ["A_A", "B_B", "C_C", "D_D", "E_E", "F_F", "Everything else"];
    renderPage("/spending", {
      ...data, trend: { months, series: keys.map((key) => ({ key, cents: months.map(() => 100) })) },
    });
    const panel = await screen.findByRole("region", { name: "Monthly trend" });
    const legend = within(panel).getByRole("list", { name: "Categories in the chart" });
    const colors = within(legend).getAllByRole("listitem")
      .map((li) => (li.querySelector("span[aria-hidden]") as HTMLElement).style.background);
    expect(colors).toEqual([
      "var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)",
      "var(--chart-6)", "var(--chart-7)", "var(--slate)",
    ]);
  });

  it("draws the monthly trend with a legend and a text table", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Monthly trend" });
    expect(within(panel).getByRole("img", { name: /spending by category for the 12 months/i })).toBeInTheDocument();
    const legend = within(panel).getByRole("list", { name: "Categories in the chart" });
    expect(within(legend).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Food and drink", "Transportation", "Everything else"]);
    const table = within(panel).getByRole("table", { name: /spending by month and category/i });
    expect(table.parentElement).toHaveClass("sr-only");
    expect(within(table).getAllByRole("row")).toHaveLength(13);
    expect(within(table).getByRole("columnheader", { name: "Everything else" })).toBeInTheDocument();
    expect(within(table).getByText("$123.45")).toBeInTheDocument();
  });

  it("compares this month and the year so far with last year", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Year over year" });
    expect(within(panel).getByText("$300.00 more than last year")).toBeInTheDocument();
    expect(within(panel).getByText("$1,000.00 less than last year")).toBeInTheDocument();
    expect(within(panel).getByText(/Last year: \$1,200\.00/)).toBeInTheDocument();
  });

  it("shows empty states", async () => {
    renderPage("/spending", {
      ...data, other_currencies: [], total_cents: 0, categories: [],
      trend: { months, series: [] },
      yoy: { month: { current_cents: 0, last_year_cents: 0 }, ytd: { current_cents: 0, last_year_cents: 0 } },
    });
    expect(await screen.findByText("No spending in this period.")).toBeInTheDocument();
    expect(screen.getByText("No spending in the last 12 months.")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });
});

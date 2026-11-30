import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { CategoryDetail } from "@/lib/types";
import { CategoryPage } from "./CategoryPage";

const months = Array.from({ length: 24 }, (_, i) => {
  const d = new Date(2024, 11 + i, 1);
  return { month: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`, cents: 10000 + i };
});

const data: CategoryDetail = {
  category: "FOOD_AND_DRINK", currency: "USD", other_currencies: [],
  months,
  subcategories: [
    { key: "FOOD_AND_DRINK_GROCERIES", total_cents: 60000, count: 12 },
    { key: "FOOD_AND_DRINK_OTHER_FOOD_AND_DRINK", total_cents: 4000, count: 2 },
    { key: "FOOD_AND_DRINK", total_cents: 1000, count: 1 },
  ],
  merchants: [
    { key: "Trader Joe's", total_cents: 40000, count: 8 },
    { key: "Corner Cafe", total_cents: 9000, count: 1 },
  ],
};

function renderPage(url = "/spending/FOOD_AND_DRINK?period=12m", d: CategoryDetail = data) {
  const spy = vi.spyOn(apiModule.api, "spendingCategory").mockResolvedValue(d);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes><Route path="/spending/:category" element={<CategoryPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return spy;
}

afterEach(() => vi.restoreAllMocks());

describe("CategoryPage", () => {
  it("links back to Spending and on to the category's transactions, keeping the period", async () => {
    const spy = renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Food and drink" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Spending" })).toHaveAttribute("href", "/spending?period=12m");
    expect(await screen.findByRole("link", { name: "See transactions" }))
      .toHaveAttribute("href", "/transactions?category=FOOD_AND_DRINK&period=12m");
    expect(spy).toHaveBeenCalledWith("FOOD_AND_DRINK", expect.objectContaining({ start: expect.any(String) }));
  });

  it("shows the period total, the 24-month chart, sub-categories and top merchants", async () => {
    renderPage();
    expect(await screen.findByText((_, el) => el?.tagName === "DD" && el.textContent === "$650.00"))
      .toBeInTheDocument();
    const chart = screen.getByRole("region", { name: "Last 24 months" });
    expect(within(chart).getByRole("img", { name: /food and drink spending by month/i })).toBeInTheDocument();
    expect(within(within(chart).getByRole("table")).getAllByRole("row")).toHaveLength(25);
    expect(within(chart).getByRole("table").parentElement).toHaveClass("sr-only");

    const subs = screen.getByRole("list", { name: "Sub-categories" });
    expect(within(subs).getByText("Groceries")).toBeInTheDocument();
    expect(within(subs).getByText("Other")).toBeInTheDocument();
    expect(within(subs).getByText("No sub-category")).toBeInTheDocument();
    expect(within(subs).getByText("12 transactions")).toBeInTheDocument();

    const shops = screen.getByRole("list", { name: "Top merchants" });
    expect(within(shops).getByRole("link", { name: "Trader Joe's" }))
      .toHaveAttribute("href", "/merchants/Trader%20Joe's");
    expect(within(shops).getByText("$400.00")).toBeInTheDocument();
  });

  it("uses plain links on the default period and shows empty states", async () => {
    renderPage("/spending/TRAVEL", {
      ...data, category: "TRAVEL", subcategories: [], merchants: [],
      months: months.map((m) => ({ ...m, cents: 0 })),
    });
    expect(screen.getByRole("link", { name: "Spending" })).toHaveAttribute("href", "/spending");
    expect(await screen.findByText("No travel spending in this period.")).toBeInTheDocument();
    expect(screen.getByText("No travel spending in the last 24 months.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "See transactions" }))
      .toHaveAttribute("href", "/transactions?category=TRAVEL");
  });
});

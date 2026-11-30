import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { NetWorth, NetWorthPoint } from "@/lib/types";
import { NetWorthPanel, thinRows } from "./NetWorthPanel";

function day(i: number): string {
  const d = new Date(2026, 8, 1 + i);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

const points: NetWorthPoint[] = Array.from({ length: 6 }, (_, i) => ({
  date: day(i),
  cash_minus_debts_cents: 100000 + i * 1000,
  net_worth_cents: i >= 3 ? 500000 + i * 1000 : null,
  estimated: i < 3,
}));

const data: NetWorth = { currency: "USD", other_currencies: ["EUR"], first_snapshot: day(3), points };

function renderPanel(d: NetWorth = data) {
  const spy = vi.spyOn(apiModule.api, "netWorth").mockResolvedValue(d);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><NetWorthPanel /></QueryClientProvider>);
  return spy;
}

const figure = (text: string) => (_: string, el: Element | null) =>
  el?.tagName === "DD" && el.textContent === text;

afterEach(() => vi.restoreAllMocks());

describe("NetWorthPanel", () => {
  it("shows the latest net worth, both series and the estimate captions", async () => {
    const spy = renderPanel();
    const panel = await screen.findByRole("region", { name: "Net worth over time" });
    expect(await within(panel).findByText(figure("$5,050.00"))).toBeInTheDocument();
    expect(within(panel).getByText(figure("$1,050.00"))).toBeInTheDocument();
    expect(spy).toHaveBeenCalledWith("1y");
    expect(within(panel).getByRole("img", { name: /net worth and cash minus debts/i })).toBeInTheDocument();
    expect(within(panel).getByText("Estimated from transactions before Sep 4, 2026"))
      .toBeInTheDocument();
    expect(within(panel).getByText("Investments have no history before Sep 4, 2026"))
      .toBeInTheDocument();
    expect(within(panel).getByText("Amounts in EUR aren't included.")).toBeInTheDocument();

    const table = within(panel).getByRole("table", { name: /net worth by date/i });
    expect(table.parentElement).toHaveClass("sr-only");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(7);
    expect(rows[1]).toHaveTextContent("Sep 1, 2026");
    expect(rows[1]).toHaveTextContent("$1,000.00 (estimated)");
    expect(rows[6]).toHaveTextContent("$5,050.00");
  });

  it("falls back to cash minus debts before the first snapshot", async () => {
    renderPanel({
      ...data, other_currencies: [], first_snapshot: null,
      points: points.map((p) => ({ ...p, net_worth_cents: null, estimated: true })),
    });
    const panel = await screen.findByRole("region", { name: "Net worth over time" });
    expect(await within(panel).findByText(figure("$1,050.00"))).toBeInTheDocument();
    expect(within(panel).getAllByRole("term").map((t) => t.textContent)).toEqual(["Cash minus debts"]);
    expect(within(panel).getByText(/Estimated from transactions\./)).toBeInTheDocument();
  });

  it("changes the range with its own radiogroup", async () => {
    const spy = renderPanel();
    const group = await screen.findByRole("radiogroup", { name: "Range" });
    expect(within(group).getByRole("radio", { name: "1 year" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(group).getByRole("radio", { name: "3 months" }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith("3m"));
    fireEvent.keyDown(within(group).getByRole("radio", { name: "3 months" }), { key: "ArrowLeft" });
    await waitFor(() => expect(spy).toHaveBeenCalledWith("2y"));
  });

  it("says when there is nothing to chart", async () => {
    renderPanel({ currency: "USD", other_currencies: [], first_snapshot: null, points: [] });
    expect(await screen.findByText("No balances or transactions yet.")).toBeInTheDocument();
  });
});

describe("thinRows", () => {
  it("keeps at most the limit, always with the first and last", () => {
    const rows = Array.from({ length: 105 }, (_, i) => i);
    const kept = thinRows(rows, 30);
    expect(kept.length).toBeLessThanOrEqual(30);
    expect(kept[0]).toBe(0);
    expect(kept[kept.length - 1]).toBe(104);
    expect(thinRows([1, 2, 3], 30)).toEqual([1, 2, 3]);
  });
});

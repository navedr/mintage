import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { Alert, Overview, TxnRow } from "@/lib/types";
import { TransactionsPage } from "./TransactionsPage";

const overview: Overview = {
  plaid_env: "sandbox", slots_used: 1, slots_cap: 10, runs: [],
  items: [{ id: 1, institution: "Chase", status: "ok", error_code: null, last_success_at: null,
            account_count: 2, logo: null, brand_color: null, investments: null }],
  accounts: [
    { id: "acc-1", institution: "Chase", name: "Checking", mask: "0001", type: "depository",
      subtype: "checking", hidden: false },
    { id: "acc-h", institution: "Chase", name: "Secret", mask: "9999", type: "depository",
      subtype: "savings", hidden: true },
  ],
};

function txn(i: number, over: Partial<TxnRow> = {}): TxnRow {
  return {
    id: `t${i}`, date: "2026-11-28", amount_cents: 1000, currency: "USD", name: `RAW ${i}`,
    merchant_name: null, category_primary: "FOOD_AND_DRINK", category_detailed: null, pending: false,
    account_id: "acc-1", account_name: "Checking", account_mask: "0001", institution: "Chase", ...over,
  };
}

function Where() {
  const loc = useLocation();
  return <output data-testid="where">{loc.pathname + loc.search}</output>;
}

function alert(i: number, extra: Partial<Alert> = {}): Alert {
  return {
    key: `large:txn-${i}`, kind: "large", date: `2026-11-${String(10 + i).padStart(2, "0")}`,
    merchant: `Shop ${i}`, amount_cents: 12345 + i, currency: "USD", account_id: "acc-1",
    account_name: "Checking", account_mask: "0001", reason: `3.4× your usual at Shop ${i}`,
    dismissed: false, ...extra,
  };
}

function renderPage(url = "/transactions") {
  vi.spyOn(apiModule.api, "overview").mockResolvedValue(overview);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}><TransactionsPage /><Where /></MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.spyOn(apiModule.api, "session").mockResolvedValue({ csrf: "t", role: "owner" });
});

afterEach(() => vi.restoreAllMocks());

describe("TransactionsPage", () => {
  it("renders rows with pending tag, signed amounts and the raw name under a merchant", async () => {
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({
      total: 3,
      rows: [
        txn(1, { amount_cents: 4210, merchant_name: "Starbucks", name: "STARBUCKS #123", pending: true }),
        txn(2, { amount_cents: -100000, name: "Payroll", category_primary: "INCOME" }),
        txn(3, { amount_cents: 4210, merchant_name: "Trader Joe's", name: "Trader Joe's" }),
      ],
    });
    renderPage();
    expect(await screen.findByText("Starbucks")).toBeInTheDocument();
    expect(screen.getByText("STARBUCKS #123")).toBeInTheDocument();
    expect(screen.getByText("Pending")).toBeInTheDocument();
    expect(screen.getByText("+$1,000.00")).toBeInTheDocument();
    expect(screen.getAllByText("−$42.10")).toHaveLength(2);
    expect(screen.getAllByText("Trader Joe's")).toHaveLength(1);
    // The title links to the merchant page by the merchant key (merchant name, else description).
    expect(screen.getByRole("link", { name: "Starbucks" })).toHaveAttribute("href", "/merchants/Starbucks");
    expect(screen.getByRole("link", { name: "Payroll" })).toHaveAttribute("href", "/merchants/Payroll");
    expect(screen.getByText("3 transactions")).toBeInTheDocument();
  });

  it("offers visible accounts only", async () => {
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
    renderPage();
    const select = await screen.findByRole("combobox", { name: "Account" });
    expect(within(select).getByRole("option", { name: "Checking ••0001" })).toBeInTheDocument();
    expect(within(select).queryByRole("option", { name: /Secret/ })).not.toBeInTheDocument();
    expect(within(select).getByRole("option", { name: "All accounts" })).toBeInTheDocument();
  });

  it("loads the next page from the current offset", async () => {
    const spy = vi.spyOn(apiModule.api, "transactions").mockImplementation(async (p) => ({
      total: 61,
      rows: Array.from({ length: p.offset ? 11 : 50 }, (_, i) => txn((p.offset ?? 0) + i)),
    }));
    renderPage();
    const more = await screen.findByRole("button", { name: "Load 11 more" });
    await userEvent.click(more);
    await screen.findByText("61 transactions");
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 50 }));
    expect(screen.queryByRole("button", { name: /load/i })).not.toBeInTheDocument();
  });

  it("keeps spaces typed in the search box across the debounce", async () => {
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
    renderPage();
    const box = await screen.findByRole("searchbox", { name: "Search transactions" });
    vi.useFakeTimers();
    try {
      fireEvent.change(box, { target: { value: "whole " } });
      await act(async () => { vi.advanceTimersByTime(400); });
      fireEvent.change(box, { target: { value: (box as HTMLInputElement).value + "foods" } });
      expect(box).toHaveValue("whole foods");
    } finally {
      vi.useRealTimers();
    }
  });

  it("treats an unknown account id as all accounts", async () => {
    const spy = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
    renderPage("/transactions?account=acc-h");
    await screen.findByText("1 transaction");
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ account_id: "" }));
  });

  it("says there are no transactions, not no banks, when accounts exist", async () => {
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage();
    expect(await screen.findByText("No transactions in this period.")).toBeInTheDocument();
  });

  it("explains an empty search and lets you clear it", async () => {
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage("/transactions?q=zzz");
    expect(await screen.findByText("Nothing matches “zzz”.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clear search" })).toBeInTheDocument();
  });

  it("filters by an exact merchant from the URL and lets you remove the filter", async () => {
    const spy = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
    renderPage("/transactions?merchant=Trader%20Joe's");
    const chip = await screen.findByRole("group", { name: "Filters" });
    expect(within(chip).getByText("Trader Joe's")).toBeInTheDocument();
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ merchant: "Trader Joe's" }));
    await userEvent.click(within(chip).getByRole("button", { name: "Remove merchant filter: Trader Joe's" }));
    expect(screen.queryByRole("group", { name: "Filters" })).not.toBeInTheDocument();
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ merchant: "" }));
  });

  it("opens one transaction from a notification link", async () => {
    const list = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage("/transactions?account=acc-1&txn=flight");
    await waitFor(() => expect(list).toHaveBeenCalledWith(expect.objectContaining({ txn: "flight" })));
    await userEvent.click(await screen.findByRole("button", { name: "Remove transaction filter: One transaction" }));
    expect(screen.getByTestId("where")).not.toHaveTextContent("txn=");
  });

  it("filters by a category from the URL, labelled in plain words", async () => {
    const spy = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
    renderPage("/transactions?category=FOOD_AND_DRINK&period=12m");
    const chip = await screen.findByRole("group", { name: "Filters" });
    expect(within(chip).getByText("Food and drink")).toBeInTheDocument();
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ category: "FOOD_AND_DRINK" }));
    expect(within(chip).getByRole("button", { name: "Remove category filter: Food and drink" }))
      .toBeInTheDocument();
  });

  it("ignores a category that isn't a category code", async () => {
    const spy = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
    renderPage("/transactions?category=food");
    await screen.findByText("1 transaction");
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ category: "" }));
    expect(screen.queryByRole("group", { name: "Filters" })).not.toBeInTheDocument();
  });

  it("says nothing matches the filter when a filtered list is empty", async () => {
    vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage("/transactions?merchant=Gone");
    expect(await screen.findByText("No transactions from this merchant in this period.")).toBeInTheDocument();
  });

  describe("with ?alerts=1", () => {
    it("lists every current alert above the transactions, with Looks fine", async () => {
      vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 1, rows: [txn(1)] });
      const list = vi.spyOn(apiModule.api, "alerts")
        .mockResolvedValue({ items: Array.from({ length: 7 }, (_, i) => alert(i)), dismissed_count: 0 });
      renderPage("/transactions?alerts=1&period=12m");
      const section = await screen.findByRole("region", { name: "Worth a look" });
      const items = await within(section).findAllByRole("listitem");
      expect(items).toHaveLength(7);
      expect(items[6]).toHaveTextContent("3.4× your usual at Shop 6");
      expect(await within(items[0]).findByRole("button", { name: /Looks fine.*Shop 0/ })).toBeInTheDocument();
      expect(list).toHaveBeenCalledTimes(1);
      // The section comes before the transaction list.
      const txnRow = await screen.findByText("RAW 1");
      expect(section.compareDocumentPosition(txnRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("dismisses an alert from the list", async () => {
      vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
      const list = vi.spyOn(apiModule.api, "alerts")
        .mockResolvedValue({ items: [alert(0), alert(1)], dismissed_count: 0 });
      const dismiss = vi.spyOn(apiModule.api, "dismissAlert").mockResolvedValue({ ok: true });
      renderPage("/transactions?alerts=1");
      const button = await screen.findByRole("button", { name: /Looks fine.*Shop 0/ });
      list.mockResolvedValue({ items: [alert(1)], dismissed_count: 1 });
      fireEvent.click(button);
      await waitFor(() => expect(screen.queryByText("Shop 0")).not.toBeInTheDocument());
      expect(dismiss).toHaveBeenCalledWith("large:txn-0");
      expect(screen.getByText("Shop 1")).toBeInTheDocument();
    });

    it("hides the list with a link that keeps the other filters", async () => {
      vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
      vi.spyOn(apiModule.api, "alerts").mockResolvedValue({ items: [alert(0)], dismissed_count: 0 });
      renderPage("/transactions?alerts=1&period=12m");
      const hide = await screen.findByRole("link", { name: "Hide this list" });
      expect(hide).toHaveAttribute("href", "/transactions?period=12m");
      fireEvent.click(hide);
      await waitFor(() =>
        expect(screen.queryByRole("region", { name: "Worth a look" })).not.toBeInTheDocument());
      expect(screen.getByTestId("where")).toHaveTextContent("/transactions?period=12m");
    });

    it("says when nothing is unusual", async () => {
      vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
      vi.spyOn(apiModule.api, "alerts").mockResolvedValue({ items: [], dismissed_count: 3 });
      renderPage("/transactions?alerts=1");
      expect(await screen.findByText("Nothing unusual in the last 30 days.")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Hide this list" })).toHaveAttribute("href", "/transactions");
    });

    it("doesn't fetch alerts without the flag", async () => {
      vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
      const list = vi.spyOn(apiModule.api, "alerts").mockResolvedValue({ items: [], dismissed_count: 0 });
      renderPage("/transactions");
      await screen.findByText("No transactions in this period.");
      expect(list).not.toHaveBeenCalled();
      expect(screen.queryByRole("region", { name: "Worth a look" })).not.toBeInTheDocument();
    });
  });
});

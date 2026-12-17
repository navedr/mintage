import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { Alert, Alerts } from "@/lib/types";
import { WorthALookPanel } from "./WorthALookPanel";

function alert(i: number, extra: Partial<Alert> = {}): Alert {
  return {
    key: `large:txn-${i}`, kind: "large", date: `2026-11-${String(10 + i).padStart(2, "0")}`,
    merchant: `Shop ${i}`, amount_cents: 12345 + i, currency: "USD", account_id: "acc-1",
    account_name: "Checking", account_mask: "0001", reason: `3.4× your usual at Shop ${i}`,
    dismissed: false, ...extra,
  };
}

function renderPanel(data: Alerts) {
  const list = vi.spyOn(apiModule.api, "alerts").mockResolvedValue(data);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><WorthALookPanel /></MemoryRouter>
    </QueryClientProvider>,
  );
  return list;
}

beforeEach(() => {
  vi.spyOn(apiModule.api, "session").mockResolvedValue({ csrf: "t", role: "owner" });
});

afterEach(() => vi.restoreAllMocks());

describe("WorthALookPanel", () => {
  it("gives a viewer no way to dismiss an alert", async () => {
    vi.spyOn(apiModule.api, "session").mockResolvedValue({ csrf: "t", role: "viewer" });
    renderPanel({ items: [alert(0)], dismissed_count: 0 });
    expect(await screen.findByRole("link", { name: "Shop 0" })).toBeInTheDocument();
    await waitFor(() => expect(apiModule.api.session).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /Looks fine/ })).not.toBeInTheDocument();
  });

  it("lists up to five alerts with a link to all of them", async () => {
    renderPanel({ items: Array.from({ length: 7 }, (_, i) => alert(i)), dismissed_count: 0 });
    const panel = await screen.findByRole("region", { name: "Worth a look" });
    const items = await within(panel).findAllByRole("listitem");
    expect(items).toHaveLength(5);
    const first = items[0];
    expect(within(first).getByRole("link", { name: "Shop 0" })).toHaveAttribute("href", "/merchants/Shop%200");
    expect(first).toHaveTextContent("Nov 10");
    expect(first).toHaveTextContent("$123.45");
    expect(first).toHaveTextContent("Checking ••0001");
    expect(first).toHaveTextContent("3.4× your usual at Shop 0");
    expect(within(first).getByRole("link", { name: "Shop 0" })).toHaveClass("[overflow-wrap:anywhere]");
    expect(within(first).getByText("3.4× your usual at Shop 0")).toHaveClass("[overflow-wrap:anywhere]");
    expect(within(panel).getByRole("link", { name: "See all" }))
      .toHaveAttribute("href", "/transactions?alerts=1");
  });

  it("removes an alert at once when it looks fine and refreshes the list", async () => {
    const list = renderPanel({ items: [alert(0), alert(1)], dismissed_count: 0 });
    const dismiss = vi.spyOn(apiModule.api, "dismissAlert").mockResolvedValue({ ok: true });
    const button = await screen.findByRole("button", { name: /Looks fine.*Shop 0/ });
    list.mockResolvedValue({ items: [alert(1)], dismissed_count: 1 });
    fireEvent.click(button);
    await waitFor(() => expect(screen.queryByText("Shop 0")).not.toBeInTheDocument());
    expect(dismiss).toHaveBeenCalledWith("large:txn-0");
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(screen.getByText("Shop 1")).toBeInTheDocument();
  });

  it("puts the alert back and says so when dismissing fails", async () => {
    renderPanel({ items: [alert(0)], dismissed_count: 0 });
    const err = vi.spyOn(toast, "error").mockImplementation(() => "");
    vi.spyOn(apiModule.api, "dismissAlert").mockRejectedValue(new Error("boom"));
    fireEvent.click(await screen.findByRole("button", { name: /Looks fine.*Shop 0/ }));
    await waitFor(() => expect(err).toHaveBeenCalled());
    expect(await screen.findByText("Shop 0")).toBeInTheDocument();
  });

  it("has a quiet empty state", async () => {
    renderPanel({ items: [], dismissed_count: 2 });
    expect(await screen.findByText("Nothing unusual in the last 30 days.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /See all/ })).not.toBeInTheDocument();
  });
});

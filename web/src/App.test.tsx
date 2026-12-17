import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import { AppRoutes } from "./App";

function renderAt(url: string) {
  // Pages that fetch stay loading: these tests only check routing and the page title.
  vi.spyOn(apiModule.api, "recurring").mockReturnValue(new Promise(() => {}));
  vi.spyOn(apiModule.api, "spending").mockReturnValue(new Promise(() => {}));
  vi.spyOn(apiModule.api, "spendingCategory").mockReturnValue(new Promise(() => {}));
  vi.spyOn(apiModule.api, "merchant").mockReturnValue(new Promise(() => {}));
  vi.spyOn(apiModule.api, "investments").mockReturnValue(new Promise(() => {}));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}><AppRoutes /></MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe("insights routes", () => {
  it.each([
    ["/spending", "Spending"],
    ["/recurring", "Recurring"],
    ["/investments", "Investments"],
    ["/spending/FOOD_AND_DRINK", "Food and drink"],
    ["/merchants/Trader%20Joe's%20%2F%20Caf%C3%A9%20%232", "Trader Joe's / Café #2"],
  ])("%s renders its page inside the layout", async (url, title) => {
    renderAt(url);
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
  });
});

describe("settings routes", () => {
  const signedInAs = (role: "owner" | "viewer") => {
    vi.spyOn(apiModule.api, "session").mockResolvedValue({ csrf: "t", role });
    vi.spyOn(apiModule.api, "overview").mockReturnValue(new Promise(() => {}));
    vi.spyOn(apiModule.api, "dashboard").mockReturnValue(new Promise(() => {}));
    vi.spyOn(apiModule.api, "emailAccounts").mockResolvedValue({ enabled: false, accounts: [] });
  };

  it("sends a viewer to the Overview without loading the settings page", async () => {
    signedInAs("viewer");
    renderAt("/settings/email");
    expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    expect(apiModule.api.emailAccounts).not.toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: "spending rules" })).not.toBeInTheDocument();
    expect(screen.getByText(/follow your spending rules/)).toBeInTheDocument();
  });

  it("opens for the owner", async () => {
    signedInAs("owner");
    renderAt("/settings/email");
    expect(await screen.findByRole("heading", { level: 1, name: "Email" })).toBeInTheDocument();
  });
});

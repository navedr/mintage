import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { Overview } from "@/lib/types";
import { BanksPage } from "./BanksPage";

vi.mock("@/components/PlaidLinkButton", () => ({
  PlaidLinkButton: (p: { label: string; disabled?: boolean }) => (
    <button disabled={p.disabled}>{p.label}</button>
  ),
}));

const base: Overview = {
  plaid_env: "sandbox", slots_used: 3, slots_cap: 10,
  items: [{ id: 1, institution: "Chase", status: "login_required",
            error_code: "ITEM_LOGIN_REQUIRED", last_success_at: null, account_count: 2,
            logo: null, brand_color: "#117ACA", investments: null }],
  accounts: [], runs: [],
};

function renderWith(overview: Overview) {
  vi.spyOn(apiModule.api, "overview").mockResolvedValue(overview);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <BanksPage />
    </QueryClientProvider>,
  );
}

describe("BanksPage", () => {
  it("shows slots and flags broken connections", async () => {
    renderWith(base);
    expect(await screen.findByText("Chase")).toBeInTheDocument();
    expect(screen.getByText(/3 of 10 plaid connections used/i)).toBeInTheDocument();
    expect(screen.getByText(/login required/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /fix connection/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /add bank/i })).toBeEnabled();
  });

  it("marks banks with investments", async () => {
    renderWith({ ...base, items: [{ ...base.items[0], status: "ok", error_code: null,
                                    investments: "yes" }] });
    expect(await screen.findByText("Investments")).toBeInTheDocument();
  });

  it("shows no investments pill when unknown or no", async () => {
    renderWith({ ...base, items: [{ ...base.items[0], investments: "no" }] });
    await screen.findByText("Chase");
    expect(screen.queryByText("Investments")).not.toBeInTheDocument();
  });

  it("disables Add bank at the cap", async () => {
    renderWith({ ...base, slots_used: 10 });
    expect(await screen.findByRole("button", { name: /add bank/i })).toBeDisabled();
    expect(screen.getByText(/limit reached/i)).toBeInTheDocument();
  });
});

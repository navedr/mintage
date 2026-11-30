import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import type { SettingsPayload } from "@/lib/types";
import { SettingsPage } from "./SettingsPage";

const settings: SettingsPayload = {
  categories: [
    { primary: "FOOD_AND_DRINK", detailed: "FOOD_AND_DRINK_GROCERIES", count: 12,
      example: "Whole Foods", spending: true, income: false,
      default_spending: true, default_income: false },
    { primary: "TRANSFER_OUT", detailed: "TRANSFER_OUT_ACCOUNT_TRANSFER", count: 2,
      example: "ZELLE TO JOHN", spending: false, income: false,
      default_spending: false, default_income: false },
  ],
  net_refunds: false,
  never_count: ["SAVINGS"],
  always_count: [],
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(apiModule.api, "settings").mockResolvedValue(settings);
  });

  it("shows categories with examples and saves edits", async () => {
    const save = vi.spyOn(apiModule.api, "saveSettings").mockResolvedValue(settings);
    renderPage();

    expect(await screen.findByText("TRANSFER_OUT_ACCOUNT_TRANSFER")).toBeInTheDocument();
    expect(screen.getByText("ZELLE TO JOHN")).toBeInTheDocument();
    expect(screen.getByLabelText("TRANSFER_OUT_ACCOUNT_TRANSFER counts as spending")).not.toBeChecked();

    await userEvent.click(screen.getByLabelText("TRANSFER_OUT_ACCOUNT_TRANSFER counts as spending"));
    await userEvent.click(screen.getByLabelText(/refunds reduce spending/i));
    await userEvent.type(screen.getByLabelText(/always count/i), "VENMO");
    await userEvent.click(screen.getByRole("button", { name: /save rules/i }));

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    const body = save.mock.calls[0][0];
    expect(body.net_refunds).toBe(true);
    expect(body.always_count).toEqual(["VENMO"]);
    expect(body.never_count).toEqual(["SAVINGS"]);
    expect(body.categories).toContainEqual({
      primary: "TRANSFER_OUT", detailed: "TRANSFER_OUT_ACCOUNT_TRANSFER",
      spending: true, income: false,
    });
  });

  it("shows server validation errors", async () => {
    vi.spyOn(apiModule.api, "saveSettings").mockRejectedValue(
      new apiModule.ApiError(400, "never_count entries must be at most 100 characters"),
    );
    renderPage();
    await screen.findByText("TRANSFER_OUT_ACCOUNT_TRANSFER");
    await userEvent.click(screen.getByRole("button", { name: /save rules/i }));
    expect(await screen.findByText(/at most 100 characters/)).toBeInTheDocument();
  });
});

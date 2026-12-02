import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import { goTo } from "@/lib/navigate";
import type { EmailAccounts } from "@/lib/types";
import { EmailPage } from "./EmailPage";

// jsdom won't let tests replace window.location, so the page navigates through goTo.
vi.mock("@/lib/navigate", () => ({ goTo: vi.fn() }));

const two: EmailAccounts = {
  enabled: true,
  accounts: [
    { id: 1, address: "me@example.com", status: "ok", error_code: null, hidden: false,
      created_at: "2026-12-02T00:00:00+00:00" },
    { id: 2, address: "work@example.com", status: "needs_reconnect", error_code: "invalid_grant",
      hidden: true, created_at: "2026-12-02T00:00:00+00:00" },
  ],
};

function renderWith(data: EmailAccounts, url = "/settings/email") {
  vi.spyOn(apiModule.api, "emailAccounts").mockResolvedValue(data);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <EmailPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe("EmailPage", () => {
  it("explains setup when email is off", async () => {
    renderWith({ enabled: false, accounts: [] });
    expect(await screen.findByText(/GOOGLE_CLIENT_ID/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect Gmail" })).toBeNull();
  });

  it("lists accounts with status and visibility", async () => {
    renderWith(two);
    expect(await screen.findByText("me@example.com")).toBeInTheDocument();
    expect(screen.getByText("Needs reconnecting")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "work@example.com visible to Claude" }))
      .not.toBeChecked();
  });

  it("connect sends the browser to Google", async () => {
    renderWith(two);
    vi.spyOn(apiModule.api, "connectEmail").mockResolvedValue({ url: "https://accounts.google.com/x" });
    await userEvent.click(await screen.findByRole("button", { name: "Connect Gmail" }));
    await waitFor(() => expect(goTo).toHaveBeenCalledWith("https://accounts.google.com/x"));
  });

  it("hides and removes", async () => {
    renderWith(two);
    const hide = vi.spyOn(apiModule.api, "setEmailHidden").mockResolvedValue({ ok: true });
    const remove = vi.spyOn(apiModule.api, "removeEmail").mockResolvedValue({ ok: true });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await userEvent.click(await screen.findByRole("switch", { name: "me@example.com visible to Claude" }));
    expect(hide).toHaveBeenCalledWith(1, true);
    await userEvent.click(screen.getAllByRole("button", { name: "Remove" })[0]);
    expect(remove).toHaveBeenCalledWith(1);
  });
});

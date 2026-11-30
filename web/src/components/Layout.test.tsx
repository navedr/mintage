import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";
import { Layout } from "./Layout";
import { SettingsLayout } from "./SettingsLayout";

function renderAt(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="dashboard" element={<p>overview body</p>} />
          <Route path="settings" element={<SettingsLayout />}>
            <Route path="rules" element={<p>rules body</p>} />
          </Route>
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe("Layout", () => {
  it("shows Overview, Transactions and the settings pages under a heading", () => {
    renderAt("/dashboard");
    const side = screen.getByRole("navigation", { name: "Sidebar" });
    expect(within(side).getByRole("link", { name: "Overview" })).toHaveAttribute("href", "/dashboard");
    expect(within(side).getByRole("link", { name: "Transactions" })).toHaveAttribute("href", "/transactions");
    expect(within(side).getByText("Settings", { selector: "p" })).toBeInTheDocument();
    expect(within(side).getByRole("list", { name: "Settings" })).toBeInTheDocument();
    expect(within(side).queryByRole("heading")).not.toBeInTheDocument();
    for (const [name, href] of [
      ["Banks", "/settings/banks"], ["Accounts", "/settings/accounts"],
      ["Sync history", "/settings/history"], ["Spending rules", "/settings/rules"],
    ]) {
      expect(within(side).getByRole("link", { name })).toHaveAttribute("href", href);
    }
    expect(screen.queryByText(/coming later/i)).not.toBeInTheDocument();
  });

  it("phone tabs mark Settings active on any settings page and show the sub-menu", () => {
    renderAt("/settings/rules");
    const main = screen.getByRole("navigation", { name: "Main" });
    expect(within(main).getAllByRole("link")).toHaveLength(3);
    expect(within(main).getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
    const sub = screen.getByRole("navigation", { name: "Settings" });
    expect(within(sub).getByRole("link", { name: "Spending rules" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("rules body")).toBeInTheDocument();
  });
});

import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { AppRoutes } from "./App";

function renderAt(url: string) {
  render(<MemoryRouter initialEntries={[url]}><AppRoutes /></MemoryRouter>);
}

describe("insights routes", () => {
  it.each([
    ["/spending", "Spending"],
    ["/recurring", "Recurring"],
    ["/investments", "Investments"],
    ["/spending/FOOD_AND_DRINK", "Food and drink"],
    ["/merchants/Trader%20Joe's%20%2F%20Caf%C3%A9%20%232", "Trader Joe's / Café #2"],
  ])("%s renders its page inside the layout", (url, title) => {
    renderAt(url);
    expect(screen.getByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
  });
});

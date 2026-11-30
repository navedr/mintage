import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { MerchantLink } from "./MerchantLink";

describe("MerchantLink", () => {
  it("links to the merchant page with the name URL-encoded", () => {
    render(
      <MemoryRouter basename="/admin" initialEntries={["/admin/dashboard"]}>
        <MerchantLink name="Trader Joe's / Café #2" className="extra" />
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: "Trader Joe's / Café #2" });
    expect(link).toHaveAttribute("href", "/admin/merchants/Trader%20Joe's%20%2F%20Caf%C3%A9%20%232");
    expect(link).toHaveClass("extra");
  });
});

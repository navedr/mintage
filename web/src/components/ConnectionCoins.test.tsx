import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Item } from "@/lib/types";
import { ConnectionCoins } from "./ConnectionCoins";

const item = (id: number, institution: string, logo: string | null): Item => ({
  id, institution, logo, brand_color: "#117ACA", status: "ok", error_code: null,
  last_success_at: null, account_count: 1, investments: null,
});

describe("ConnectionCoins", () => {
  it("renders logos, initials, spent and blank coins", () => {
    render(<ConnectionCoins cap={10} used={4}
      items={[item(1, "Bank of America", "data:image/png;base64,AAA"), item(2, "Wells Fargo", null)]} />);
    expect(screen.getByRole("img", { name: "Bank of America" })).toHaveAttribute("src", "data:image/png;base64,AAA");
    expect(screen.getByLabelText("Wells Fargo")).toHaveTextContent("WF");
    expect(screen.getAllByLabelText("Connection used by a removed bank")).toHaveLength(2);
    expect(screen.getAllByLabelText("Unused connection")).toHaveLength(6);
  });
});

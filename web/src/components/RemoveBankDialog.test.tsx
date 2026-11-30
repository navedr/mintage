import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { RemoveBankDialog } from "./RemoveBankDialog";

describe("RemoveBankDialog", () => {
  it("enables Remove only after the exact institution name is typed", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<RemoveBankDialog institution="Chase" onConfirm={onConfirm} />);
    await userEvent.click(screen.getByRole("button", { name: /remove/i }));

    const confirm = screen.getByRole("button", { name: /remove bank/i });
    expect(confirm).toBeDisabled();
    expect(screen.getByText(/does not free/i)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText(/type chase/i), "chase");
    expect(confirm).toBeDisabled();
    await userEvent.clear(screen.getByLabelText(/type chase/i));
    await userEvent.type(screen.getByLabelText(/type chase/i), "Chase");
    expect(confirm).toBeEnabled();

    await userEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledWith("Chase");
  });
});

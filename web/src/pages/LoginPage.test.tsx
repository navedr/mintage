import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LoginPage, loginNote } from "./LoginPage";

function renderAt(url: string, sessionOk = false) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: sessionOk, status: sessionOk ? 200 : 401 }));
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/dashboard" element={<p>Overview page</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("LoginPage", () => {
  it("offers GitHub sign-in and says who can sign in", async () => {
    renderAt("/login");
    const link = screen.getByRole("link", { name: /sign in with github/i });
    expect(link).toHaveAttribute("href", "/admin/login/github");
    expect(screen.getByText(/only the owner's github account/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith("/admin/api/session", expect.anything()));
  });

  it("shows errors as alerts", () => {
    renderAt("/login?error=not_allowed");
    expect(screen.getByRole("alert")).toHaveTextContent(/can't use this mintage/i);
  });

  it("forwards a signed-in visitor to the Overview", async () => {
    renderAt("/login", true);
    expect(await screen.findByText("Overview page")).toBeInTheDocument();
  });
});

describe("loginNote", () => {
  const note = (q: string) => loginNote(new URLSearchParams(q))?.text ?? null;
  it("maps each reason to one sentence", () => {
    expect(note("")).toBeNull();
    expect(note("signed_out=1")).toBe("You're signed out.");
    expect(note("expired=1")).toMatch(/timed out/);
    expect(note("error=cancelled")).toMatch(/cancelled/);
    expect(note("error=failed")).toMatch(/didn't finish/);
    expect(note("error=whatever")).toBeNull();
  });

  function stubStandalone(on: boolean) {
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({
      matches: on, addEventListener() {}, removeEventListener() {},
    }));
  }

  it("offers Remember this device, ticked, only in the installed app", async () => {
    stubStandalone(true);
    renderAt("/login");
    const box = screen.getByRole("checkbox", { name: "Remember this device" });
    const link = screen.getByRole("link", { name: /sign in with github/i });
    expect(box).toBeChecked();
    expect(link).toHaveAttribute("href", "/admin/login/github?remember=1");
    await userEvent.click(box);
    expect(link).toHaveAttribute("href", "/admin/login/github");
  });

  it("doesn't offer it in a browser tab", () => {
    stubStandalone(false);
    renderAt("/login");
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByRole("link", { name: /sign in with github/i }))
      .toHaveAttribute("href", "/admin/login/github");
  });

  it("stores the Remember choice for the app to use after sign-in", async () => {
    localStorage.clear();
    stubStandalone(true);
    renderAt("/login");
    await waitFor(() => expect(localStorage.getItem("mintage.remember")).toBe("1"));
    await userEvent.click(screen.getByRole("checkbox", { name: "Remember this device" }));
    expect(localStorage.getItem("mintage.remember")).toBe("0");
    await userEvent.click(screen.getByRole("checkbox", { name: "Remember this device" }));
    expect(localStorage.getItem("mintage.remember")).toBe("1");
  });
});

import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LoginPage, loginNote } from "./LoginPage";

function renderAt(url: string, sessionOk = false, ways = { github: true, google: false }) {
  vi.stubGlobal("fetch", vi.fn((path: string) => Promise.resolve(
    path === "/admin/api/sign-in" ? { ok: true, status: 200, json: async () => ways }
      : { ok: sessionOk, status: sessionOk ? 200 : 401 })));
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
    const link = await screen.findByRole("link", { name: /sign in with github/i });
    expect(link).toHaveAttribute("href", "/admin/login/github");
    expect(screen.getByText(/only the owner's github account/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith("/admin/api/session", expect.anything()));
  });

  it("offers Google only when the server allows viewers", async () => {
    const { unmount } = renderAt("/login");
    expect(await screen.findByRole("link", { name: /github/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /google/i })).toBeNull();
    unmount();
    renderAt("/login", false, { github: true, google: true });
    expect(await screen.findByRole("link", { name: /sign in with google/i }))
      .toHaveAttribute("href", "/admin/login/google");
    expect(screen.getByText(/view-only access/)).toBeInTheDocument();
  });

  it("shows only Google once the owner uses it too", async () => {
    renderAt("/login", false, { github: false, google: true });
    expect(await screen.findByRole("link", { name: /sign in with google/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /github/i })).toBeNull();
    expect(screen.getByText(/only google accounts the owner has allowed/i)).toBeInTheDocument();
  });

  it("falls back to GitHub when the server can't say", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    render(<MemoryRouter initialEntries={["/login"]}><LoginPage /></MemoryRouter>);
    expect(await screen.findByRole("link", { name: /sign in with github/i })).toBeInTheDocument();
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

  it("never offers to remember the device, even in the installed app", async () => {
    stubStandalone(true);
    renderAt("/login");
    expect(await screen.findByRole("link", { name: /sign in with github/i }))
      .toHaveAttribute("href", "/admin/login/github");
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});

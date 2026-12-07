import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api";
import { Layout, PageHeader } from "./Layout";

function Broken(): never {
  throw new TypeError("Failed to fetch dynamically imported module");
}

let client = new QueryClient();

function renderAt(url: string) {
  client = new QueryClient();
  render(
    <QueryClientProvider client={client}><MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="dashboard" element={<p>overview body</p>} />
          <Route path="spending" element={<p>spending body</p>} />
          <Route path="broken" element={<Broken />} />
          <Route path="settings">
            <Route path="rules" element={<p>rules body</p>} />
          </Route>
        </Route>
      </Routes>
    </MemoryRouter></QueryClientProvider>,
  );
}

const MAIN = [
  ["Overview", "/dashboard"], ["Spending", "/spending"], ["Recurring", "/recurring"],
  ["Investments", "/investments"], ["Transactions", "/transactions"],
];
const SETTINGS = [
  ["Banks", "/settings/banks"], ["Accounts", "/settings/accounts"],
  ["Email", "/settings/email"],
  ["Notifications", "/settings/notifications"],
  ["Sync history", "/settings/history"], ["Spending rules", "/settings/rules"],
];

function linkPairs(container: HTMLElement) {
  return within(container).getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")]);
}

describe("Layout sidebar", () => {
  it("lists the pages in order, then the settings pages under a plain heading", () => {
    renderAt("/dashboard");
    const side = screen.getByRole("navigation", { name: "Sidebar" });
    expect(linkPairs(side)).toEqual([...MAIN, ...SETTINGS]);
    expect(within(side).getByText("Settings", { selector: "p" })).toBeInTheDocument();
    expect(within(side).getByRole("list", { name: "Settings" })).toBeInTheDocument();
    expect(within(side).queryByRole("heading")).not.toBeInTheDocument();
  });

  it("has no phone tab strip or settings sub-menu any more", () => {
    renderAt("/settings/rules");
    expect(screen.queryByRole("navigation", { name: "Main" })).not.toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Settings" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Appearance" })).not.toBeInTheDocument();
    expect(screen.getByText("rules body")).toBeInTheDocument();
  });
});

describe("Layout phone drawer", () => {
  it("opens from the Menu button with every page, the appearance switch and Log out", async () => {
    renderAt("/dashboard");
    const menu = screen.getByRole("button", { name: "Menu" });
    expect(menu).toHaveAttribute("aria-expanded", "false");
    expect(menu).toHaveAttribute("aria-controls");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await userEvent.click(menu);
    const drawer = screen.getByRole("dialog", { name: "Menu" });
    expect(menu).toHaveAttribute("aria-expanded", "true");
    expect(menu.getAttribute("aria-controls")).toBe(drawer.id);
    expect(linkPairs(drawer)).toEqual([...MAIN, ...SETTINGS]);
    expect(within(drawer).getByRole("list", { name: "Settings" })).toBeInTheDocument();
    expect(within(drawer).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
    expect(within(drawer).getByRole("radiogroup", { name: "Appearance" })).toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: "Log out" })).toBeInTheDocument();
  });

  it("fills the screen height, scrolls only its links and pins the footer", async () => {
    renderAt("/dashboard");
    await userEvent.click(screen.getByRole("button", { name: "Menu" }));
    const drawer = screen.getByRole("dialog", { name: "Menu" });
    expect(drawer).toHaveClass("fixed", "inset-y-0", "h-dvh", "overflow-hidden");
    expect(within(drawer).getByRole("navigation", { name: "Menu" }))
      .toHaveClass("flex-1", "min-h-0", "overflow-y-auto");
    const footer = within(drawer).getByRole("button", { name: "Log out" }).parentElement!;
    expect(footer).toHaveClass("shrink-0");
  });

  it("titles wrap long unbroken words instead of widening the page", () => {
    render(<MemoryRouter><PageHeader title="AVERYLONGMERCHANTNAMEWITHOUTSPACES" /></MemoryRouter>);
    expect(screen.getByRole("heading", { level: 1 })).toHaveClass("[overflow-wrap:anywhere]");
  });

  it("closes on Escape and returns focus to the Menu button", async () => {
    renderAt("/dashboard");
    const menu = screen.getByRole("button", { name: "Menu" });
    await userEvent.click(menu);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(menu).toHaveFocus();
    expect(menu).toHaveAttribute("aria-expanded", "false");
  });

  it("closes with its close button", async () => {
    renderAt("/dashboard");
    const menu = screen.getByRole("button", { name: "Menu" });
    await userEvent.click(menu);
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close menu" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(menu).toHaveFocus();
  });

  it("closes when a link is followed and shows the new page", async () => {
    renderAt("/dashboard");
    await userEvent.click(screen.getByRole("button", { name: "Menu" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("link", { name: "Spending" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByText("spending body")).toBeInTheDocument();
  });

  it("closes when the link for the current page is clicked", async () => {
    renderAt("/dashboard");
    await userEvent.click(screen.getByRole("button", { name: "Menu" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("link", { name: "Overview" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("Layout reload boundary", () => {
  it("offers a reload instead of a blank app when a page fails to load", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined); // React reports the throw
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    try {
      renderAt("/broken");
      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent("Mintage was updated.");
      expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
      await userEvent.click(within(alert).getByRole("button", { name: "Reload" }));
      expect(reload).toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
      vi.restoreAllMocks();
    }
  });

  it("clears the error when another page is opened", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      renderAt("/broken");
      expect(screen.getByRole("alert")).toBeInTheDocument();
      await userEvent.click(screen.getAllByRole("link", { name: "Spending" })[0]);
      expect(screen.getByText("spending body")).toBeInTheDocument();
      expect(screen.queryByRole("alert")).toBeNull();
    } finally {
      vi.restoreAllMocks();
    }
  });
});

describe("Layout remembered-session upgrade", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  function setup(opts: { standalone: boolean; pref?: string; remembered: boolean }) {
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({
      matches: opts.standalone, addEventListener() {}, removeEventListener() {},
    }));
    if (opts.pref !== undefined) localStorage.setItem("mintage.remember", opts.pref);
    const session = vi.spyOn(api, "session")
      .mockResolvedValue({ csrf: "c", remembered: opts.remembered });
    const remember = vi.spyOn(api, "rememberSession").mockResolvedValue({ remembered: true });
    renderAt("/dashboard");
    return { session, remember };
  }

  it("upgrades in the installed app when remembered is false and the choice isn't 0", async () => {
    const invalidate = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    const { remember } = setup({ standalone: true, pref: "1", remembered: false });
    await waitFor(() => expect(remember).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(invalidate.mock.calls.map((c) => c[0]?.queryKey))
      .toEqual([["notifications"], ["devices"]]));
  });

  it("upgrades when no choice was stored", async () => {
    const { remember } = setup({ standalone: true, remembered: false });
    await waitFor(() => expect(remember).toHaveBeenCalledTimes(1));
  });

  it("does nothing in a browser tab", async () => {
    const { session, remember } = setup({ standalone: false, pref: "1", remembered: false });
    await new Promise((r) => setTimeout(r, 20));
    expect(session).not.toHaveBeenCalled();
    expect(remember).not.toHaveBeenCalled();
  });

  it("does nothing when the choice is 0", async () => {
    const { session, remember } = setup({ standalone: true, pref: "0", remembered: false });
    await new Promise((r) => setTimeout(r, 20));
    expect(session).not.toHaveBeenCalled();
    expect(remember).not.toHaveBeenCalled();
  });

  it("does nothing when the session is already remembered", async () => {
    const { session, remember } = setup({ standalone: true, pref: "1", remembered: true });
    await waitFor(() => expect(session).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(remember).not.toHaveBeenCalled();
  });

  it("ignores a failed upgrade", async () => {
    const { remember } = setup({ standalone: true, remembered: false });
    remember.mockRejectedValue(new Error("boom"));
    await waitFor(() => expect(remember).toHaveBeenCalled());
  });
});

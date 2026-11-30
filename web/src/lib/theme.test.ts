import { afterEach, describe, expect, it, vi } from "vitest";
import { applyTheme, readChoice, resolveTheme, setThemeChoice, THEME_KEY } from "./theme";

function mockSystemDark(dark: boolean) {
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({
    matches: dark, addEventListener: vi.fn(), removeEventListener: vi.fn(),
  }));
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.unstubAllGlobals();
});

describe("theme", () => {
  it("resolves system against the device setting", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });

  it("defaults to system and ignores junk in storage", () => {
    expect(readChoice()).toBe("system");
    localStorage.setItem(THEME_KEY, "purple");
    expect(readChoice()).toBe("system");
  });

  it("saves overrides, forgets system, and toggles the dark class", () => {
    mockSystemDark(true);
    setThemeChoice("light");
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
    expect(document.documentElement).not.toHaveClass("dark");
    setThemeChoice("system");
    expect(localStorage.getItem(THEME_KEY)).toBeNull();
    expect(document.documentElement).toHaveClass("dark");
    mockSystemDark(false);
    applyTheme("system");
    expect(document.documentElement).not.toHaveClass("dark");
  });
});

import { describe, expect, it } from "vitest";
import { initialsColor, money, shortDateTime, signedMoney } from "./format";

describe("initialsColor", () => {
  it("uses white on a dark brand colour", () => {
    expect(initialsColor("#117ACA")).toBe("white");
    expect(initialsColor("#14251D")).toBe("white");
  });

  it("uses ink on a light brand colour", () => {
    expect(initialsColor("#FFE066")).toBe("var(--ink)");
    expect(initialsColor("#FFFFFF")).toBe("var(--ink)");
  });

  it("picks whichever of white or ink contrasts more on a mid tone", () => {
    // #2F8F5B: white 4.04:1, ink 3.96:1 -> neither reaches 4.5, white is the better one
    expect(initialsColor("#2F8F5B")).toBe("white");
    // #E8743B: white 3.0:1, ink 5.33:1
    expect(initialsColor("#E8743B")).toBe("var(--ink)");
  });

  it("falls back to white for missing or malformed colours", () => {
    expect(initialsColor(null)).toBe("white");
    expect(initialsColor("teal")).toBe("white");
  });
});

describe("shortDateTime", () => {
  it("joins date and time with a single comma and no stray spaces", () => {
    const text = shortDateTime("2026-11-29T02:13:00");
    expect(text).toMatch(/^Nov 29, 2:13 AM$/);
  });

  it("describes a run that has not finished", () => {
    expect(shortDateTime(null)).toBe("Still running");
  });
});

describe("money", () => {
  it("formats cents", () => {
    expect(money(123456)).toBe("$1,234.56");
    expect(money(-500, "USD")).toBe("-$5.00");
    expect(money(1000, "CAD")).toBe("CA$10.00");
    expect(money(100, "")).toBe("$1.00");
    expect(money(100, "ZZZZ")).toBe("$1.00 ZZZZ");
  });
  it("signs amounts", () => {
    expect(signedMoney(100)).toBe("+$1.00");
    expect(signedMoney(-100)).toBe("\u2212$1.00");
    expect(signedMoney(0)).toBe("$0.00");
  });
});

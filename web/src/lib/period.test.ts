import { describe, expect, it } from "vitest";
import { isPeriodKey, lastDays, periodRange, withPeriod } from "./period";

const today = new Date(2026, 10, 30); // Nov 30 2026, local

describe("periodRange", () => {
  it("aligns every period to the first of a month", () => {
    expect(periodRange("month", today)).toEqual({ start: "2026-11-01", end: "2026-11-30" });
    expect(periodRange("3m", today)).toEqual({ start: "2026-09-01", end: "2026-11-30" });
    expect(periodRange("12m", today)).toEqual({ start: "2025-12-01", end: "2026-11-30" });
    expect(periodRange("ytd", today)).toEqual({ start: "2026-01-01", end: "2026-11-30" });
  });
  it("crosses year boundaries", () => {
    expect(periodRange("3m", new Date(2026, 0, 5))).toEqual({ start: "2025-11-01", end: "2026-01-05" });
  });
  it("validates keys", () => {
    expect(isPeriodKey("12m")).toBe(true);
    expect(isPeriodKey("week")).toBe(false);
    expect(isPeriodKey(null)).toBe(false);
  });
});

describe("withPeriod", () => {
  it("adds the period only when it isn't the default", () => {
    expect(withPeriod("/spending", "3m")).toBe("/spending");
    expect(withPeriod("/spending", "12m")).toBe("/spending?period=12m");
    expect(withPeriod("/transactions", "ytd", { category: "TRAVEL" }))
      .toBe("/transactions?category=TRAVEL&period=ytd");
  });
});

describe("lastDays", () => {
  it("covers seven days including today, across a month boundary", () => {
    expect(lastDays(7, new Date(2026, 11, 3))).toEqual({ start: "2026-11-27", end: "2026-12-03" });
  });

  it("crosses a year boundary", () => {
    expect(lastDays(7, new Date(2027, 0, 2))).toEqual({ start: "2026-12-27", end: "2027-01-02" });
  });
});

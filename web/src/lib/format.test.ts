import { describe, expect, it } from "vitest";
import { cadenceLabel, initialsColor, longDate, money, shortDateTime, signedMoney, subcategoryLabel, txnCategory } from "./format";

describe("initialsColor", () => {
  it("uses white on a dark brand colour", () => {
    expect(initialsColor("#117ACA")).toBe("white");
    expect(initialsColor("#14251D")).toBe("white");
  });

  it("uses ink on a light brand colour", () => {
    expect(initialsColor("#FFE066")).toBe("#14251D");
    expect(initialsColor("#FFFFFF")).toBe("#14251D");
  });

  it("picks whichever of white or ink contrasts more on a mid tone", () => {
    // #2F8F5B: white 4.04:1, ink 3.96:1 -> neither reaches 4.5, white is the better one
    expect(initialsColor("#2F8F5B")).toBe("white");
    // #E8743B: white 3.0:1, ink 5.33:1
    expect(initialsColor("#E8743B")).toBe("#14251D");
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

describe("txnCategory", () => {
  it("prefers Plaid's precise category", () => {
    expect(txnCategory("LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")).toBe("Credit card payment");
    expect(txnCategory("FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD")).toBe("Fast food");
  });
  it("falls back to the group for vague or missing detail", () => {
    expect(txnCategory("LOAN_PAYMENTS", "LOAN_PAYMENTS_OTHER_PAYMENT")).toBe("Loan payments");
    expect(txnCategory("GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_OTHER_GENERAL_MERCHANDISE")).toBe("General merchandise");
    expect(txnCategory("TRAVEL", null)).toBe("Travel");
    expect(txnCategory(null, null)).toBe("");
  });
});

describe("cadenceLabel and longDate", () => {
  it("names every cadence in plain words", () => {
    expect(cadenceLabel("weekly")).toBe("Weekly");
    expect(cadenceLabel("biweekly")).toBe("Every 2 weeks");
    expect(cadenceLabel("twice_monthly")).toBe("Twice a month");
    expect(cadenceLabel("monthly")).toBe("Monthly");
    expect(cadenceLabel("quarterly")).toBe("Every 3 months");
    expect(cadenceLabel("yearly")).toBe("Yearly");
  });
  it("formats a date with its year", () => {
    expect(longDate("2026-09-04")).toBe("Sep 4, 2026");
  });
});

describe("subcategoryLabel", () => {
  it("drops the primary prefix and names the catch-alls", () => {
    expect(subcategoryLabel("FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES")).toBe("Groceries");
    expect(subcategoryLabel("FOOD_AND_DRINK", "FOOD_AND_DRINK_OTHER_FOOD_AND_DRINK")).toBe("Other");
    expect(subcategoryLabel("FOOD_AND_DRINK", "FOOD_AND_DRINK")).toBe("No sub-category");
    expect(subcategoryLabel("UNCATEGORIZED", "UNCATEGORIZED")).toBe("No sub-category");
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, errorText, resetCsrfForTests } from "./api";

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  const assign = vi.fn();

  beforeEach(() => {
    resetCsrfForTests();
    vi.stubGlobal("location", { ...window.location, assign });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    assign.mockReset();
  });

  it("fetches the CSRF token once and sends it on mutations", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(200, { csrf: "tok" }))
      .mockResolvedValueOnce(jsonResponse(200, { ok: true }))
      .mockResolvedValueOnce(jsonResponse(200, { ok: true }));
    vi.stubGlobal("fetch", fetchMock);

    await api.syncItem(3);
    await api.syncItem(4);

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[0][0]).toBe("/admin/api/session");
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe("/admin/api/items/3/sync");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("same-origin");
    expect(init.headers["X-CSRF-Token"]).toBe("tok");
  });

  it("redirects to login on 401", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(401, { error: "unauthenticated" })));
    await expect(api.overview()).rejects.toBeInstanceOf(ApiError);
    expect(assign).toHaveBeenCalledWith("/admin/login");
  });

  it("tells the sign-in page when a session timed out", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(401, { error: "session_expired" })));
    await expect(api.overview()).rejects.toBeInstanceOf(ApiError);
    expect(assign).toHaveBeenCalledWith("/admin/login?expired=1");
  });

  it("surfaces API error codes", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(jsonResponse(200, { csrf: "tok" }))
        .mockResolvedValueOnce(jsonResponse(409, { error: "item_cap_reached" })),
    );
    await expect(api.linkToken({ mode: "add" })).rejects.toMatchObject({
      status: 409,
      code: "item_cap_reached",
    });
  });
});

describe("insights endpoints", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    resetCsrfForTests();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => jsonResponse(200, { csrf: "tok", ok: true }));
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  const urls = () => fetchMock.mock.calls.map((c) => c[0]);
  const period = { start: "2026-01-01", end: "2026-03-31" };

  it("builds read URLs with encoded parameters", async () => {
    await api.netWorth("2y");
    await api.recurring();
    await api.alerts();
    await api.alerts(true);
    await api.spending(period);
    await api.spendingCategory("FOOD_AND_DRINK", period);
    await api.merchant("Trader Joe's / Café #2");
    await api.investments(period);
    expect(urls()).toEqual([
      "/admin/api/net-worth?range=2y",
      "/admin/api/recurring",
      "/admin/api/alerts",
      "/admin/api/alerts?include_dismissed=1",
      "/admin/api/spending?start=2026-01-01&end=2026-03-31",
      "/admin/api/spending/FOOD_AND_DRINK?start=2026-01-01&end=2026-03-31",
      "/admin/api/merchants/Trader%20Joe's%20%2F%20Caf%C3%A9%20%232",
      "/admin/api/investments?start=2026-01-01&end=2026-03-31",
    ]);
  });

  it("filters transactions by exact merchant and category", async () => {
    await api.transactions({ ...period, merchant: "A&B Shop", category: "TRAVEL", offset: 50 });
    const url = new URL(urls()[0], "http://x");
    expect(url.pathname).toBe("/admin/api/transactions");
    expect(url.searchParams.get("merchant")).toBe("A&B Shop");
    expect(url.searchParams.get("category")).toBe("TRAVEL");
    expect(url.searchParams.get("offset")).toBe("50");
  });

  it("dismisses an alert with a CSRF-protected POST", async () => {
    await api.dismissAlert("large:txn-1");
    expect(urls()).toEqual(["/admin/api/session", "/admin/api/alerts/large%3Atxn-1/dismiss"]);
    const init = fetchMock.mock.calls[1][1];
    expect(init.method).toBe("POST");
    expect(init.headers["X-CSRF-Token"]).toBe("tok");
  });
});

describe("errorText", () => {
  it("maps known API codes to plain sentences", () => {
    expect(errorText(new ApiError(409, "item_cap_reached"))).toMatch(/connections/i);
    expect(errorText(new ApiError(404, "unknown_item"))).not.toContain("unknown_item");
    expect(errorText(new ApiError(403, "forbidden"))).toMatch(/reload/i);
  });

  it("never shows raw Plaid or HTTP codes", () => {
    const plaid = errorText(new ApiError(502, "INVALID_LINK_TOKEN"));
    expect(plaid).not.toMatch(/INVALID_LINK_TOKEN/);
    expect(errorText(new ApiError(502, "SOMETHING_NEW"))).toBe(
      "Something went wrong at Plaid. Try again in a minute.",
    );
    expect(errorText(new ApiError(500, "http_500"))).not.toMatch(/http_500/);
  });

  it("passes validation sentences from the server through", () => {
    expect(errorText(new ApiError(400, "never_count entries must be at most 100 characters")))
      .toBe("never_count entries must be at most 100 characters");
  });

  it("explains network failures", () => {
    expect(errorText(new TypeError("Failed to fetch"))).toMatch(/couldn't reach mintage/i);
  });
});

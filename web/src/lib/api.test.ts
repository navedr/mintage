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

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import * as push from "@/lib/push";
import type { NotificationsStatus, NotifySettings, Overview } from "@/lib/types";
import { NotificationsPage } from "./NotificationsPage";

vi.mock("@/lib/push", () => ({
  pushSupport: vi.fn(),
  subscribeThisDevice: vi.fn(),
  unsubscribeThisDevice: vi.fn(),
  PushPermissionError: class extends Error {},
}));
vi.mock("@/lib/navigate", () => ({ goTo: vi.fn() }));

const SETTINGS: NotifySettings = {
  types: ["alerts", "connection", "bills", "digest"], bill_lead_days: 1, bill_time: "08:00",
  digest_day: 6, digest_time: "18:00", quiet_hours: { enabled: true, start: "22:00", end: "07:00" },
  timezone: null, over_limit_cents: null, muted_accounts: [], muted_merchants: [],
};
const LIMITS = { large_factor: 3, new_merchant_min_cents: 5000, duplicate_min_cents: 1000 };
const ON: NotificationsStatus = {
  enabled: true, public_key: "BPUB", this_session_remembered: true, devices: [],
};
const DAY = "2026-12-06T09:00:00+00:00";

function renderWith(status: NotificationsStatus, settings: NotifySettings = SETTINGS) {
  vi.spyOn(apiModule.api, "notifications").mockResolvedValue(status);
  vi.spyOn(apiModule.api, "notifySettings").mockResolvedValue(settings);
  vi.spyOn(apiModule.api, "alertThresholds").mockResolvedValue({ ...LIMITS, defaults: LIMITS });
  vi.spyOn(apiModule.api, "devices").mockResolvedValue({ devices: [
    { id: 1, name: "iPhone · Safari", created_at: DAY, last_used_at: DAY, current: true },
    { id: 2, name: "Mac · Safari", created_at: DAY, last_used_at: DAY, current: false },
  ] });
  vi.spyOn(apiModule.api, "overview").mockResolvedValue({ accounts: [
    { id: "acc-1", institution: "Chase", name: "Checking", mask: "0001", type: "depository",
      subtype: "checking", hidden: false },
  ] } as unknown as Overview);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><NotificationsPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(push.pushSupport).mockReturnValue("ok");
  vi.mocked(push.unsubscribeThisDevice).mockResolvedValue(undefined);
});
afterEach(() => vi.restoreAllMocks());

describe("NotificationsPage", () => {
  it("explains how to turn push on, and still shows thresholds and devices", async () => {
    renderWith({ enabled: false });
    expect(await screen.findByText(/VAPID_PUBLIC_KEY/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enable on this device" })).toBeNull();
    expect(await screen.findByText("Mac · Safari")).toBeInTheDocument();
    expect(await screen.findByLabelText(/Large charge/)).toHaveValue(3);
  });

  it("tells iPhone Safari users to add Mintage to the Home Screen first", async () => {
    vi.mocked(push.pushSupport).mockReturnValue("install_first");
    renderWith(ON);
    expect(await screen.findByText(/Add Mintage to your Home Screen first/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enable on this device" })).toBeNull();
  });

  it("enables this device, sending the browser's time zone with it and saving no settings", async () => {
    vi.mocked(push.subscribeThisDevice).mockResolvedValue(
      { endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "p", auth: "a" } });
    const add = vi.spyOn(apiModule.api, "addPushDevice").mockResolvedValue({ id: 7 });
    const save = vi.spyOn(apiModule.api, "saveNotifySettings").mockResolvedValue(SETTINGS);
    renderWith(ON);
    await userEvent.click(await screen.findByRole("button", { name: "Enable on this device" }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(push.subscribeThisDevice).toHaveBeenCalledWith("BPUB");
    expect(add).toHaveBeenCalledWith(
      { endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "p", auth: "a" } },
      Intl.DateTimeFormat().resolvedOptions().timeZone);
    expect(save).not.toHaveBeenCalled();
  });

  it("shows this device's types and sends a test", async () => {
    const test = vi.spyOn(apiModule.api, "testPushDevice").mockResolvedValue({ queued: true });
    renderWith({ ...ON, devices: [{ id: 7, name: "iPhone · Safari", types: ["alerts"],
      created_at: DAY, last_success_at: null, failures: 0, disabled_reason: null, current: true }] });
    await userEvent.click(await screen.findByRole("button", { name: "Send a test" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith(7));
    expect(screen.getByRole("switch", { name: "This device: Unusual charges" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "This device: Upcoming bills" })).not.toBeChecked();
  });

  it("treats only the device the server marks current as this device", async () => {
    const other = { name: "Mac · Safari", types: ["alerts" as const], created_at: DAY,
      last_success_at: null, failures: 0, disabled_reason: null };
    const { unmount } = renderWith({ ...ON, devices: [{ id: 7, ...other, current: false }] });
    expect(await screen.findByRole("button", { name: "Enable on this device" })).toBeInTheDocument();
    expect(screen.queryByText("Notifications are on for this device.")).toBeNull();
    unmount();
    renderWith({ ...ON, devices: [{ id: 7, ...other, current: false },
                                  { id: 9, ...other, name: "iPhone · Safari", current: true }] });
    expect(await screen.findByText("Notifications are on for this device.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enable on this device" })).toBeNull();
  });

  it("keeps the time zone the first enable saved when timing is saved later", async () => {
    vi.mocked(push.subscribeThisDevice).mockResolvedValue(
      { endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "p", auth: "a" } });
    vi.spyOn(apiModule.api, "addPushDevice").mockResolvedValue({ id: 7 });
    const save = vi.spyOn(apiModule.api, "saveNotifySettings").mockResolvedValue(SETTINGS);
    renderWith(ON);
    const enable = await screen.findByRole("button", { name: "Enable on this device" });
    vi.mocked(apiModule.api.notifySettings)
      .mockResolvedValue({ ...SETTINGS, timezone: "America/New_York" }); // what the server has now
    await userEvent.click(enable);
    await waitFor(() => expect(screen.getByLabelText("Time zone")).toHaveValue("America/New_York"));
    fireEvent.change(screen.getByLabelText("Bill reminder time"), { target: { value: "09:30" } });
    await userEvent.click(screen.getByRole("button", { name: "Save notification settings" }));
    await waitFor(() => expect(save).toHaveBeenLastCalledWith(expect.objectContaining(
      { timezone: "America/New_York", bill_time: "09:30" })));
  });

  it("warns a browser-tab sign-in that notifications end with it", async () => {
    renderWith({ ...ON, this_session_remembered: false });
    expect(await screen.findByText(/Notifications stop when this sign-in ends/)).toBeInTheDocument();
  });

  it("saves timing changes", async () => {
    const save = vi.spyOn(apiModule.api, "saveNotifySettings").mockResolvedValue(SETTINGS);
    renderWith(ON);
    fireEvent.change(await screen.findByLabelText("Bill reminder time"), { target: { value: "09:30" } });
    await userEvent.click(screen.getByRole("button", { name: "Save notification settings" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(
      expect.objectContaining({ bill_time: "09:30" })));
  });

  it("saves the browser's time zone when the time zone field is cleared", async () => {
    const browser = Intl.DateTimeFormat().resolvedOptions();
    vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions")
      .mockReturnValue({ ...browser, timeZone: "Europe/Paris" });
    const save = vi.spyOn(apiModule.api, "saveNotifySettings").mockResolvedValue(SETTINGS);
    renderWith(ON, { ...SETTINGS, timezone: "America/New_York" });
    const zone = await screen.findByLabelText("Time zone");
    await userEvent.clear(zone);
    await userEvent.click(screen.getByRole("button", { name: "Save notification settings" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(
      expect.objectContaining({ timezone: "Europe/Paris" })));
  });

  it("mutes an account", async () => {
    const save = vi.spyOn(apiModule.api, "saveNotifySettings").mockResolvedValue(SETTINGS);
    renderWith(ON);
    await userEvent.click(await screen.findByRole("switch", { name: "Mute Chase Checking ••0001" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(
      expect.objectContaining({ muted_accounts: ["acc-1"] })));
  });

  it("signs another device out after confirming", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const signOut = vi.spyOn(apiModule.api, "signOutDevice")
      .mockResolvedValue({ ok: true, signed_out_current: false });
    renderWith(ON);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out Mac · Safari" }));
    await waitFor(() => expect(signOut).toHaveBeenCalledWith(2));
  });
});

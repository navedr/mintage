import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { toast } from "sonner";
import { ALERTS_KEY } from "@/components/AlertList";
import { LoadState, PageHeader } from "@/components/Layout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { useOverview } from "@/hooks/useAdmin";
import { api, errorText } from "@/lib/api";
import { shortDate } from "@/lib/format";
import { goTo } from "@/lib/navigate";
import {
  PushPermissionError, pushSupport, saveDeviceId, savedDeviceId, subscribeThisDevice,
  unsubscribeThisDevice,
} from "@/lib/push";
import type {
  AlertThresholds, AlertThresholdsPayload, NotificationsStatus, NotifySettings, NotifyType,
  PushDevice,
} from "@/lib/types";

const KEYS = {
  status: ["notifications"], settings: ["notify-settings"], thresholds: ["alert-thresholds"],
  devices: ["devices"],
};
const TYPES: { key: NotifyType; label: string }[] = [
  { key: "alerts", label: "Unusual charges" },
  { key: "connection", label: "Connection problems" },
  { key: "bills", label: "Upcoming bills" },
  { key: "digest", label: "Weekly digest" },
];
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const LEADS: { value: 0 | 1 | 3; label: string }[] = [
  { value: 0, label: "Same day" }, { value: 1, label: "1 day before" }, { value: 3, label: "3 days before" },
];
const h2 = "mb-3 text-lg font-semibold";
const field = "mt-3 flex items-center justify-between gap-4";
const select = "h-9 rounded-md border bg-background px-2";
const day = (iso: string | null) => (iso ? shortDate(iso.slice(0, 10)) : "never");
const onError = (e: unknown) => toast.error(errorText(e));

type Enabled = Extract<NotificationsStatus, { enabled: true }>;

export function NotificationsPage() {
  const status = useQuery({ queryKey: KEYS.status, queryFn: api.notifications });
  if (!status.data) return <LoadState error={status.error} what="notification settings" />;
  return (
    <div>
      <PageHeader title="Notifications">
        Alerts from Mintage on your phone. They show full detail (merchant, amount, account)
        on the lock screen.
      </PageHeader>
      {status.data.enabled ? <PushSections status={status.data} /> : <PushOff />}
      <ThresholdsSection />
      <DevicesSection />
    </div>
  );
}

function PushOff() {
  return (
    <section className="mb-10 max-w-prose">
      <h2 className={h2}>Push notifications are off</h2>
      <p className="text-muted-ink">
        To turn them on, generate keys with{" "}
        <code>docker compose run --rm mintage mintage-vapid-keys</code>, add VAPID_PUBLIC_KEY,
        VAPID_PRIVATE_KEY and VAPID_SUBJECT to Mintage&apos;s .env and restart it. See the
        README&apos;s &ldquo;Phone app and notifications&rdquo; section.
      </p>
    </section>
  );
}

function PushSections({ status }: { status: Enabled }) {
  const settings = useQuery({ queryKey: KEYS.settings, queryFn: api.notifySettings });
  if (!settings.data) return <LoadState error={settings.error} what="notification settings" />;
  return (
    <>
      <ThisDevice status={status} settings={settings.data} />
      {/* Remount when the stored settings change (e.g. the first enable saved the time zone),
          so a later save never writes back a stale draft. */}
      <TimingForm key={JSON.stringify(settings.data)} settings={settings.data} />
      <Mutes settings={settings.data} />
      <PushDevices devices={status.devices} />
    </>
  );
}

function TypeSwitches({ value, onChange, disabled, prefix = "" }: {
  value: NotifyType[]; onChange: (next: NotifyType[]) => void; disabled?: boolean; prefix?: string;
}) {
  return (
    <ul className="flex max-w-md flex-col gap-2">
      {TYPES.map((t) => (
        <li key={t.key} className="flex items-center justify-between gap-4">
          <span>{t.label}</span>
          <Switch aria-label={`${prefix}${t.label}`} checked={value.includes(t.key)}
                  disabled={disabled}
                  onCheckedChange={(on) => onChange(on ? [...value, t.key] : value.filter((v) => v !== t.key))} />
        </li>
      ))}
    </ul>
  );
}

function ThisDevice({ status, settings }: { status: Enabled; settings: NotifySettings }) {
  const qc = useQueryClient();
  const support = pushSupport();
  const [myId, setMyId] = useState<number | null>(() => savedDeviceId());
  const mine: PushDevice | undefined = status.devices.find((d) => d.id === myId);
  const refresh = () => qc.invalidateQueries({ queryKey: KEYS.status });

  const enable = useMutation({
    mutationFn: async () => {
      const sub = await subscribeThisDevice(status.public_key);
      const { id } = await api.addPushDevice(sub);
      if (settings.timezone === null) { // first enable: notifications follow this phone's zone
        await api.saveNotifySettings({ ...settings, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone });
      }
      return id;
    },
    onSuccess: (id) => {
      saveDeviceId(id);
      setMyId(id);
      toast.success("Notifications are on for this device.");
      void refresh();
      void qc.invalidateQueries({ queryKey: KEYS.settings });
    },
    onError: (e) => toast.error(e instanceof PushPermissionError
      ? "Notifications are blocked for Mintage. Allow them in this device's settings, then try again."
      : errorText(e)),
  });
  const disable = useMutation({
    mutationFn: async (id: number) => {
      await unsubscribeThisDevice().catch(() => undefined);
      await api.removePushDevice(id);
    },
    onSuccess: () => { saveDeviceId(null); setMyId(null); void refresh(); },
    onError,
  });
  const test = useMutation({
    mutationFn: (id: number) => api.testPushDevice(id),
    onSuccess: () => toast.success("Test notification sent. It should arrive in a few seconds."),
    onError,
  });
  const types = useMutation({
    mutationFn: ([id, next]: [number, NotifyType[]]) => api.setPushDeviceTypes(id, next),
    onSuccess: refresh,
    onError,
  });

  let body: ReactNode;
  if (support === "install_first") {
    body = (
      <p className="max-w-prose">
        Add Mintage to your Home Screen first: in Safari tap Share, then Add to Home Screen, and
        open Mintage from there. iPhone allows notifications only from the installed app.
      </p>
    );
  } else if (support === "unsupported") {
    body = <p className="text-muted-ink">This browser can&apos;t receive notifications.</p>;
  } else if (mine) {
    body = (
      <div>
        <p className={mine.disabled_reason ? "mb-3 text-seal" : "mb-3"}>
          {mine.disabled_reason ?? "Notifications are on for this device."}
        </p>
        <TypeSwitches prefix="This device: " value={mine.types} disabled={types.isPending}
                      onChange={(next) => types.mutate([mine.id, next])} />
        <div className="mt-4 flex flex-wrap gap-3">
          <Button variant="outline" disabled={test.isPending} onClick={() => test.mutate(mine.id)}>
            Send a test
          </Button>
          <Button variant="ghost" disabled={disable.isPending} onClick={() => disable.mutate(mine.id)}>
            Turn off on this device
          </Button>
        </div>
      </div>
    );
  } else {
    body = (
      <Button onClick={() => enable.mutate()} disabled={enable.isPending}>Enable on this device</Button>
    );
  }
  return (
    <section className="mb-10" aria-labelledby="this-device">
      <h2 id="this-device" className={h2}>This device</h2>
      {body}
      {support === "ok" && !status.this_session_remembered && (
        <p className="mt-3 max-w-prose text-sm text-muted-ink">
          Notifications stop when this sign-in ends; install the app and tick Remember this
          device to keep them.
        </p>
      )}
    </section>
  );
}

function TimingForm({ settings }: { settings: NotifySettings }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState(settings);
  const [over, setOver] = useState(settings.over_limit_cents === null ? "" : String(settings.over_limit_cents / 100));
  const save = useMutation({
    mutationFn: (s: NotifySettings) => api.saveNotifySettings(s),
    onSuccess: (s) => { qc.setQueryData(KEYS.settings, s); toast.success("Notification settings saved."); },
    onError,
  });
  const set = <K extends keyof NotifySettings>(k: K, v: NotifySettings[K]) => setDraft((d) => ({ ...d, [k]: v }));
  const quiet = (patch: Partial<NotifySettings["quiet_hours"]>) =>
    set("quiet_hours", { ...draft.quiet_hours, ...patch });

  function submit(e: FormEvent) {
    e.preventDefault();
    const dollars = over.trim();
    const cents = dollars === "" ? null : Math.round(Number(dollars) * 100);
    if (cents !== null && !Number.isFinite(cents)) {
      toast.error("Enter the charge limit in dollars, for example 500, or leave it empty.");
      return;
    }
    // Mutes are saved on their own below; keep the stored ones.
    save.mutate({ ...draft, over_limit_cents: cents, muted_accounts: settings.muted_accounts,
                  muted_merchants: settings.muted_merchants });
  }

  return (
    <form onSubmit={submit} className="mb-10 max-w-md" aria-labelledby="timing">
      <h2 id="timing" className={h2}>Types and timing</h2>
      <TypeSwitches value={draft.types} onChange={(next) => set("types", next)} />
      <label className={field}>Bill reminders
        <select className={select} value={draft.bill_lead_days}
                onChange={(e) => set("bill_lead_days", Number(e.target.value) as 0 | 1 | 3)}>
          {LEADS.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
        </select>
      </label>
      <label className={field}>Bill reminder time
        <Input type="time" className="w-32" value={draft.bill_time}
               onChange={(e) => set("bill_time", e.target.value)} />
      </label>
      <label className={field}>Digest day
        <select className={select} value={draft.digest_day}
                onChange={(e) => set("digest_day", Number(e.target.value))}>
          {DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}
        </select>
      </label>
      <label className={field}>Digest time
        <Input type="time" className="w-32" value={draft.digest_time}
               onChange={(e) => set("digest_time", e.target.value)} />
      </label>
      <div className={field}>
        <span>Quiet hours (alerts wait until they end)</span>
        <Switch aria-label="Quiet hours" checked={draft.quiet_hours.enabled}
                onCheckedChange={(on) => quiet({ enabled: on })} />
      </div>
      <label className={field}>Quiet from
        <Input type="time" className="w-32" value={draft.quiet_hours.start}
               onChange={(e) => quiet({ start: e.target.value })} />
      </label>
      <label className={field}>Quiet until
        <Input type="time" className="w-32" value={draft.quiet_hours.end}
               onChange={(e) => quiet({ end: e.target.value })} />
      </label>
      <label className={field}>Time zone
        <Input className="w-56" value={draft.timezone ?? ""}
               placeholder={Intl.DateTimeFormat().resolvedOptions().timeZone}
               onChange={(e) => set("timezone", e.target.value.trim() || null)} />
      </label>
      <label className={field}>Any charge over ($, notifications only)
        <Input className="w-32" inputMode="decimal" value={over} placeholder="Off"
               onChange={(e) => setOver(e.target.value)} />
      </label>
      <Button type="submit" className="mt-5" disabled={save.isPending}>Save notification settings</Button>
    </form>
  );
}

function Mutes({ settings }: { settings: NotifySettings }) {
  const qc = useQueryClient();
  const overview = useOverview();
  const [merchant, setMerchant] = useState("");
  const save = useMutation({
    mutationFn: (s: NotifySettings) => api.saveNotifySettings(s),
    onSuccess: (s) => qc.setQueryData(KEYS.settings, s),
    onError,
  });
  const accounts = overview.data?.accounts.filter((a) => !a.hidden) ?? [];
  const label = (a: { institution: string; name: string; mask: string | null }) =>
    `${a.institution} ${a.name}${a.mask ? ` ••${a.mask}` : ""}`;
  const toggle = (id: string, muted: boolean) => save.mutate({
    ...settings,
    muted_accounts: muted ? [...settings.muted_accounts, id] : settings.muted_accounts.filter((x) => x !== id),
  });

  return (
    <section className="mb-10 max-w-md" aria-labelledby="mutes">
      <h2 id="mutes" className={h2}>Mutes</h2>
      <p className="mb-3 text-sm text-muted-ink">
        Muted accounts and merchants get no charge or bill notifications. They still show
        everywhere in Mintage.
      </p>
      <ul className="flex flex-col gap-2">
        {accounts.map((a) => (
          <li key={a.id} className="flex items-center justify-between gap-4">
            <span>{label(a)}</span>
            <Switch aria-label={`Mute ${label(a)}`} checked={settings.muted_accounts.includes(a.id)}
                    disabled={save.isPending} onCheckedChange={(on) => toggle(a.id, on)} />
          </li>
        ))}
      </ul>
      <form className="mt-4 flex gap-2" onSubmit={(e) => {
        e.preventDefault();
        const name = merchant.trim();
        if (name) {
          save.mutate({ ...settings, muted_merchants: [...settings.muted_merchants, name] },
                      { onSuccess: () => setMerchant("") });
        }
      }}>
        <Input aria-label="Merchant to mute" placeholder="Merchant, as Mintage shows it"
               value={merchant} onChange={(e) => setMerchant(e.target.value)} />
        <Button type="submit" variant="outline" disabled={save.isPending}>Mute</Button>
      </form>
      <ul className="mt-3 flex flex-col gap-1">
        {settings.muted_merchants.map((m) => (
          <li key={m} className="flex items-center justify-between gap-4">
            <span>{m}</span>
            <Button variant="ghost" size="sm" aria-label={`Unmute ${m}`} disabled={save.isPending}
                    onClick={() => save.mutate({ ...settings, muted_merchants: settings.muted_merchants.filter((x) => x !== m) })}>
              Unmute
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function PushDevices({ devices }: { devices: PushDevice[] }) {
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: (id: number) => api.removePushDevice(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEYS.status }),
    onError,
  });
  if (devices.length === 0) return null;
  return (
    <section className="mb-10" aria-labelledby="push-devices">
      <h2 id="push-devices" className={h2}>Devices that get notifications</h2>
      <ul className="divide-y border-y">
        {devices.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center justify-between gap-4 py-3">
            <div>
              <div className="font-medium">{d.name}</div>
              <div className="text-sm text-muted-ink">Added {day(d.created_at)} · last delivered {day(d.last_success_at)}</div>
              {d.disabled_reason && <div className="text-sm text-seal">{d.disabled_reason}</div>}
            </div>
            <Button variant="ghost" size="sm" aria-label={`Remove ${d.name}`} disabled={remove.isPending}
                    onClick={() => remove.mutate(d.id)}>Remove</Button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ThresholdsSection() {
  const q = useQuery({ queryKey: KEYS.thresholds, queryFn: api.alertThresholds });
  if (!q.data) return <LoadState error={q.error} what="alert thresholds" />;
  return <ThresholdsForm initial={q.data} />;
}

function ThresholdsForm({ initial }: { initial: AlertThresholdsPayload }) {
  const qc = useQueryClient();
  const [factor, setFactor] = useState(String(initial.large_factor));
  const [newMin, setNewMin] = useState(String(initial.new_merchant_min_cents / 100));
  const [dupMin, setDupMin] = useState(String(initial.duplicate_min_cents / 100));
  const save = useMutation({
    mutationFn: (t: AlertThresholds) => api.saveAlertThresholds(t),
    onSuccess: (t) => {
      qc.setQueryData(KEYS.thresholds, t);
      void qc.invalidateQueries({ queryKey: ALERTS_KEY });
      toast.success("Thresholds saved. Worth a look and Claude use them now.");
    },
    onError,
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    const t = { large_factor: Number(factor), new_merchant_min_cents: Math.round(Number(newMin) * 100),
                duplicate_min_cents: Math.round(Number(dupMin) * 100) };
    if (Object.values(t).some((v) => !Number.isFinite(v))) {
      toast.error("Enter numbers only.");
      return;
    }
    save.mutate(t);
  }
  const reset = () => {
    setFactor(String(initial.defaults.large_factor));
    setNewMin(String(initial.defaults.new_merchant_min_cents / 100));
    setDupMin(String(initial.defaults.duplicate_min_cents / 100));
  };
  return (
    <form onSubmit={submit} className="mb-10 max-w-md" aria-labelledby="thresholds">
      <h2 id="thresholds" className={h2}>What counts as unusual</h2>
      <p className="text-sm text-muted-ink">
        Shared with Overview&apos;s Worth a look and with Claude&apos;s unusual_activity tool.
      </p>
      <label className={field}>Large charge: more than this many times the usual there
        <Input type="number" step="0.1" min="1.5" max="20" className="w-24" value={factor}
               onChange={(e) => setFactor(e.target.value)} />
      </label>
      <label className={field}>New merchant: first charge of at least ($)
        <Input type="number" min="0" className="w-24" value={newMin} onChange={(e) => setNewMin(e.target.value)} />
      </label>
      <label className={field}>Possible duplicate: same amount of at least ($)
        <Input type="number" min="0" className="w-24" value={dupMin} onChange={(e) => setDupMin(e.target.value)} />
      </label>
      <div className="mt-5 flex gap-3">
        <Button type="submit" disabled={save.isPending}>Save thresholds</Button>
        <Button type="button" variant="ghost" onClick={reset}>Back to defaults</Button>
      </div>
    </form>
  );
}

function DevicesSection() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: KEYS.devices, queryFn: api.devices });
  const signOut = useMutation({
    mutationFn: (id: number) => api.signOutDevice(id),
    onSuccess: (r) => {
      if (r.signed_out_current) {
        goTo("/admin/login?signed_out=1");
        return;
      }
      toast.success("Signed out.");
      void qc.invalidateQueries({ queryKey: KEYS.devices });
      void qc.invalidateQueries({ queryKey: KEYS.status });
    },
    onError,
  });
  if (!q.data) return <LoadState error={q.error} what="your devices" />;
  return (
    <section aria-labelledby="devices">
      <h2 id="devices" className={h2}>Remembered devices</h2>
      <p className="mb-3 text-sm text-muted-ink">
        Devices that stay signed in: 30 days after last use, and at most 90 days.
      </p>
      {q.data.devices.length === 0 ? (
        <p className="text-muted-ink">
          None yet. Tick &ldquo;Remember this device&rdquo; when you sign in from the installed app.
        </p>
      ) : (
        <ul className="divide-y border-y">
          {q.data.devices.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-4 py-3">
              <div>
                <div className="font-medium">{d.name}{d.current && <span className="ml-2 text-sm text-muted-ink">This device</span>}</div>
                <div className="text-sm text-muted-ink">Signed in {day(d.created_at)} · last used {day(d.last_used_at)}</div>
              </div>
              <Button variant="ghost" size="sm" aria-label={`Sign out ${d.name}`} disabled={signOut.isPending}
                      onClick={() => {
                        if (window.confirm(`Sign out ${d.name}? It also stops notifications to it.`)) signOut.mutate(d.id);
                      }}>Sign out</Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

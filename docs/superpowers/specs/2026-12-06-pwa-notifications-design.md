# PWA and push notifications: design

Date: 2026-12-06. Status: approved section by section in conversation; awaiting spec review.

## Goal

Make Mintage's admin app installable on a phone (a PWA) and let it send push notifications
about unusual charges, connection problems, upcoming bills and a weekly digest, with the
notifications and the underlying alert rules customizable in Settings.

## Decisions

| Question | Decision |
| --- | --- |
| Notification types | Unusual charges, connection problems, upcoming bills, weekly digest. |
| Lock-screen detail | Full detail: merchant, amount, account and reason. |
| Staying signed in | "Remember this device" when signing in from the installed app: valid 30 days after last use, fresh GitHub sign-in at least every 90 days. Browser tabs keep 30 min idle / 8 h. |
| Delivery | Standard Web Push (VAPID) sent by Mintage itself. No third-party service. |
| Timing | Alerts immediately, held during quiet hours (default 22:00-07:00). Bills at 08:00, digest Sunday 18:00, in the owner's time zone. All changeable. |
| Customization | Per-type on/off and timing; alert thresholds; per-account and per-merchant mutes; per-device type choices. |
| Thresholds | Shared: the same "unusual" settings drive notifications, Overview's Worth a look, and the `unusual_activity` MCP tool. |
| Mutes | Notifications only: muted accounts and merchants still appear everywhere in the app. |
| Fast loading | The worker caches the app's own code (JS, CSS, fonts, page shell) so it opens without the network; the bundle is split per page. Financial data is never cached on the device. |
| Optional | Push is off unless `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` are set. The PWA shell and remembered devices work without them. |

## 1. App shell and sessions

### Installable app

- `GET /admin/manifest.webmanifest`: name and short name "Mintage", `display: standalone`,
  `start_url: /admin/dashboard`, `scope: /admin/`, theme and background colours from the
  design tokens, icons 192 and 512 (plus a maskable 512). `index.html` links it and adds
  `apple-touch-icon` (180), `theme-color` and `apple-mobile-web-app-capable` metadata.
- `GET /admin/sw.js`: the service worker, from a dedicated route with
  `cache-control: no-cache` (served before the SPA catch-all, which would otherwise return
  index.html, and outside `/admin/assets/`, which is cached immutably for a year). The
  manifest route uses the same header.
- The worker handles `push` (show the notification), `notificationclick` (focus an open
  Mintage window and navigate it, or open one, to the notification's URL; only same-origin
  `/admin/` paths), and `fetch` for the app's own code (below).
### Fast loading

- **App code is cached on the device.** The build (via `vite-plugin-pwa` in
  `injectManifest` mode, so the worker source stays ours) emits a precache list of every
  hashed file in `/admin/assets/` plus the page shell. The worker caches them on install.
  - Hashed assets: cache first (their names change whenever their content does).
  - Navigations under `/admin/` (the page shell): served from the cache at once, then
    refreshed in the background. A new deploy installs a new worker, which takes over on
    the next app launch; the old shell keeps working because the old hashed files it
    references stay cached until then.
  - Old caches are deleted when a new worker activates.
- **Never cached:** `/admin/api/*`, `/admin/login`, `/admin/callback`, `/admin/google/*`,
  `/mcp`, `/auth/*`, the manifest and the worker itself. These always go to the network,
  so no financial data, tokens or sign-in responses are stored on the device. A cached
  shell whose session has expired loads instantly and then shows the sign-in page as
  today.
- **Smaller bundle.** Each route is loaded with `React.lazy` and the charts library sits
  in its own chunk, so the first visit downloads only the Overview's code and the
  sign-in page downloads no chart code. Target: the code needed to show Overview is at
  most half of today's single 1 MB file (uncompressed), checked by a build-size test.
- Offline, the cached app opens and pages show their usual "can't reach Mintage" error.

### Security headers

- The CSP is unchanged: manifest and worker are same-origin, so `default-src 'self'` and
  `script-src 'self'` already allow them.
- Icons are generated once from an SVG mark committed to `web/public/` and built into the
  bundle; no runtime image processing.

### Remember this device

- The sign-in page detects the installed app (`matchMedia('(display-mode: standalone)')`
  or `navigator.standalone`) and then shows a "Remember this device" checkbox (ticked by
  default there). In a browser tab it is not shown.
- The choice travels through the GitHub OAuth round trip in the existing login-state
  cookie. On success, a remembered session is created:
  - idle TTL 30 days, absolute TTL 90 days (checked in `SessionStore.lookup` alongside
    the existing 30 min / 8 h for ordinary sessions);
  - cookie `max_age` 90 days; same `__Host-` name and attributes (secure, HttpOnly,
    SameSite=Lax, path `/`);
  - CSRF is unchanged.
- `admin_sessions` gains columns (added by `init_db`'s add-column step):
  `remembered` (bool, default false), `device_name` (text, nullable; derived server-side
  from the User-Agent, e.g. "iPhone · Safari", never the raw string), `id` (integer
  surrogate key for the API; the hash stays the primary lookup).
- Settings → Devices (part of the Notifications page, below) lists remembered sessions
  with device name, created and last used, marks the current one, and has **Sign out**
  (deletes the session and its push subscription).

## 2. Push delivery

### Keys and enabling

- `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` (base64url, P-256), `VAPID_SUBJECT` (a `mailto:`
  or `https:` URL; the deploy uses `BASE_URL`). All three or none (`ConfigError`
  otherwise), mirroring the Google settings.
- A console script `mintage-vapid-keys` prints a new key pair (run as
  `docker compose run --rm mintage mintage-vapid-keys`). Keys go in the deployment's
  `.env`, never in the repo.
- `GET /admin/api/notifications` returns `{"enabled": false}` when push is off; the page
  then explains how to turn it on. Everything else in this section is registered only
  when enabled.

### Subscribing a device

- Settings → Notifications → **Enable on this device** (a button, because iOS shows the
  permission prompt only after a tap and only in the installed app; in a Safari tab on
  iPhone the page explains "Add Mintage to your Home Screen first").
- The page registers the worker, calls `pushManager.subscribe` with the public key and
  `userVisibleOnly: true`, and POSTs the subscription to
  `/admin/api/notifications/devices` (CSRF-checked).
- The server validates it before storing:
  - `endpoint` is HTTPS on an allowlisted push service host: `fcm.googleapis.com`,
    `*.push.apple.com`, `updates.push.services.mozilla.com`, `*.notify.windows.com`;
  - `keys.p256dh` and `keys.auth` are base64url of the right lengths.
- The same endpoint re-subscribing updates its row instead of duplicating it.

### Storage

| Table | Columns |
| --- | --- |
| `push_devices` | `id`; `session_id` (the remembered or current session, nullable); `name`; `endpoint`; `keys_enc` (Fernet-encrypted JSON of p256dh and auth); `types` (JSON list of enabled types, default all four); `created_at`; `last_success_at`; `failures` (int); `disabled_reason` (nullable). |
| `notifications_sent` | `key` (primary key, e.g. `alert:large:<txn id>`, `bill:<recurring key>:<date>`, `conn:item:<id>:login_required`, `conn:gmail:<id>`, `digest:2026-W49`); `type`; `sent_at`; `delivered` (bool: false when recorded as a baseline or suppressed by a mute). |
| `notification_queue` | `id`; `key`; `type`; `payload` (JSON); `due_at`. Holds messages delayed by quiet hours. |

Settings live in the existing `settings` key-value table: key `notifications` (types,
timing, quiet hours, time zone, any-charge-over limit, mutes) and key `alert_thresholds`.

### Sending

- `pywebpush` (new dependency), called only from `notify/push.py`, the single module that
  talks to push services. It re-checks the endpoint allowlist before every send.
- Each send: TTL 24 h, urgency `high` for alerts and connection problems and `normal`
  otherwise, 10 s timeout, no redirects.
- Payload JSON: `{title, body, url, tag}`. `tag` collapses repeats on the device (e.g. a
  connection problem for the same bank).
- Responses:
  - 201/202: `last_success_at` set and `failures` reset;
  - 404 or 410: the device row is deleted (the subscription is gone);
  - anything else: `failures` + 1; at 5 the device is disabled with a reason shown in
    Settings.
- Sends run on a dedicated single worker thread, never on the request path or the sync
  executor.
- Logs: event, `push_device_id`, notification type and outcome code only. Never titles,
  bodies, endpoints or keys. `push_device_id` is added to `SAFE_EXTRAS`.

### First enable and bursts

- When the first device is enabled, every currently qualifying alert, bill and connection
  problem is written to `notifications_sent` with `delivered = false` (a baseline), so
  nothing old is pushed.
- If one evaluation finds more than 3 unusual charges, one summary goes out ("4 unusual
  charges", opening Worth a look) and each key is still recorded. Same for a quiet-hours
  flush of more than 3 messages.

## 3. What is sent, when, and customization

### Triggers

A `notify` service evaluates after every completed sync (scheduled, webhook or manual),
after each Plaid webhook that changes an Item's status, and when Gmail marks an account
`needs_reconnect`.

- **Unusual charges.** New keys from the shared alert list (`large`, `new_merchant`,
  `duplicate`, `price_increase`) for charges dated within the last 3 days, not dismissed,
  not on a muted account or merchant. Plus, when set, any outflow over the
  "any charge over $X" limit (notification-only, key `alert:over:<txn id>`).
- **Connection problems.** An Item entering `login_required` or `pending_expiration`; an
  Item with 2 consecutive failed syncs; an Item with no successful sync in 48 h; a Gmail
  account entering `needs_reconnect`. Each problem notifies once; when the Item or account
  returns to `ok` its connection keys are cleared, so a later breakage notifies again.
- **Upcoming bills.** Active recurring items whose `next_date` falls within the lead time
  (same day, 1 day or 3 days), not muted. Sent at the bill hour.
- **Weekly digest.** On the digest day and time: this week's spending against the usual
  (same rules as `spending_summary`), the top category, and the count of open Worth a look
  items.

A clock loop (every 60 s, started in the app lifespan like the backup loop) handles the
bill hour, the digest time and the end of quiet hours, in the configured time zone
(`zoneinfo`; DST-correct). Each scheduled send is keyed, so a restart or a missed minute
never sends twice, and a send missed while the server was down goes out on the next tick
the same day.

During quiet hours, alerts and connection problems are queued; at the end they are sent
(summarised if more than 3). Bills and the digest are scheduled outside quiet hours by
default; if the owner sets them inside, they are sent anyway (an explicit choice).

### Content and tap targets

| Type | Title | Body | Opens |
| --- | --- | --- | --- |
| Unusual charge | Unusual charge: Best Buy | $842.10 on Amex ••1004 · 5× your usual there | `/admin/dashboard#worth-a-look` |
| Over limit | Charge over $500: Delta | $612.40 on Visa ••2211 | `/admin/transactions?…` for that transaction |
| Connection | Chase needs you to log in again | Transactions stopped updating Dec 4 | `/admin/settings/banks` (Gmail: `/admin/settings/email`) |
| Bill | Netflix tomorrow | Usually $22.99 on Visa ••2211 | `/admin/recurring` |
| Digest | Your week: $1,240 spent | 18% under usual · top: Groceries $410 · 2 to review | `/admin/spending` |

Merchant names come from bank data (third-party text); they are trimmed to 60 characters
and placed only in the title/body, never in the URL.

### Customization (Settings → Notifications)

- **This device:** enable/disable, send a test notification, which types this device
  gets.
- **Types and timing:** each type on/off; bill lead time (same day, 1 day, 3 days) and
  hour (default 08:00); digest day and time (default Sunday 18:00); quiet hours on/off,
  start and end (default 22:00-07:00); time zone (default: the browser's, saved on first
  enable).
- **Thresholds (shared with Overview and Claude):** large-charge multiple (default 3×,
  range 1.5-20), new-merchant minimum (default $50), duplicate minimum (default $10).
  The alert code reads them from the `alert_thresholds` setting instead of constants;
  the constants become defaults. Notification-only: any charge over $X (default off).
- **Mutes:** accounts and merchants. Muted items get no unusual-charge, over-limit or
  bill notifications but stay visible in the app.
- **Devices:** remembered sessions and push devices, with sign out / remove.

New admin API (all CSRF-checked for writes): `GET/PUT /admin/api/notifications/settings`,
`GET/PUT /admin/api/alert-thresholds`, `POST/DELETE /admin/api/notifications/devices[/{id}]`,
`POST /admin/api/notifications/devices/{id}/test`, `GET /admin/api/devices`,
`POST /admin/api/devices/{id}/sign-out`. Inputs are validated (ranges, known types,
HH:MM times, IANA time zone names, mute keys that exist).

## Testing

Offline; a fake push sender records sends; a fake clock drives the loop.

- PWA: manifest and worker routes return the right content type and `no-cache`, are not
  swallowed by the SPA catch-all; the worker only navigates to same-origin `/admin/`; the
  worker's fetch routing caches hashed assets and the shell and never API, sign-in, MCP
  or OAuth paths (unit-tested against the worker's route matcher); the build-size check
  for the Overview's initial code.
- Sessions: remembered vs ordinary lifetimes (idle and absolute), the checkbox round trip
  through OAuth, sign-out removes the session and its push device.
- Push: endpoint allowlist (accepts the four services, rejects others and non-HTTPS),
  key validation, 404/410 deletes, failure counting and disabling, payload has no extra
  fields, logs carry no content.
- Notify: each trigger; once-only keys; baseline on first enable; summary over 3;
  dismissed and muted items skipped; per-device type filter; quiet-hours queue and flush;
  bill and digest scheduling incl. DST changes and a restart mid-day; connection keys
  cleared on recovery and re-notify on a new breakage; thresholds change Worth a look and
  the MCP tool too.
- Web (Vitest): Notifications page states (push off, Safari-not-installed guidance,
  enable flow, settings save, devices list and sign out), "Remember this device" shown
  only in standalone mode.
- Manual: install on the owner's iPhone, enable, test notification, tap-through.

## Rollout

1. README: a "Phone app and notifications" section (install steps for iPhone and
   Android, generating VAPID keys, what each notification contains, privacy notes:
   end-to-end encrypted to Apple/Google, full detail visible on the lock screen), the new
   outbound destinations in "What leaves the server", and the three variables in
   `.env.example`.
2. Deploy: generate keys with `mintage-vapid-keys`, add them to the deployment `.env`,
   deploy, install the app on the phone, enable notifications.

## Out of scope

Caching financial data on the device; email or SMS delivery; notifications for investments; balance thresholds;
notification history inside the app; multiple users; offline use beyond opening the
app.

## Implementation notes (from the plan)

- The Overview's two chart panels load lazily, like the routes, so recharts stays out of the
  Overview's initial code.
- Bills and the digest are checked once a day, on the first tick at or after their time, and
  ignore quiet hours; a run that fails is retried on the next tick the same day. The queue of
  held alerts is flushed whenever it is not quiet.
- One connection notification per bank at a time, most specific first (login required,
  expiring, failing syncs, no success for 48 h). When a bank's login is repaired
  (LOGIN_REPAIRED), no connection check runs until the repair sync finishes, so there is no
  false "isn't syncing" alert.
- In one evaluation, more than 3 alerts -> "N unusual charges" and more than 3 connection
  problems -> "N connection problems". A quiet-hours flush of more than 3 messages of any types ->
  one "N notifications while you were away" opening `/admin/dashboard`. At flush, held
  connection problems that resolved are dropped, as are messages whose type was switched off
  or whose account or merchant was muted since they were held.
- A push device lives only as long as the session that subscribed it: logout, Devices -> Sign
  out, session expiry and an hourly sweep of expired sessions all delete it. A remembered phone
  keeps notifications for up to 30 days idle / 90 days; a browser-tab subscription ends with
  that sign-in, and the Notifications page says so.
- Remembered sessions end 30 days after last use, or 90 days after sign-in at most.
- The service worker caches only the app's code (hashed assets and the page shell), never
  financial data.
- The over-limit notification opens `/admin/transactions?account=<id>&txn=<transaction id>`;
  the transactions API and page gained a `txn` filter for it.
- The digest compares the 7 days ending on the digest day with the average of the 12 weeks
  before.
- Per-device types are changed with `POST /admin/api/notifications/devices/{id}`.
- The bundle-size check runs after `vite build` (npm and Docker builds).

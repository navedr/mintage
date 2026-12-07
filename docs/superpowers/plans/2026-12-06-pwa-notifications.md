# PWA and Push Notifications Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the admin app installable on a phone, keep the owner signed in on that phone,
and send Web Push notifications about unusual charges, connection problems, upcoming bills and
a weekly digest, all customizable in Settings → Notifications.

**Architecture:** The PWA shell is served by two new no-cache routes (`/admin/manifest.webmanifest`,
`/admin/sw.js`) registered before the SPA catch-all; the worker (our own source, built by
`vite-plugin-pwa` in `injectManifest` mode) caches only app code. Remembered sessions are a flag
on `admin_sessions`. A new `mintage.notify` package holds `push.py` (the only code that talks to
push services, allowlisted, `pywebpush` behind an injectable sender, one dedicated thread),
`triggers.py` (what qualifies), `content.py` (the text), `schedule.py` (time zones, quiet hours)
and `engine.py` (the `Notifier`: dedup keys, baseline, summaries, queue, clock loop). Push is
optional: without the three `VAPID_*` settings nothing push-related is registered.

**Tech Stack:** Python 3.12, FastMCP 4.2.6 custom routes on Starlette, SQLAlchemy Core (SQLite),
`pywebpush` 2.x, `zoneinfo` + `tzdata`, React 19, Vite 6, `vite-plugin-pwa` 1.x, TanStack Query,
react-router 7, Tailwind v4, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-06-pwa-notifications-design.md`

## Global Constraints

- Never cache /admin/api or any financial data on the device.
- Notification text and push endpoints never appear in logs.
- The public repo must contain no owner-specific values: no hostnames, IPs, emails or GitHub ids.
- Commit on main. Each task's commit message ends with the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Push and other outbound HTTP only through the one push module, with its allowlist.
- Push service allowlist: HTTPS only, hosts `fcm.googleapis.com`, `*.push.apple.com`, `updates.push.services.mozilla.com`, `*.notify.windows.com`; re-checked before every send.
- Each send: TTL 24 h; urgency `high` for alerts and connection problems, `normal` otherwise; 10 s timeout; no redirects.
- Payload JSON is exactly `{title, body, url, tag}`.
- Responses: any 2xx (services send 201/202) → `last_success_at` set, `failures` reset; 404/410 → device row deleted; anything else → `failures` + 1, disabled at 5 with a reason shown in Settings.
- Logs: event, `push_device_id`, notification type and outcome code only; `push_device_id` is in `SAFE_EXTRAS`.
- Never cached by the worker: `/admin/api/*`, `/admin/login`, `/admin/callback`, `/admin/google/*`, `/mcp`, `/auth/*`, the manifest and the worker itself.
- Manifest and worker: `cache-control: no-cache`; `ADMIN_CSP` unchanged.
- Remembered sessions: idle 30 days, absolute 90 days, cookie `max_age` 90 days, same `__Host-` cookie attributes; ordinary sessions keep 30 min / 8 h.
- `admin_sessions` stores `device_name` derived from the User-Agent, never the raw string.
- Push is off unless `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` are all set (`ConfigError` if only some are). Keys never go in the repo.
- Defaults: quiet hours 22:00-07:00; bills at 08:00; digest Sunday 18:00; large-charge multiple 3× (range 1.5-20), new-merchant minimum $50, duplicate minimum $10; any-charge-over limit off.
- Merchant names are trimmed to 60 characters and appear only in title/body, never in a URL.
- Overview's initial JavaScript ≤ 506,250 bytes uncompressed (half of today's 1,012,500-byte file).

## Decisions made in this plan

These fill details the spec leaves open. Review them before execution.

1. **`admin_sessions.id` is a nullable integer from a monotonic counter in `meta`**
   (key `admin_session_id`), bumped by the first write of the insert's transaction, so ids are
   never reused and concurrent sign-ins serialize on it. `init_db` can only add nullable,
   non-key columns, so it can't be an autoincrement key on an existing table. Pre-existing rows
   keep `id = NULL` and are never remembered, so they never appear in the devices list (they
   also can't subscribe a push device: "sign in again"). `remembered` is nullable; `NULL` reads
   as false.
2. **A push device lives only as long as the session that subscribed it** (owner decision).
   Ordinary logout (`/admin/api/logout`), Devices → **Sign out**, expiry seen by
   `SessionStore.lookup`, and an hourly sweep in the clock loop (expired sessions nobody looked
   up again, plus devices whose session is gone) all delete that session's push devices. A
   remembered phone keeps notifications until its 30-day idle or 90-day absolute limit; a
   browser-tab subscription ends with that sign-in, and the page says so to non-remembered
   sessions.
3. **The browser remembers "this device" in `localStorage["mintage.pushDeviceId"]`.** The API
   never returns endpoints or keys.
4. **One thread does all notify work.** `PushService.executor` (`mintage-push`, one worker) runs
   sends, evaluations and clock ticks. Evaluation requests are coalesced. The one other writer
   of `notifications_sent` is the subscribe request (the first-device baseline, run in a worker
   thread via `run_in_threadpool`); every write there is `insert_ignore`, so a race between the
   two only drops a duplicate.
5. **Triggers evaluate current state; hooks only request an evaluation.** After every sync,
   webhook status change and Gmail reconnect mark, the `Notifier` recomputes what qualifies.
   Stored `conn:*` keys whose problem is gone are deleted at each evaluation; that is
   "connection keys cleared on recovery".
6. **One connection problem per bank at a time**, by priority `login_required` →
   `pending_expiration` → `failing` (2 failed syncs in a row) → `stale` (no success for 48 h;
   never-synced Items count from `created_at`). A change to a different problem notifies again.
7. **The baseline is written in the same transaction that inserts the first device.** With
   pysqlite the baseline's SELECTs run before SQLite's (deferred) BEGIN, so only the writes are
   atomic: the baseline keys and the device row commit together, and an evaluation sees both or
   neither. A charge that appears while the baseline is being computed is simply new, and is
   notified.
8. **Bills and the digest ignore quiet hours** (both are scheduled sends). Each is checked once
   per local day, on the first tick at or after its time (remembered in memory; after a restart
   the next tick checks again and the keys stop repeats, so a send missed while down goes out
   later that day). A recurring charge first detected after that day's check waits for the next
   day's. Bill window `today ≤ next_date ≤ today + lead`; default lead 1 day; muted when its
   merchant or its most recent account is muted.
   Key: `bill:<first 16 hex chars of SHA-256(merchant + "\x1f" + currency)>:<next_date>`, so keys
   carry no bank text.
9. **Digest:** the week is the 7 days ending on the digest day (local); "usual" is the average
   weekly spending over the 12 weeks before it; spending rules applied (`queries.summarize`),
   main currency only. Key `digest:<ISO year>-W<ISO week>`; sent only on the digest day.
10. **Disabled types and mutes record their keys with `delivered = false`**, so turning a type
    back on or unmuting never pushes old items.
11. **Over-limit is skipped for a transaction that already has an unusual-charge alert** in the
    same evaluation. Both are type `alerts` and count together toward the "more than 3" summary.
12. **Summaries.** In one evaluation: more than 3 new alerts → "N unusual charges" (spec);
    more than 3 new connection problems → "N connection problems" (plan's extension). A
    quiet-hours flush of more than 3 messages of any types → one "N notifications while you were
    away" (body counts per type), opening `/admin/dashboard` and sent to every device that takes
    any of the held types. Before a flush, held connection problems that have since resolved
    are dropped. The queue is flushed whenever it is not quiet (turning quiet hours off flushes
    at the next tick).
13. **Threshold ranges:** new-merchant and duplicate minimums $0-$10,000 (API values in cents).
14. **Per-device types:** `POST /admin/api/notifications/devices/{id}` with `{"types": [...]}`.
15. **Route registration:** `GET /admin/api/notifications` always; every other
    `/admin/api/notifications/*` route only when push is enabled. `/admin/api/alert-thresholds`
    and `/admin/api/devices*` always (they work without push).
16. **Time zone** is `null` until the first enable (UTC meanwhile); the page saves the
    browser's zone on the first enable.
17. **Icons** are committed PNGs generated once by `@vite-pwa/assets-generator` (dev dependency)
    from `web/public/assets/icons-v1/mintage.svg`, served at `/admin/assets/icons-v1/`. The
    folder is versioned because `/admin/assets/` is cached immutably for a year.
18. **The worker uses the plain Cache API** (no Workbox runtime). Its cache name is a hash of the
    precache list; no `skipWaiting`, so a new worker takes over on the next launch.
19. **Overview's two chart panels are lazy too, and React gets its own chunk.** React + charts
    alone exceed the 506 KB budget, so recharts must load after Overview's first paint. Without a
    separate `react` chunk Rollup pulls React and clsx (shared with recharts) into the charts
    chunk, which the entry then imports statically (reviewer's build: Overview 922,445 bytes, and
    the sign-in page loaded charts). With `react|react-dom|scheduler|react-is|use-sync-external-store|clsx`
    routed to `react` first, the reviewer measured Overview 472,402 bytes, sign-in loading only
    index + react, charts 449 KB.
20. **The bundle-size check is a Node script run after `vite build`** (in `npm run build` and the
    Dockerfile), with its logic unit-tested by Vitest. The Dockerfile runs Vitest before the
    build, so a Vitest test can't read the real build.
21. **`tzdata` is a Python dependency** so `zoneinfo` works in the slim image.
22. **Log fields:** `reason` carries the notification type and `status` the HTTP outcome
    (`0` = no response). `urllib3`, `requests` and `pywebpush` join `QUIET_LOGGERS`, because their
    debug lines contain endpoint URLs.
23. **Unusual-charge title** is "Unusual charge: <merchant>" for all four kinds; body
    "<amount> on <account> · <reason>", with "at <merchant>" in a `large` reason shortened to
    "there".
24. **Real sender:** `pywebpush.webpush(...)` with a `requests` session that never follows
    redirects.
25. **`device_name`:** platform (iPhone, iPad, Android, Mac, Windows, Linux, else "Device") ·
    browser (Edge, Firefox, Chrome, Safari, else "Browser"; iPhone/iPad with no browser token,
    as in the installed app, → Safari).
26. **Over-limit tap target opens that transaction:** `/admin/transactions?account=<plaid account id>&txn=<transaction id>`.
    No existing filter fits (the page has no exact-day filter, and the merchant filter would put
    bank text in the URL), so Task 8 adds a minimal `txn` filter to `/admin/api/transactions`
    and the Transactions page. Plaid transaction ids are opaque, not bank text.
27. **"Remember this device" is offered only in the installed app, but the server accepts
    `remember=1` from any context.** Acceptable: it is the owner's own choice on the owner's
    own device; the standalone check is a UI default, not a security control.

## File map

| File | Responsibility |
| --- | --- |
| `pyproject.toml` (modify) | `pywebpush`, `tzdata`, `mintage-vapid-keys` script. |
| `src/mintage/config.py` (modify) | `VAPID_*` both-or-none, `push_enabled`. |
| `src/mintage/notify/__init__.py` (create) | Package marker. |
| `src/mintage/notify/vapid.py` (create) | Key generation, base64url, the console script. |
| `src/mintage/store/schema.py` (modify) | `push_devices`, `notifications_sent`, `notification_queue`; `admin_sessions` columns. |
| `src/mintage/admin/sessions.py` (modify) | Remembered TTLs, `device_name`, list and sign-out. |
| `src/mintage/admin/auth_routes.py` (modify) | `remember` through the login cookie. |
| `src/mintage/admin/devices_api.py` (create) | `GET /admin/api/devices`, sign-out. |
| `src/mintage/admin/spa.py` (modify) | Manifest and worker routes before the catch-all. |
| `src/mintage/insights/alerts.py` (modify) | `AlertThresholds`, thresholds parameter. |
| `src/mintage/insights/rows.py`, `tools.py`, `admin/insights_api.py`, `admin/settings_api.py`, `store/settings.py` (modify) | Stored thresholds everywhere; thresholds API. |
| `src/mintage/store/notify_repo.py` (create) | Devices, sent keys, queue. |
| `src/mintage/store/repo.py` (modify) | `last_sync_runs`. |
| `src/mintage/notify/push.py` (create) | Allowlist, subscription validation, sender, `PushService`. |
| `src/mintage/notify/settings.py` (create) | `NotifySettings`, parse/validate, load/save. |
| `src/mintage/notify/content.py` (create) | Notification text and URLs. |
| `src/mintage/notify/triggers.py` (create) | Candidates: alerts, over-limit, connection, bills, digest. |
| `src/mintage/notify/schedule.py` (create) | Quiet hours, due times, week keys. |
| `src/mintage/notify/engine.py` (create) | `Notifier`, `notify_loop`. |
| `src/mintage/admin/notifications_api.py` (create) | Status, devices, test, settings. |
| `src/mintage/admin/deps.py`, `app.py`, `sync.py`, `webhook.py`, `gmail/service.py`, `logging_setup.py` (modify) | Wiring and hooks. |
| `web/index.html`, `web/vite.config.ts`, `web/package.json`, `web/tsconfig*.json`, `web/pwa-assets.config.ts` (modify/create) | PWA build. |
| `web/public/assets/icons-v1/*` (create) | SVG mark and generated PNG icons. |
| `web/src/sw.ts`, `web/src/sw-routes.ts` (+ test) (create) | The worker and its pure route matcher. |
| `web/src/lib/pwa.ts`, `web/src/lib/push.ts` (create) | Standalone detection, registration, subscribing. |
| `web/scripts/bundle-size.mjs` (+ test) (create) | Build-size check. |
| `web/src/App.tsx`, `components/Layout.tsx`, `pages/OverviewPage.tsx`, `pages/LoginPage.tsx` (modify) | Lazy routes, Suspense, remember checkbox, nav link. |
| `web/src/pages/NotificationsPage.tsx` (+ test) (create) | Settings → Notifications. |
| `web/src/lib/api.ts`, `web/src/lib/types.ts` (modify) | New calls and types. |
| `Dockerfile`, `README.md`, `.env.example`, spec (modify) | Build check, docs. |
| `tests/push_fakes.py` (create) | Fake sender, fixtures, helpers. |

---

### Task 1: Config, VAPID keys script, notification tables and dependencies

**Files:**
- Modify: `pyproject.toml`
- Create: `src/mintage/notify/__init__.py` (one line: `"""Push notifications."""`)
- Create: `src/mintage/notify/vapid.py`
- Modify: `src/mintage/config.py`
- Modify: `src/mintage/store/schema.py`
- Test: `tests/test_config.py` (append), `tests/test_vapid.py` (create), `tests/test_notify_schema.py` (create)

**Interfaces:**
- Produces: `vapid.b64url(raw: bytes) -> str`, `vapid.b64url_decode(text: str) -> bytes`
  (raises `VapidKeyError`), `vapid.generate_keys() -> tuple[str, str]` (private, public),
  `vapid.public_from_private(private_b64: str) -> str`, `vapid.main() -> None`,
  `VapidKeyError(ValueError)`; `Settings.vapid_public_key: str`, `Settings.vapid_private_key: str`,
  `Settings.vapid_subject: str`, `Settings.push_enabled -> bool`; tables `schema.push_devices`,
  `schema.notifications_sent`, `schema.notification_queue` (columns below).

- [ ] **Step 1: Add the dependencies and the console script**

`pyproject.toml`: add to `dependencies` (keep the list's order, append at the end):

```toml
  "pywebpush>=2.5,<3",
  "tzdata>=2025.1",
```

and under `[project.scripts]`:

```toml
mintage-vapid-keys = "mintage.notify.vapid:main"
```

Run: `.venv/bin/pip install -e ".[dev]"`
Then: `.venv/bin/python -c "import inspect, pywebpush; print(inspect.signature(pywebpush.webpush))"`
Expected: the signature includes `ttl`, `headers`, `timeout` and `requests_session`. Task 6 relies
on these four; if a name differs in the installed version, note the actual name for Task 6.

- [ ] **Step 2: Write the failing tests**

Append to `tests/test_config.py` (add `from mintage.notify.vapid import generate_keys` to the
imports; `pytest`, `ConfigError` and `load_settings` are already imported there):

```python
def vapid(env, **override):
    private, public = generate_keys()
    return {**env, "VAPID_PUBLIC_KEY": public, "VAPID_PRIVATE_KEY": private,
            "VAPID_SUBJECT": "mailto:owner@example.com", **override}


def test_push_is_optional(env):
    s = load_settings(env)
    assert s.push_enabled is False and s.vapid_public_key == ""


def test_vapid_settings_enable_push(env):
    full = vapid(env)
    s = load_settings(full)
    assert s.push_enabled is True
    assert s.vapid_public_key == full["VAPID_PUBLIC_KEY"]
    assert s.vapid_subject == "mailto:owner@example.com"
    assert load_settings(vapid(env, VAPID_SUBJECT="https://mintage.example.com")).push_enabled


@pytest.mark.parametrize("missing", ["VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT"])
def test_vapid_settings_need_all_three(env, missing):
    with pytest.raises(ConfigError, match="VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT"):
        load_settings(vapid(env, **{missing: ""}))


def test_vapid_settings_are_validated(env):
    _, other_public = generate_keys()
    with pytest.raises(ConfigError, match="doesn't match"):
        load_settings(vapid(env, VAPID_PUBLIC_KEY=other_public))
    with pytest.raises(ConfigError, match="VAPID_PRIVATE_KEY"):
        load_settings(vapid(env, VAPID_PRIVATE_KEY="not a key!"))
    with pytest.raises(ConfigError, match="VAPID_SUBJECT"):
        load_settings(vapid(env, VAPID_SUBJECT="http://insecure.example"))
```

Create `tests/test_vapid.py`:

```python
import tomllib
from pathlib import Path

import pytest

from mintage.notify import vapid


def test_generated_keys_have_the_web_push_shapes():
    private, public = vapid.generate_keys()
    assert "=" not in private + public
    assert len(vapid.b64url_decode(private)) == 32
    raw_public = vapid.b64url_decode(public)
    assert len(raw_public) == 65 and raw_public[0] == 4  # uncompressed P-256 point
    assert vapid.public_from_private(private) == public


@pytest.mark.parametrize("bad", ["", "abc", "x" * 42 + "!", vapid.b64url(b"\0" * 32),
                                 vapid.b64url(b"\1" * 31)])
def test_public_from_private_rejects_bad_keys(bad):
    with pytest.raises(vapid.VapidKeyError):
        vapid.public_from_private(bad)


def test_main_prints_env_lines(capsys):
    vapid.main()
    lines = capsys.readouterr().out.splitlines()
    public = next(line for line in lines if line.startswith("VAPID_PUBLIC_KEY="))
    private = next(line for line in lines if line.startswith("VAPID_PRIVATE_KEY="))
    assert vapid.public_from_private(private.split("=", 1)[1]) == public.split("=", 1)[1]


def test_console_script_is_declared():
    data = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    assert data["project"]["scripts"]["mintage-vapid-keys"] == "mintage.notify.vapid:main"
```

Create `tests/test_notify_schema.py`:

```python
from sqlalchemy import inspect


def columns(engine, table):
    return {c["name"] for c in inspect(engine).get_columns(table)}


def test_notification_tables_exist(engine):
    assert columns(engine, "push_devices") == {
        "id", "session_id", "name", "endpoint", "keys_enc", "types", "created_at",
        "last_success_at", "failures", "disabled_reason"}
    assert columns(engine, "notifications_sent") == {"key", "type", "sent_at", "delivered"}
    assert columns(engine, "notification_queue") == {"id", "key", "type", "payload", "due_at"}
```

- [ ] **Step 3: Run them to confirm they fail**

Run: `.venv/bin/pytest tests/test_config.py tests/test_vapid.py tests/test_notify_schema.py -q`
Expected: FAIL (`ModuleNotFoundError: mintage.notify`, `push_enabled` missing, no tables).

- [ ] **Step 4: Implement `src/mintage/notify/vapid.py`**

Create `src/mintage/notify/__init__.py` with `"""Push notifications."""`, then:

```python
"""VAPID keys for Web Push: P-256, base64url without padding.

`mintage-vapid-keys` prints a new pair as .env lines. Run it once per deployment:
    docker compose run --rm mintage mintage-vapid-keys
"""

from __future__ import annotations

import base64
import binascii
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_B64URL = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


class VapidKeyError(ValueError):
    """A VAPID key isn't base64url P-256 of the right length."""


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not _B64URL.fullmatch(text):
        raise VapidKeyError("not base64url")
    bare = text.rstrip("=")
    try:
        return base64.urlsafe_b64decode(bare + "=" * (-len(bare) % 4))
    except (binascii.Error, ValueError):
        raise VapidKeyError("not base64url") from None


def _public_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)


def generate_keys() -> tuple[str, str]:
    """A new (private, public) pair: raw 32-byte scalar and 65-byte uncompressed point."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    return b64url(private), b64url(_public_bytes(key))


def public_from_private(private_b64: str) -> str:
    raw = b64url_decode(private_b64)
    if len(raw) != 32:
        raise VapidKeyError("a VAPID private key is 32 bytes")
    try:
        key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    except ValueError:
        raise VapidKeyError("not a valid P-256 private key") from None
    return b64url(_public_bytes(key))


def main() -> None:
    private, public = generate_keys()
    print(f"VAPID_PUBLIC_KEY={public}")
    print(f"VAPID_PRIVATE_KEY={private}")
    print("# Also set VAPID_SUBJECT to a mailto: address or your BASE_URL (https://...).")
```

- [ ] **Step 5: Config**

`src/mintage/config.py`: add `from mintage.notify.vapid import VapidKeyError, public_from_private`
to the imports. After `REQUIRED`:

```python
VAPID_KEYS = ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT")
```

Append three fields at the end of `Settings` (after `google_client_secret`) and a property:

```python
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = ""

    @property
    def push_enabled(self) -> bool:
        return bool(self.vapid_public_key)
```

Add before `load_settings`:

```python
def _validate_vapid(public: str, private: str, subject: str) -> None:
    try:
        derived = public_from_private(private)
    except VapidKeyError:
        raise ConfigError("VAPID_PRIVATE_KEY is not a base64url P-256 private key") from None
    if derived != public.rstrip("="):
        raise ConfigError("VAPID_PUBLIC_KEY doesn't match VAPID_PRIVATE_KEY"
                          " (generate a pair with mintage-vapid-keys)")
    if not subject.startswith(("mailto:", "https://")):
        raise ConfigError("VAPID_SUBJECT must be a mailto: or https:// URL")
```

In `load_settings`, after the Google block:

```python
    vapid = {k: env.get(k, "").strip() for k in VAPID_KEYS}
    if any(vapid.values()) and not all(vapid.values()):
        raise ConfigError(
            "Set all of VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT, or none")
    if all(vapid.values()):
        _validate_vapid(vapid["VAPID_PUBLIC_KEY"], vapid["VAPID_PRIVATE_KEY"],
                        vapid["VAPID_SUBJECT"])
```

and pass to `Settings(...)`:

```python
        vapid_public_key=vapid["VAPID_PUBLIC_KEY"].rstrip("="),
        vapid_private_key=vapid["VAPID_PRIVATE_KEY"],
        vapid_subject=vapid["VAPID_SUBJECT"],
```

- [ ] **Step 6: Schema**

`src/mintage/store/schema.py`, after `dismissed_alerts`:

```python
push_devices = Table(
    "push_devices", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("session_id", Integer),  # admin_sessions.id that subscribed it, if any
    Column("name", String, nullable=False),  # derived from the User-Agent, e.g. "iPhone · Safari"
    Column("endpoint", Text, nullable=False, unique=True),
    Column("keys_enc", Text, nullable=False),  # Fernet: JSON {"p256dh": ..., "auth": ...}
    Column("types", Text, nullable=False),  # JSON list of enabled notification types
    Column("created_at", String, nullable=False),
    Column("last_success_at", String),
    Column("failures", Integer, nullable=False, default=0),
    Column("disabled_reason", String),  # shown in Settings; NULL = active
)

notifications_sent = Table(
    "notifications_sent", metadata,
    Column("key", String, primary_key=True),  # e.g. "alert:large:<txn id>", "digest:2026-W49"
    Column("type", String, nullable=False),
    Column("sent_at", String, nullable=False),
    Column("delivered", Boolean, nullable=False),  # False: baseline, muted or type turned off
)

notification_queue = Table(
    "notification_queue", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String, nullable=False),
    Column("type", String, nullable=False),
    Column("payload", Text, nullable=False),  # JSON of the message
    Column("due_at", String, nullable=False),  # when quiet hours end
)
```

`init_db`'s `metadata.create_all` creates them on existing databases.

- [ ] **Step 7: Run the tests**

Run: `.venv/bin/pytest tests/test_config.py tests/test_vapid.py tests/test_notify_schema.py -q && .venv/bin/ruff check src tests`
Expected: PASS, no lint errors. Also run `.venv/bin/mintage-vapid-keys` once and check it
prints the two lines and the comment.

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml src/mintage/notify src/mintage/config.py src/mintage/store/schema.py tests/test_config.py tests/test_vapid.py tests/test_notify_schema.py
git commit -m "feat(push): optional VAPID settings, key generator and notification tables" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Remembered sessions and devices

**Files:**
- Modify: `src/mintage/store/schema.py` (`admin_sessions` columns)
- Modify: `src/mintage/admin/sessions.py`
- Modify: `src/mintage/admin/auth_routes.py`
- Create: `src/mintage/admin/devices_api.py`
- Modify: `src/mintage/app.py` (register the devices API)
- Create: `web/src/lib/pwa.ts`
- Modify: `web/src/pages/LoginPage.tsx`, `web/src/pages/LoginPage.test.tsx`
- Test: `tests/test_admin_auth.py` (append), `tests/test_devices_api.py` (create)

**Interfaces:**
- Consumes: `schema.push_devices` (Task 1).
- Produces: `AdminSession(id_hash: str, csrf_token: str, id: int | None = None, remembered: bool = False)`;
  `REMEMBER_IDLE_TTL = timedelta(days=30)`, `REMEMBER_ABSOLUTE_TTL = timedelta(days=90)`;
  `device_name(user_agent: str | None) -> str`;
  `SessionStore.create(*, remember: bool = False, device: str | None = None) -> tuple[str, AdminSession]`;
  `SessionStore.remembered_sessions() -> list[dict]` (keys `id`, `name`, `created_at`, `last_used_at`);
  `SessionStore.destroy_by_id(session_id: int) -> bool`, `SessionStore.destroy(raw)` and the expiry
  path of `SessionStore.lookup` all also delete `push_devices` with that `session_id`;
  `SessionStore.sweep_expired() -> int` (deletes expired sessions and push devices whose session
  is gone; called hourly by Task 9's clock loop); `SESSION_ID_KEY = "admin_session_id"` (the
  `meta` counter);
  `register_devices_api(mcp, deps) -> None` with `GET /admin/api/devices` →
  `{"devices": [{id, name, created_at, last_used_at, current}]}` and
  `POST /admin/api/devices/{id}/sign-out` → `{"ok": true, "signed_out_current": bool}` (404 `unknown_device`);
  web `isStandalone(): boolean` and `WORKER_URL` in `web/src/lib/pwa.ts`.

- [ ] **Step 1: Write the failing backend tests**

Append to `tests/test_admin_auth.py` (add `from mintage.admin.sessions import device_name` to the
imports):

```python
IPHONE_APP = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15"
              " (KHTML, like Gecko) Mobile/15E148")


def login_remembered(client, remember="1"):
    r = client.get(f"/admin/login/github?remember={remember}", follow_redirects=False)
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    return client.get("/admin/callback", params={"code": "abc", "state": state},
                      headers={"user-agent": IPHONE_APP}, follow_redirects=False)


def session_cookie(r):
    return next(h for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE))


def test_remember_round_trips_through_oauth(settings, engine, cipher, clock):
    client, deps = build(settings, engine, cipher, clock, FakeGitHub())
    r = login_remembered(client)
    cookie = session_cookie(r)
    assert "Max-Age=7776000" in cookie  # 90 days
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    assert [d["name"] for d in deps.sessions.remembered_sessions()] == ["iPhone · Safari"]


def test_plain_login_is_not_remembered(settings, engine, cipher, clock):
    client, deps = build(settings, engine, cipher, clock, FakeGitHub())
    assert "Max-Age=28800" in session_cookie(login(client))  # 8 hours
    assert "Max-Age=28800" in session_cookie(login_remembered(client, remember="yes"))
    assert deps.sessions.remembered_sessions() == []


def test_remembered_session_lifetimes(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    login_remembered(client)
    for _ in range(3):  # used every 29 days: still in at day 87
        clock.now += timedelta(days=29)
        assert client.get("/admin").text == "in"
    clock.now += timedelta(days=4)  # day 91: past the 90-day limit although used 4 days ago
    assert client.get("/admin").text == "out"
    login_remembered(client)
    clock.now += timedelta(days=30)  # 30 days unused
    assert client.get("/admin").text == "out"


@pytest.mark.parametrize("ua,name", [
    (IPHONE_APP, "iPhone · Safari"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like"
     " Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "iPhone · Safari"),
    ("Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko)"
     " Chrome/131.0 Mobile Safari/537.36", "Android · Chrome"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"
     " Version/18.1 Safari/605.1.15", "Mac · Safari"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
     " Chrome/131.0 Safari/537.36 Edg/131.0", "Windows · Edge"),
    ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "Linux · Firefox"),
    ("", "Device · Browser"),
    (None, "Device · Browser"),
    ("<script>" + "x" * 5000, "Device · Browser"),
])
def test_device_name_never_keeps_the_raw_user_agent(ua, name):
    assert device_name(ua) == name
```

Also change the last test in that file, `test_session_ids_stored_hashed`, to check the new
fields:

```python
def test_session_ids_stored_hashed(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    raw, session = store.create()
    assert session.id_hash != raw and len(session.id_hash) == 64
    assert session.id == 1 and session.remembered is False
    assert store.lookup(raw) == session
    assert store.lookup("nope") is None and store.lookup(None) is None
    _, second = store.create(remember=True, device="Mac · Safari")
    assert second.id == 2 and second.remembered is True


def test_session_ids_are_never_reused(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    store.create()
    _, top = store.create()
    assert store.destroy_by_id(top.id) is True  # delete the highest id
    _, again = store.create()
    assert again.id == 3


PUSH_ROW = {"name": "x", "keys_enc": "k", "types": "[]", "failures": 0,
            "created_at": "2026-11-29T00:00:00+00:00"}


def add_push(engine, session_id, n=1):
    from mintage.store.schema import push_devices
    with engine.begin() as c:
        c.execute(push_devices.insert().values(
            session_id=session_id, endpoint=f"https://fcm.googleapis.com/fcm/send/{session_id}-{n}",
            **PUSH_ROW))


def push_sessions(engine):
    from sqlalchemy import select

    from mintage.store.schema import push_devices
    with engine.connect() as c:
        return sorted(c.execute(select(push_devices.c.session_id)).scalars(),
                      key=lambda v: (v is None, v))


def test_logout_and_expiry_delete_the_sessions_push_devices(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    raw_a, a = store.create()
    raw_b, b = store.create()
    _, kept = store.create(remember=True, device="iPhone · Safari")
    for sid in (a.id, b.id, kept.id):
        add_push(engine, sid)
    store.destroy(raw_a)  # what /admin/api/logout calls
    assert push_sessions(engine) == [b.id, kept.id]
    clock.now += timedelta(minutes=31)  # b is idle-expired; lookup notices and cleans up
    assert store.lookup(raw_b) is None
    assert push_sessions(engine) == [kept.id]


def test_sweep_removes_expired_sessions_nobody_looked_up(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    raw_tab, tab = store.create()
    raw_phone, phone = store.create(remember=True, device="iPhone · Safari")
    add_push(engine, tab.id)
    add_push(engine, phone.id)
    add_push(engine, None)  # orphan: no session at all
    clock.now += timedelta(hours=9)  # past the tab's 8 h limit, never looked up again
    assert store.sweep_expired() == 1
    assert push_sessions(engine) == [phone.id]
    assert store.lookup(raw_phone) is not None
    clock.now += timedelta(days=31)  # the phone, unused for 30 days, goes too
    assert store.sweep_expired() == 1
    assert push_sessions(engine) == []
```

Create `tests/test_devices_api.py`:

```python
from datetime import UTC, datetime

import pytest
from fastmcp import FastMCP
from sqlalchemy import select
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.devices_api import register_devices_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.store.schema import push_devices
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
def ctx(settings, engine, cipher):
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, lambda: NOW),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=lambda: NOW)
    mcp = FastMCP("t")
    register_devices_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, me = deps.sessions.create(remember=True, device="iPhone · Safari")
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, me


def h(session):
    return {"origin": "https://testserver", "x-csrf-token": session.csrf_token}


def add_push_row(engine, session_id):
    with engine.begin() as c:
        c.execute(push_devices.insert().values(
            session_id=session_id, name="x", keys_enc="k", types="[]", failures=0,
            endpoint=f"https://fcm.googleapis.com/fcm/send/{session_id}",
            created_at="2026-12-06T00:00:00+00:00"))


def test_lists_remembered_devices_and_marks_this_one(ctx):
    client, deps, _ = ctx
    deps.sessions.create(remember=True, device="Mac · Safari")
    deps.sessions.create()  # a browser-tab session is not a remembered device
    devices = client.get("/admin/api/devices").json()["devices"]
    assert {(d["name"], d["current"]) for d in devices} == {
        ("iPhone · Safari", True), ("Mac · Safari", False)}
    assert set(devices[0]) == {"id", "name", "created_at", "last_used_at", "current"}


def test_sign_out_removes_the_session_and_its_push_device(ctx, engine):
    client, deps, me = ctx
    raw_other, other = deps.sessions.create(remember=True, device="Mac · Safari")
    add_push_row(engine, other.id)
    add_push_row(engine, me.id)
    r = client.post(f"/admin/api/devices/{other.id}/sign-out", headers=h(me))
    assert r.status_code == 200 and r.json() == {"ok": True, "signed_out_current": False}
    assert deps.sessions.lookup(raw_other) is None
    with engine.connect() as c:
        assert list(c.execute(select(push_devices.c.session_id)).scalars()) == [me.id]
    assert client.post("/admin/api/devices/999/sign-out", headers=h(me)).status_code == 404


def test_sign_out_needs_csrf_and_a_session(ctx):
    client, _, me = ctx
    assert client.post(f"/admin/api/devices/{me.id}/sign-out").status_code == 403
    client.cookies.clear()
    assert client.get("/admin/api/devices").status_code == 401


def test_signing_out_this_device_clears_the_cookie(ctx):
    client, _, me = ctx
    r = client.post(f"/admin/api/devices/{me.id}/sign-out", headers=h(me))
    assert r.json() == {"ok": True, "signed_out_current": True}
    assert "Max-Age=0" in r.headers["set-cookie"]
    assert client.get("/admin/api/devices").status_code == 401
```

- [ ] **Step 2: Run them to confirm they fail**

Run: `.venv/bin/pytest tests/test_admin_auth.py tests/test_devices_api.py -q`
Expected: FAIL (`device_name` import error, `create()` has no `remember`, no devices module).

- [ ] **Step 3: Schema columns**

`src/mintage/store/schema.py`, `admin_sessions` becomes:

```python
admin_sessions = Table(
    "admin_sessions", metadata,
    Column("id_hash", String, primary_key=True),
    Column("csrf_token", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("last_seen_at", String, nullable=False),
    Column("expires_at", String, nullable=False),
    # Added later, so nullable (init_db adds them to existing databases):
    Column("id", Integer),  # surrogate id for the devices API; NULL on rows from before
    Column("remembered", Boolean),  # NULL reads as False
    Column("device_name", String),  # e.g. "iPhone · Safari", never the raw User-Agent
)
```

- [ ] **Step 4: Sessions**

Replace `src/mintage/admin/sessions.py` with:

```python
"""Admin browser sessions. Only SHA-256 hashes of session IDs are stored.

Ordinary sessions last 30 minutes idle / 8 hours. A "remembered" session (signing in from the
installed app with "Remember this device") lasts 30 days idle / 90 days."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine, Integer, String, cast, delete, select, update

from mintage.clock import iso, parse_iso, utcnow
from mintage.store import dialect
from mintage.store.schema import admin_sessions, meta, push_devices

SESSION_COOKIE = "__Host-mintage_admin"
LOGIN_COOKIE = "__Host-mintage_login"
ABSOLUTE_TTL = timedelta(hours=8)
IDLE_TTL = timedelta(minutes=30)
REMEMBER_ABSOLUTE_TTL = timedelta(days=90)
REMEMBER_IDLE_TTL = timedelta(days=30)
SESSION_ID_KEY = "admin_session_id"  # monotonic counter in `meta`; ids are never reused

# First match wins. Android before Linux (Android user agents also say Linux).
_PLATFORMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
              ("Macintosh", "Mac"), ("Windows", "Windows"), ("Linux", "Linux"))
# Edge and Chrome before Safari: their user agents also say Safari.
_BROWSERS = (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
             ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))


@dataclass(frozen=True)
class AdminSession:
    id_hash: str
    csrf_token: str
    id: int | None = None
    remembered: bool = False


def hash_session_id(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def device_name(user_agent: str | None) -> str:
    """A short label like "iPhone · Safari". Only fixed words come out, never UA text."""
    ua = user_agent or ""
    platform = next((name for token, name in _PLATFORMS if token in ua), "Device")
    browser = next((name for token, name in _BROWSERS if token in ua), None)
    if browser is None:  # the installed iOS app's user agent has no browser token
        browser = "Safari" if platform in ("iPhone", "iPad") else "Browser"
    return f"{platform} · {browser}"


def _ttls(remembered: bool) -> tuple[timedelta, timedelta]:
    return ((REMEMBER_IDLE_TTL, REMEMBER_ABSOLUTE_TTL) if remembered
            else (IDLE_TTL, ABSOLUTE_TTL))


def _expired(row, now: datetime) -> bool:
    idle, _ = _ttls(bool(row.remembered))
    return now >= parse_iso(row.expires_at) or now - parse_iso(row.last_seen_at) >= idle


def _next_session_id(conn: Connection) -> int:
    """Bumps the counter with this transaction's first write, so concurrent sign-ins
    serialize on SQLite's write lock and no id is ever handed out twice."""
    dialect.insert_ignore(conn, meta, key=["key"], row={"key": SESSION_ID_KEY, "value": "0"})
    conn.execute(update(meta).where(meta.c.key == SESSION_ID_KEY)
                 .values(value=cast(cast(meta.c.value, Integer) + 1, String)))
    return int(conn.execute(select(meta.c.value).where(meta.c.key == SESSION_ID_KEY)).scalar_one())


def _delete_sessions(conn: Connection, where) -> int:
    """Deletes sessions and the push devices they subscribed (a device lives as long as its
    session)."""
    ids = [i for i in conn.execute(select(admin_sessions.c.id).where(where)).scalars()
           if i is not None]
    gone = conn.execute(delete(admin_sessions).where(where)).rowcount
    if ids:
        conn.execute(delete(push_devices).where(push_devices.c.session_id.in_(ids)))
    return gone


class SessionStore:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utcnow) -> None:
        self._engine = engine
        self._clock = clock

    def create(self, *, remember: bool = False,
               device: str | None = None) -> tuple[str, AdminSession]:
        raw = secrets.token_urlsafe(32)
        now = self._clock()
        _, absolute = _ttls(remember)
        with self._engine.begin() as conn:
            session = AdminSession(hash_session_id(raw), secrets.token_urlsafe(32),
                                   _next_session_id(conn), remember)
            conn.execute(admin_sessions.insert().values(
                id_hash=session.id_hash, csrf_token=session.csrf_token, created_at=iso(now),
                last_seen_at=iso(now), expires_at=iso(now + absolute), id=session.id,
                remembered=remember, device_name=device))
        return raw, session

    def lookup(self, raw: str | None) -> AdminSession | None:
        if not raw:
            return None
        id_hash = hash_session_id(raw)
        now = self._clock()
        with self._engine.begin() as conn:
            row = conn.execute(
                select(admin_sessions).where(admin_sessions.c.id_hash == id_hash)).first()
            if row is None:
                return None
            if _expired(row, now):
                _delete_sessions(conn, admin_sessions.c.id_hash == id_hash)
                return None
            conn.execute(update(admin_sessions).where(admin_sessions.c.id_hash == id_hash)
                         .values(last_seen_at=iso(now)))
            return AdminSession(row.id_hash, row.csrf_token, row.id, bool(row.remembered))

    def remembered_sessions(self) -> list[dict]:
        """Live remembered sessions, most recently used first."""
        now = self._clock()
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(admin_sessions).where(admin_sessions.c.remembered.is_(True),
                                             admin_sessions.c.id.is_not(None))
                .order_by(admin_sessions.c.last_seen_at.desc(), admin_sessions.c.id.desc())
            ).all()
        return [{"id": r.id, "name": r.device_name or "Unknown device",
                 "created_at": r.created_at, "last_used_at": r.last_seen_at}
                for r in rows
                if now < parse_iso(r.expires_at)
                and now - parse_iso(r.last_seen_at) < REMEMBER_IDLE_TTL]

    def destroy_by_id(self, session_id: int) -> bool:
        """Signs a device out: deletes the session and every push device it subscribed."""
        with self._engine.begin() as conn:
            return _delete_sessions(conn, admin_sessions.c.id == session_id) > 0

    def destroy(self, raw: str | None) -> None:
        """Logout: the session and its push devices go."""
        if raw:
            with self._engine.begin() as conn:
                _delete_sessions(conn, admin_sessions.c.id_hash == hash_session_id(raw))

    def sweep_expired(self) -> int:
        """Deletes sessions that expired without being looked up again, and push devices whose
        session no longer exists. Returns how many sessions went. Run hourly by the clock loop."""
        now = self._clock()
        with self._engine.begin() as conn:
            rows = conn.execute(select(admin_sessions)).all()
            stale = [r.id_hash for r in rows if _expired(r, now)]
            gone = _delete_sessions(conn, admin_sessions.c.id_hash.in_(stale)) if stale else 0
            live = select(admin_sessions.c.id).where(admin_sessions.c.id.is_not(None))
            conn.execute(delete(push_devices).where(
                (push_devices.c.session_id.is_(None)) | push_devices.c.session_id.not_in(live)))
        return gone
```

- [ ] **Step 5: The remember flag through OAuth**

`src/mintage/admin/auth_routes.py`:
- import: `from mintage.admin.sessions import (ABSOLUTE_TTL, LOGIN_COOKIE, REMEMBER_ABSOLUTE_TTL, SESSION_COOKIE, device_name)`.
- in `login`, before `cookie = jwt.encode(...)`, add
  `remember = request.query_params.get("remember") == "1"` and add `"remember": remember` to
  the JWT claims dict.
- in `callback`, replace the block from `raw_session, _ = deps.sessions.create()` to the
  `set_cookie` call with:

```python
        remember = data.get("remember") is True
        raw_session, _ = deps.sessions.create(
            remember=remember, device=device_name(request.headers.get("user-agent")))
        ttl = REMEMBER_ABSOLUTE_TTL if remember else ABSOLUTE_TTL
        resp = RedirectResponse("/admin", status_code=303)
        resp.set_cookie(SESSION_COOKIE, raw_session, max_age=int(ttl.total_seconds()),
                        secure=True, httponly=True, samesite="lax", path="/")
```

  and change the success log to
  `log.info("admin login", extra={"event": "admin_login", "reason": "remembered" if remember else "browser"})`.

- [ ] **Step 6: Devices API**

Create `src/mintage/admin/devices_api.py`:

```python
"""Remembered devices (Settings → Notifications → Devices): list them and sign one out."""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.admin.sessions import SESSION_COOKIE

log = logging.getLogger("mintage.admin")


def register_devices_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/devices", methods=["GET"])
    async def list_devices(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        devices = deps.sessions.remembered_sessions()
        return JSONResponse({"devices": [{**d, "current": d["id"] == guard.id}
                                         for d in devices]})

    @mcp.custom_route("/admin/api/devices/{session_id:int}/sign-out", methods=["POST"])
    async def sign_out(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        session_id = request.path_params["session_id"]
        if not deps.sessions.destroy_by_id(session_id):
            return json_error(404, "unknown_device")
        log.info("device signed out", extra={"event": "admin_device"})
        current = session_id == guard.id
        resp = JSONResponse({"ok": True, "signed_out_current": current})
        if current:
            resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True,
                               samesite="lax")
        return resp
```

`src/mintage/app.py`: import `register_devices_api` and call `register_devices_api(mcp, deps)`
right after `register_email_api(mcp, deps)`.

- [ ] **Step 7: Run the backend tests**

Run: `.venv/bin/pytest tests/test_admin_auth.py tests/test_devices_api.py tests/test_app.py -q`
Expected: PASS. Then run the whole suite (`.venv/bin/pytest -q`): other tests that call
`SessionStore.create()` still pass, because its arguments are keyword-only with defaults.
`/admin/api/logout` (in `admin/api.py`) already calls `deps.sessions.destroy`, so logout now
removes that session's push devices with no change there.

- [ ] **Step 8: Write the failing web test**

`web/src/pages/LoginPage.test.tsx`: add `import userEvent from "@testing-library/user-event";`
and, inside `describe("LoginPage", ...)`:

```tsx
  function stubStandalone(on: boolean) {
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({
      matches: on, addEventListener() {}, removeEventListener() {},
    }));
  }

  it("offers Remember this device, ticked, only in the installed app", async () => {
    stubStandalone(true);
    renderAt("/login");
    const box = screen.getByRole("checkbox", { name: "Remember this device" });
    const link = screen.getByRole("link", { name: /sign in with github/i });
    expect(box).toBeChecked();
    expect(link).toHaveAttribute("href", "/admin/login/github?remember=1");
    await userEvent.click(box);
    expect(link).toHaveAttribute("href", "/admin/login/github");
  });

  it("doesn't offer it in a browser tab", () => {
    stubStandalone(false);
    renderAt("/login");
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByRole("link", { name: /sign in with github/i }))
      .toHaveAttribute("href", "/admin/login/github");
  });
```

(`renderAt` stubs `fetch` with `vi.stubGlobal`; the file's `afterEach(() => vi.unstubAllGlobals())`
also removes the `matchMedia` stub.)

Run: `cd web && npx vitest run src/pages/LoginPage.test.tsx`
Expected: FAIL (no checkbox).

- [ ] **Step 9: Implement the checkbox**

Create `web/src/lib/pwa.ts`:

```ts
/** Where the service worker is served (a server route outside the immutable /admin/assets/). */
export const WORKER_URL = "/admin/sw.js";

/** True in the installed app (home-screen PWA), false in a browser tab. */
export function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean };
  if (nav.standalone === true) return true; // iOS Safari's own flag
  return typeof window.matchMedia === "function"
    && window.matchMedia("(display-mode: standalone)").matches;
}
```

`web/src/pages/LoginPage.tsx`:
- imports: `import { useEffect, useId, useState } from "react";`,
  `import { Checkbox } from "@/components/ui/checkbox";`, `import { isStandalone } from "@/lib/pwa";`.
- at the top of `LoginPage()` add:

```tsx
  const [standalone] = useState(isStandalone);
  const [remember, setRemember] = useState(true);
  const rememberId = useId();
  const href = standalone && remember ? `${GITHUB_START}?remember=1` : GITHUB_START;
```

- change the sign-in anchor to `<a href={href}>`, and insert between the note and the button:

```tsx
        {standalone && (
          <div className="mt-7">
            <div className="flex items-center gap-2.5">
              <Checkbox id={rememberId} checked={remember}
                        onCheckedChange={(v) => setRemember(v === true)} />
              <label htmlFor={rememberId} className="text-[0.95rem]">Remember this device</label>
            </div>
            <p className="mt-1.5 pl-7 text-sm text-muted-ink">
              Stay signed in on this phone for 30 days after you last use Mintage. You&apos;ll
              sign in with GitHub again at least every 90 days.
            </p>
          </div>
        )}
```

(If the `Checkbox` in `components/ui/checkbox.tsx` doesn't forward `id`, wrap it so the label's
`htmlFor` reaches the Radix button; check the file first.)

- [ ] **Step 10: Run the web tests and types**

Run: `cd web && npx vitest run && npx tsc -b --noEmit`
Expected: PASS.

- [ ] **Step 11: Commit**

```bash
git add src/mintage/store/schema.py src/mintage/admin/sessions.py src/mintage/admin/auth_routes.py src/mintage/admin/devices_api.py src/mintage/app.py tests/test_admin_auth.py tests/test_devices_api.py web/src/lib/pwa.ts web/src/pages/LoginPage.tsx web/src/pages/LoginPage.test.tsx
git commit -m "feat(admin): remember this device from the installed app; devices list and sign-out" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 3: PWA shell (manifest, worker, icons, registration)

**Files:**
- Modify: `src/mintage/admin/spa.py`
- Create: `web/public/assets/icons-v1/mintage.svg` and the generated PNGs
- Create: `web/pwa-assets.config.ts`
- Modify: `web/index.html`, `web/vite.config.ts`, `web/package.json` (via npm), `web/tsconfig.json`, `web/tsconfig.app.json`
- Create: `web/tsconfig.sw.json`, `web/src/sw-routes.ts`, `web/src/sw-routes.test.ts`, `web/src/sw.ts`
- Modify: `web/src/lib/pwa.ts`, `web/src/main.tsx`
- Test: `tests/test_app.py` (append), `tests/test_pwa_assets.py` (create)

**Interfaces:**
- Consumes: `WORKER_URL` (Task 2).
- Produces: `GET /admin/manifest.webmanifest` and `GET /admin/sw.js` (both `cache-control: no-cache`);
  `spa.MANIFEST: dict`, `spa.ICONS = "/admin/assets/icons-v1"`; icon files
  `pwa-192x192.png`, `pwa-512x512.png`, `maskable-icon-512x512.png`, `apple-touch-icon-180x180.png`;
  `sw-routes.ts`: `type Route = "asset" | "shell" | "network"`,
  `routeFor(url: URL, origin: string, method: string, mode: string): Route`,
  `safeTarget(raw: unknown, origin: string): string`,
  `cacheName(entries: { url: string; revision: string | null }[]): string`, `CACHE_PREFIX`;
  `registerServiceWorker(): void` in `lib/pwa.ts`. The build writes `web_dist/sw.js`.

- [ ] **Step 1: Write the failing Python tests**

Append to `tests/test_app.py`:

```python
def test_manifest_route(client):
    r = client.get("/admin/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["content-security-policy"] == ADMIN_CSP
    m = r.json()
    assert (m["name"], m["short_name"], m["display"]) == ("Mintage", "Mintage", "standalone")
    assert (m["start_url"], m["scope"]) == ("/admin/dashboard", "/admin/")
    assert m["theme_color"] == "#f4f7f2" and m["background_color"] == "#f4f7f2"
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in m["icons"]}
    assert sizes == {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")}
    assert all(i["src"].startswith("/admin/assets/icons-v1/") for i in m["icons"])


def test_worker_route_is_not_swallowed_by_the_spa(client, dist):
    assert client.get("/admin/sw.js").status_code == 404  # not built: no index.html fallback
    (dist / "sw.js").write_text("self.addEventListener('push', () => {});")
    r = client.get("/admin/sw.js")
    assert r.status_code == 200 and "addEventListener" in r.text
    assert "javascript" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["content-security-policy"] == ADMIN_CSP
```

Create `tests/test_pwa_assets.py`:

```python
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "web" / "public" / "assets" / "icons-v1"


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", head[16:24])


@pytest.mark.parametrize("name,size", [
    ("pwa-192x192.png", 192), ("pwa-512x512.png", 512), ("maskable-icon-512x512.png", 512),
    ("apple-touch-icon-180x180.png", 180)])
def test_icons_are_committed(name, size):
    assert png_size(ICONS / name) == (size, size)


def test_index_html_links_the_manifest_and_icons():
    html = (ROOT / "web" / "index.html").read_text()
    for needle in ('rel="manifest" href="%BASE_URL%manifest.webmanifest"',
                   'rel="apple-touch-icon" href="%BASE_URL%assets/icons-v1/apple-touch-icon-180x180.png"',
                   '<meta name="theme-color" content="#f4f7f2"',
                   '<meta name="apple-mobile-web-app-capable" content="yes"'):
        assert needle in html, needle
```

Run: `.venv/bin/pytest tests/test_app.py tests/test_pwa_assets.py -q`
Expected: FAIL (manifest route returns the SPA, icons missing).

- [ ] **Step 2: Manifest and worker routes**

`src/mintage/admin/spa.py`: add these module constants after `NOT_BUILT`:

```python
ICONS = "/admin/assets/icons-v1"
PAPER = "#f4f7f2"  # --paper in web/src/globals.css (light theme)
MANIFEST = {
    "id": "/admin/", "name": "Mintage", "short_name": "Mintage",
    "start_url": "/admin/dashboard", "scope": "/admin/", "display": "standalone",
    "theme_color": PAPER, "background_color": PAPER,
    "icons": [
        {"src": f"{ICONS}/pwa-192x192.png", "sizes": "192x192", "type": "image/png"},
        {"src": f"{ICONS}/pwa-512x512.png", "sizes": "512x512", "type": "image/png"},
        {"src": f"{ICONS}/maskable-icon-512x512.png", "sizes": "512x512", "type": "image/png",
         "purpose": "maskable"},
    ],
}
# The manifest and worker must be re-checked on every launch, or a deploy would never reach
# the installed app. They live outside /admin/assets/, which is cached immutably for a year.
NO_CACHE = {"cache-control": "no-cache"}
```

In `register_spa`, after `index = dist / "index.html"` add `worker = dist / "sw.js"`, and before
the two `mcp.custom_route(...)(spa)` lines (registration order decides which route wins):

```python
    async def manifest(request: Request):
        return JSONResponse(MANIFEST, media_type="application/manifest+json", headers=NO_CACHE)

    async def service_worker(request: Request):
        if not worker.is_file():
            return Response(status_code=404)
        return FileResponse(worker, media_type="text/javascript", headers=NO_CACHE)

    mcp.custom_route("/admin/manifest.webmanifest", methods=["GET"])(manifest)
    mcp.custom_route("/admin/sw.js", methods=["GET"])(service_worker)
```

Update the module docstring to: `"""Serves the built React admin app at /admin, plus its PWA
manifest and service worker. Registered last, so API/login routes win."""`

- [ ] **Step 3: Icons**

Run: `cd web && npm install -D vite-plugin-pwa@^1.3.0 @vite-pwa/assets-generator@^1.0.0`

Create `web/public/assets/icons-v1/mintage.svg` (the sign-in page's coin: a ring and an M, in the
treasury and paper colours; everything sits inside the maskable safe zone):

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <rect width="512" height="512" fill="#1e5c45"/>
  <circle cx="256" cy="256" r="168" fill="none" stroke="#f4f7f2" stroke-width="20"/>
  <path d="M176 336V184l80 104 80-104v152" fill="none" stroke="#f4f7f2" stroke-width="28"
        stroke-linecap="round" stroke-linejoin="round"/>
</svg>
```

Create `web/pwa-assets.config.ts`:

```ts
import { defineConfig, minimal2023Preset } from "@vite-pwa/assets-generator/config";

// One-off: `npx pwa-assets-generator` writes the PNGs next to the SVG; they are committed.
// The mark fills its square, so maskable and Apple icons need no padding or white backdrop.
export default defineConfig({
  preset: {
    ...minimal2023Preset,
    maskable: { ...minimal2023Preset.maskable, padding: 0, resizeOptions: { background: "#1e5c45" } },
    apple: { ...minimal2023Preset.apple, padding: 0, resizeOptions: { background: "#1e5c45" } },
  },
  images: ["public/assets/icons-v1/mintage.svg"],
});
```

Run: `cd web && npx pwa-assets-generator && rm -f public/assets/icons-v1/favicon.ico public/assets/icons-v1/pwa-64x64.png && ls public/assets/icons-v1`
Expected: `apple-touch-icon-180x180.png maskable-icon-512x512.png mintage.svg pwa-192x192.png pwa-512x512.png`.
Open the 512 PNG to check it looks like the SVG.

- [ ] **Step 4: `index.html` metadata**

In `web/index.html`, after the `robots` meta, add:

```html
    <link rel="manifest" href="%BASE_URL%manifest.webmanifest" />
    <link rel="icon" type="image/png" sizes="192x192" href="%BASE_URL%assets/icons-v1/pwa-192x192.png" />
    <link rel="apple-touch-icon" href="%BASE_URL%assets/icons-v1/apple-touch-icon-180x180.png" />
    <meta name="theme-color" content="#f4f7f2" media="(prefers-color-scheme: light)" />
    <meta name="theme-color" content="#101a15" media="(prefers-color-scheme: dark)" />
    <meta name="apple-mobile-web-app-capable" content="yes" />
    <meta name="mobile-web-app-capable" content="yes" />
    <meta name="apple-mobile-web-app-title" content="Mintage" />
    <meta name="apple-mobile-web-app-status-bar-style" content="default" />
```

Run: `.venv/bin/pytest tests/test_app.py tests/test_pwa_assets.py -q`
Expected: PASS.

- [ ] **Step 5: Write the failing worker routing tests**

Create `web/src/sw-routes.test.ts`:

```ts
import { describe, expect, it } from "vitest";
import { cacheName, routeFor, safeTarget } from "./sw-routes";

const O = "https://mintage.test";
const route = (path: string, mode = "cors", method = "GET") =>
  routeFor(new URL(path, O), O, method, mode);

describe("routeFor", () => {
  it("caches hashed assets and serves the page shell", () => {
    expect(route("/admin/assets/index-3dTk9V3B.js")).toBe("asset");
    expect(route("/admin/assets/icons-v1/pwa-192x192.png")).toBe("asset");
    expect(route("/admin/dashboard", "navigate")).toBe("shell");
    expect(route("/admin", "navigate")).toBe("shell");
    expect(route("/admin/settings/notifications?x=1", "navigate")).toBe("shell");
  });

  it.each([
    "/admin/api/overview", "/admin/api/alerts?include_dismissed=1", "/admin/api",
    "/admin/login", "/admin/login/github?remember=1", "/admin/callback?code=x&state=y",
    "/admin/google/callback", "/admin/manifest.webmanifest", "/admin/sw.js",
    "/mcp", "/mcp/x", "/auth/callback", "/admin/assets/../api/overview",
  ])("never caches %s", (path) => {
    expect(route(path, "navigate")).toBe("network");
    expect(route(path)).toBe("network");
  });

  it("leaves other origins, other methods and non-admin pages alone", () => {
    expect(routeFor(new URL("https://cdn.plaid.com/link.js"), O, "GET", "no-cors")).toBe("network");
    expect(route("/admin/assets/a.js", "cors", "POST")).toBe("network");
    expect(route("/healthz", "navigate")).toBe("network");
    expect(route("/administrator", "navigate")).toBe("network");
    expect(route("/admin/dashboard")).toBe("network"); // fetch(), not a navigation
  });
});

describe("safeTarget", () => {
  it("keeps same-origin /admin/ paths", () => {
    expect(safeTarget("/admin/recurring", O)).toBe(`${O}/admin/recurring`);
    expect(safeTarget("/admin/dashboard#worth-a-look", O)).toBe(`${O}/admin/dashboard#worth-a-look`);
    expect(safeTarget(`${O}/admin/spending`, O)).toBe(`${O}/admin/spending`);
  });

  it.each([
    "https://evil.example/admin/x", "//evil.example/admin/x", "/mcp", "/admin", "javascript:alert(1)",
    "/admin/../mcp", "/admin/api/overview", "/admin/login", "/admin/login/github?remember=1",
    "/admin/callback?code=x", "/admin/google/callback", "/admin/sw.js", 42, null, undefined,
  ])("sends %s to the Overview", (raw) => {
    expect(safeTarget(raw, O)).toBe(`${O}/admin/dashboard`);
  });
});

describe("cacheName", () => {
  it("changes when the precache list changes", () => {
    const a = cacheName([{ url: "assets/a.js", revision: null }]);
    expect(a).toMatch(/^mintage-app-[0-9a-f]{8}$/);
    expect(cacheName([{ url: "assets/a.js", revision: null }])).toBe(a);
    expect(cacheName([{ url: "assets/b.js", revision: null }])).not.toBe(a);
    expect(cacheName([{ url: "index.html", revision: "1" }]))
      .not.toBe(cacheName([{ url: "index.html", revision: "2" }]));
  });
});
```

Run: `cd web && npx vitest run src/sw-routes.test.ts`
Expected: FAIL (module missing).

- [ ] **Step 6: The route matcher**

Create `web/src/sw-routes.ts`:

```ts
/** The service worker's routing rules, kept free of worker APIs so Vitest can check them. */

export type Route = "asset" | "shell" | "network";

/** Always straight to the server: financial data, sign-in, OAuth, MCP, and the PWA files. */
const NEVER_CACHED = [
  /^\/admin\/api(\/|$)/,
  /^\/admin\/login(\/|$)/,
  /^\/admin\/callback(\/|$)/,
  /^\/admin\/google(\/|$)/,
  /^\/admin\/manifest\.webmanifest$/,
  /^\/admin\/sw\.js$/,
  /^\/mcp(\/|$)/,
  /^\/auth(\/|$)/,
];

export function routeFor(url: URL, origin: string, method: string, mode: string): Route {
  if (method !== "GET" || url.origin !== origin) return "network";
  if (NEVER_CACHED.some((re) => re.test(url.pathname))) return "network";
  if (url.pathname.startsWith("/admin/assets/")) return "asset";
  const inApp = url.pathname === "/admin" || url.pathname.startsWith("/admin/");
  if (mode === "navigate" && inApp) return "shell";
  return "network";
}

const FALLBACK = "/admin/dashboard";

/** Where a notification tap may go: a same-origin /admin/ page (not an API, sign-in or OAuth
 * path), otherwise the Overview. */
export function safeTarget(raw: unknown, origin: string): string {
  if (typeof raw !== "string") return origin + FALLBACK;
  let url: URL;
  try {
    url = new URL(raw, origin);
  } catch {
    return origin + FALLBACK;
  }
  if (url.origin !== origin || !url.pathname.startsWith("/admin/")
      || NEVER_CACHED.some((re) => re.test(url.pathname))) {
    return origin + FALLBACK;
  }
  return url.href;
}

export const CACHE_PREFIX = "mintage-app-";

/** A cache name that changes whenever the precache list does (FNV-1a over urls and revisions). */
export function cacheName(entries: { url: string; revision: string | null }[]): string {
  let h = 0x811c9dc5;
  for (const e of entries) {
    for (const ch of `${e.url}@${e.revision ?? ""};`) {
      h ^= ch.charCodeAt(0);
      h = Math.imul(h, 0x01000193) >>> 0;
    }
  }
  return `${CACHE_PREFIX}${h.toString(16).padStart(8, "0")}`;
}
```

Run: `cd web && npx vitest run src/sw-routes.test.ts`
Expected: PASS.

- [ ] **Step 7: The worker**

Create `web/src/sw.ts`:

```ts
/// <reference lib="webworker" />
import { CACHE_PREFIX, cacheName, routeFor, safeTarget } from "./sw-routes";

type Entry = { url: string; revision: string | null };
// vite-plugin-pwa replaces self.__WB_MANIFEST with every hashed file in assets/ plus index.html.
declare let self: ServiceWorkerGlobalScope & { __WB_MANIFEST: Entry[] };

const MANIFEST = self.__WB_MANIFEST;
const CACHE = cacheName(MANIFEST);
const SHELL = new URL("index.html", self.location.href).href; // /admin/index.html
const PRECACHE = MANIFEST.map((e) => new URL(e.url, self.location.href).href);
const ICON = "/admin/assets/icons-v1/pwa-192x192.png";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(PRECACHE)));
});

// No skipWaiting: a new deploy's worker takes over on the next launch, and until then the old
// shell keeps working because the old hashed files it references stay in the old cache.
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((k) => k.startsWith(CACHE_PREFIX) && k !== CACHE).map((k) => caches.delete(k)),
  )));
});

async function cacheFirst(request: Request): Promise<Response> {
  const cache = await caches.open(CACHE);
  const hit = await cache.match(request);
  if (hit) return hit;
  const resp = await fetch(request);
  if (resp.ok) await cache.put(request, resp.clone());
  return resp;
}

/** The page shell at once from the cache, refreshed in the background. */
async function shell(event: FetchEvent): Promise<Response> {
  const cache = await caches.open(CACHE);
  const hit = await cache.match(SHELL);
  const refresh = fetch(SHELL, { cache: "no-store", credentials: "same-origin" })
    .then(async (resp) => {
      if (resp.ok) await cache.put(SHELL, resp.clone());
      return resp;
    });
  if (hit) {
    event.waitUntil(refresh.then(() => undefined, () => undefined));
    return hit;
  }
  return fetch(event.request);
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const route = routeFor(new URL(req.url), self.location.origin, req.method, req.mode);
  if (route === "asset") event.respondWith(cacheFirst(req));
  else if (route === "shell") event.respondWith(shell(event));
  // "network": no respondWith, so the browser fetches it as if there were no worker.
});

type Payload = { title?: unknown; body?: unknown; url?: unknown; tag?: unknown };

self.addEventListener("push", (event) => {
  let data: Payload = {};
  try {
    data = (event.data?.json() ?? {}) as Payload;
  } catch {
    data = {};
  }
  const title = typeof data.title === "string" && data.title ? data.title : "Mintage";
  event.waitUntil(self.registration.showNotification(title, {
    body: typeof data.body === "string" ? data.body : "",
    tag: typeof data.tag === "string" ? data.tag : undefined,
    icon: ICON,
    data: { url: safeTarget(data.url, self.location.origin) },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = safeTarget(event.notification.data?.url, self.location.origin);
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const open = windows.find((w) => new URL(w.url).pathname.startsWith("/admin"));
    if (open) {
      await open.focus();
      try {
        await open.navigate(target);
        return;
      } catch {
        // navigate() rejects for a window this worker doesn't control: open a new one instead.
      }
    }
    await self.clients.openWindow(target);
  })());
});
```

Create `web/tsconfig.sw.json`:

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "lib": ["ES2022", "WebWorker"],
    "module": "ESNext",
    "moduleResolution": "bundler",
    "strict": true,
    "noEmit": true,
    "skipLibCheck": true,
    "types": []
  },
  "include": ["src/sw.ts", "src/sw-routes.ts"]
}
```

`web/tsconfig.json` becomes:

```json
{ "files": [], "references": [{ "path": "./tsconfig.app.json" }, { "path": "./tsconfig.node.json" }, { "path": "./tsconfig.sw.json" }] }
```

`web/tsconfig.app.json`: add `"exclude": ["src/sw.ts"]` after `"include"` (the DOM and
WebWorker libraries conflict, so the worker has its own config).

- [ ] **Step 8: Build the worker with vite-plugin-pwa**

`web/vite.config.ts`: add `import { VitePWA } from "vite-plugin-pwa";` and change `plugins` to:

```ts
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      // Our own worker source (src/sw.ts); the plugin only injects the precache list.
      strategies: "injectManifest",
      srcDir: "src",
      filename: "sw.ts",
      injectRegister: false, // registered in src/lib/pwa.ts
      manifest: false, // served by the server at /admin/manifest.webmanifest
      injectManifest: {
        globPatterns: ["index.html", "assets/**/*.{js,css,woff2,png}"],
      },
      devOptions: { enabled: false },
    }),
  ],
```

Add `"/admin/manifest.webmanifest": backend,` to `server.proxy`.

- [ ] **Step 9: Register the worker**

`web/tsconfig.app.json`: add `"vite/client"` to `types` so `import.meta.env` type-checks
(without it `tsc` fails with TS2339 on `import.meta.env.PROD`):

```json
    "types": ["vite/client", "vitest/globals", "@testing-library/jest-dom"],
```

Append to `web/src/lib/pwa.ts`:

```ts
/** Installs the worker that caches the app's own code. Production builds only. */
export function registerServiceWorker(): void {
  if (!import.meta.env.PROD || !("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register(WORKER_URL, { scope: "/admin/" }).catch(() => undefined);
  });
}
```

`web/src/main.tsx`: import `registerServiceWorker` from `./lib/pwa` and call it after
`initTheme();`.

- [ ] **Step 10: Build and check the output**

Run: `cd web && npx vitest run && npx tsc -b --noEmit && npm run build`
Then:
`ls ../src/mintage/web_dist/sw.js && grep -c "assets/index-" ../src/mintage/web_dist/sw.js && ! grep -q "__WB_MANIFEST" ../src/mintage/web_dist/sw.js && grep -o '<link rel="manifest"[^>]*>' ../src/mintage/web_dist/index.html`
Expected: `sw.js` exists, the precache list names the hashed bundle, no unreplaced
`__WB_MANIFEST`, and the manifest link reads `href="/admin/manifest.webmanifest"`. If `vite
build` complains it can't resolve the manifest link, add the `vite-ignore` attribute to that
`<link>` and rebuild.

Smoke-test the real app: `.venv/bin/pytest -q` (all pass), then start Mintage locally and open
`/admin` in Chrome: DevTools → Application shows the manifest with three icons and an activated
worker for scope `/admin/`; Network shows `/admin/api/*` requests never served "(from
ServiceWorker)".

- [ ] **Step 11: Commit**

```bash
git add src/mintage/admin/spa.py tests/test_app.py tests/test_pwa_assets.py web/index.html web/vite.config.ts web/package.json web/package-lock.json web/pwa-assets.config.ts web/public/assets/icons-v1 web/tsconfig.json web/tsconfig.app.json web/tsconfig.sw.json web/src/sw.ts web/src/sw-routes.ts web/src/sw-routes.test.ts web/src/lib/pwa.ts web/src/main.tsx
git commit -m "feat(web): installable app with manifest, icons and a code-only service worker" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Bundle splitting and the build-size check

**Files:**
- Modify: `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/pages/OverviewPage.tsx`
- Modify: `web/vite.config.ts`, `web/package.json` (`build` script), `Dockerfile`
- Create: `web/scripts/bundle-size.mjs`, `web/scripts/bundle-size.test.mjs`
- Modify: `web/src/App.test.tsx` (and any test that now needs `findBy…`)

**Interfaces:**
- Produces: `bundle-size.mjs` exports `BUDGET_BYTES = 506_250`, `OVERVIEW`, `LOGIN`,
  `initialFiles(manifest, entries) -> string[]`, `check(dist) -> { total, problems }`; CLI
  `node scripts/bundle-size.mjs <dist>` exits 1 on a problem. Build output has a `charts-*.js`
  chunk and `.vite/manifest.json`.

- [ ] **Step 1: Write the failing check tests**

Create `web/scripts/bundle-size.test.mjs`:

```js
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { BUDGET_BYTES, check, initialFiles, OVERVIEW } from "./bundle-size.mjs";

const MANIFEST = {
  "index.html": { file: "assets/index-a.js", isEntry: true, imports: ["_react-b.js"],
    dynamicImports: ["src/pages/OverviewPage.tsx"] },
  "_react-b.js": { file: "assets/react-b.js" },
  "src/pages/OverviewPage.tsx": { file: "assets/OverviewPage-c.js", isDynamicEntry: true,
    imports: ["_react-b.js", "_shared-d.js"],
    dynamicImports: ["src/components/overview/NetWorthPanel.tsx"] },
  "_shared-d.js": { file: "assets/shared-d.js", css: ["assets/shared-d.css"] },
  "src/components/overview/NetWorthPanel.tsx": { file: "assets/NetWorthPanel-e.js",
    isDynamicEntry: true, imports: ["_charts-f.js"] },
  "_charts-f.js": { file: "assets/charts-f.js" },
};

function dist(manifest, sizes) {
  const dir = mkdtempSync(path.join(os.tmpdir(), "mintage-dist-"));
  mkdirSync(path.join(dir, ".vite"));
  mkdirSync(path.join(dir, "assets"));
  writeFileSync(path.join(dir, ".vite", "manifest.json"), JSON.stringify(manifest));
  for (const chunk of Object.values(manifest)) {
    writeFileSync(path.join(dir, chunk.file), "x".repeat(sizes[chunk.file] ?? 1000));
  }
  return dir;
}

describe("initialFiles", () => {
  it("follows static imports only", () => {
    expect(initialFiles(MANIFEST, OVERVIEW)).toEqual([
      "assets/OverviewPage-c.js", "assets/index-a.js", "assets/react-b.js", "assets/shared-d.js",
    ]);
  });

  it("fails loudly on an entry the build doesn't have", () => {
    expect(() => initialFiles({}, ["index.html"])).toThrow(/not in the build manifest/);
  });
});

describe("check", () => {
  it("passes under the budget and ignores lazy chunks", () => {
    const { total, problems } = check(dist(MANIFEST, { "assets/charts-f.js": BUDGET_BYTES }));
    expect(problems).toEqual([]);
    expect(total).toBe(4000);
  });

  it("fails over the budget", () => {
    const { problems } = check(dist(MANIFEST, { "assets/react-b.js": BUDGET_BYTES }));
    expect(problems[0]).toMatch(/Overview loads \d+ bytes/);
  });

  it("fails when the sign-in page would load chart code or charts aren't split out", () => {
    const leaky = { ...MANIFEST, "index.html": { ...MANIFEST["index.html"],
      imports: ["_react-b.js", "_charts-f.js"] } };
    expect(check(dist(leaky, {})).problems.join("\n")).toMatch(/sign-in page loads chart code/);
    const { "_charts-f.js": _, ...noCharts } = MANIFEST;
    const merged = { ...noCharts, "src/components/overview/NetWorthPanel.tsx":
      { file: "assets/NetWorthPanel-e.js", isDynamicEntry: true } };
    expect(check(dist(merged, {})).problems.join("\n")).toMatch(/no separate charts chunk/);
  });
});
```

Run: `cd web && npx vitest run scripts/bundle-size.test.mjs`
Expected: FAIL (module missing).

- [ ] **Step 2: The check script**

Create `web/scripts/bundle-size.mjs`:

```js
// Build-size check: the JavaScript needed to show the Overview must stay at most half of the
// single 1,012,500-byte bundle from before route splitting, and the sign-in page must load no
// chart code. Run after `vite build`: node scripts/bundle-size.mjs <outDir>
import { readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const BUDGET_BYTES = 506_250;
export const OVERVIEW = ["index.html", "src/pages/OverviewPage.tsx"];
export const LOGIN = ["index.html"];

/** JS files loaded up front for these manifest entries: each one plus its static imports. */
export function initialFiles(manifest, entries) {
  const seen = new Set();
  const files = new Set();
  const visit = (key) => {
    if (seen.has(key)) return;
    seen.add(key);
    const chunk = manifest[key];
    if (!chunk) throw new Error(`${key} is not in the build manifest`);
    files.add(chunk.file);
    for (const dep of chunk.imports ?? []) visit(dep);
  };
  entries.forEach(visit);
  return [...files].filter((f) => f.endsWith(".js")).sort();
}

const isCharts = (file) => path.basename(file).startsWith("charts-");

export function check(dist) {
  const manifest = JSON.parse(readFileSync(path.join(dist, ".vite", "manifest.json"), "utf8"));
  const overview = initialFiles(manifest, OVERVIEW);
  const total = overview.reduce((n, f) => n + statSync(path.join(dist, f)).size, 0);
  const problems = [];
  if (total > BUDGET_BYTES) {
    problems.push(`Overview loads ${total} bytes of JavaScript up front (budget ${BUDGET_BYTES}):`
      + ` ${overview.join(", ")}`);
  }
  const loginCharts = initialFiles(manifest, LOGIN).filter(isCharts);
  if (loginCharts.length) problems.push(`The sign-in page loads chart code: ${loginCharts.join(", ")}`);
  if (!Object.values(manifest).some((c) => isCharts(c.file))) {
    problems.push("The build has no separate charts chunk (see manualChunks in vite.config.ts).");
  }
  return { total, problems };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const { total, problems } = check(process.argv[2] ?? "../src/mintage/web_dist");
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(1);
  }
  console.log(`Bundle size OK: Overview loads ${total} bytes of JavaScript (budget ${BUDGET_BYTES}).`);
}
```

Run: `cd web && npx vitest run scripts/bundle-size.test.mjs`
Expected: PASS.

- [ ] **Step 3: Split the bundle**

`web/vite.config.ts`, `build` becomes (the old `chunkSizeWarningLimit` and its comment go):

```ts
  build: {
    outDir: path.resolve(__dirname, "../src/mintage/web_dist"),
    emptyOutDir: true,
    manifest: true, // .vite/manifest.json, read by scripts/bundle-size.mjs
    modulePreload: { polyfill: false }, // keeps the build free of inline scripts (CSP)
    rollupOptions: {
      output: {
        manualChunks(id) {
          // React and the small packages recharts shares with the app first: otherwise Rollup
          // pulls them into the charts chunk, and the entry then imports charts statically.
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler|react-is|use-sync-external-store|clsx)[\\/]/.test(id)) {
            return "react";
          }
          // Recharts and its dependencies in one chunk that only chart pages and panels load.
          if (/[\\/]node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor|internmap|decimal\.js-light|es-toolkit|immer|reselect|@reduxjs[\\/]toolkit|react-redux|redux|redux-thunk)[\\/]/.test(id)) {
            return "charts";
          }
          return undefined;
        },
      },
    },
  },
```

Replace `web/src/App.tsx`'s page imports with lazy ones (the sign-in page and the layout stay
in the entry chunk):

```tsx
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { Toaster } from "@/components/ui/sonner";
import { Layout } from "@/components/Layout";
import { LoginPage } from "@/pages/LoginPage";

// One chunk per page, so a visit downloads only the page it shows.
const OverviewPage = lazy(() => import("@/pages/OverviewPage").then((m) => ({ default: m.OverviewPage })));
const SpendingPage = lazy(() => import("@/pages/SpendingPage").then((m) => ({ default: m.SpendingPage })));
const CategoryPage = lazy(() => import("@/pages/CategoryPage").then((m) => ({ default: m.CategoryPage })));
const RecurringPage = lazy(() => import("@/pages/RecurringPage").then((m) => ({ default: m.RecurringPage })));
const InvestmentsPage = lazy(() => import("@/pages/InvestmentsPage").then((m) => ({ default: m.InvestmentsPage })));
const MerchantPage = lazy(() => import("@/pages/MerchantPage").then((m) => ({ default: m.MerchantPage })));
const TransactionsPage = lazy(() => import("@/pages/TransactionsPage").then((m) => ({ default: m.TransactionsPage })));
const BanksPage = lazy(() => import("@/pages/BanksPage").then((m) => ({ default: m.BanksPage })));
const AccountsPage = lazy(() => import("@/pages/AccountsPage").then((m) => ({ default: m.AccountsPage })));
const EmailPage = lazy(() => import("@/pages/EmailPage").then((m) => ({ default: m.EmailPage })));
const HistoryPage = lazy(() => import("@/pages/HistoryPage").then((m) => ({ default: m.HistoryPage })));
const SettingsPage = lazy(() => import("@/pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));
```

(The rest of the file, `queryClient`, `AppRoutes` and `App`, stays as it is.)

`web/src/components/Layout.tsx`: add `Suspense` to the `react` import and wrap the outlet
(currently `<Outlet />` inside `<main>`):

```tsx
          <Suspense fallback={<p className="text-muted-ink">Loading…</p>}>
            <Outlet />
          </Suspense>
```

`web/src/pages/OverviewPage.tsx`: replace the two static panel imports with lazy ones and wrap
their use (they are the only Overview code that needs recharts):

```tsx
import { lazy, Suspense } from "react";
// ...other imports unchanged, minus CashFlowPanel and NetWorthPanel...

// The two chart panels load recharts after the rest of the Overview has rendered.
const NetWorthPanel = lazy(() =>
  import("@/components/overview/NetWorthPanel").then((m) => ({ default: m.NetWorthPanel })));
const CashFlowPanel = lazy(() =>
  import("@/components/overview/CashFlowPanel").then((m) => ({ default: m.CashFlowPanel })));

function ChartLoading() {
  return <p className="text-muted-ink">Loading chart…</p>;
}
```

and where the page renders them:

```tsx
        <Suspense fallback={<ChartLoading />}><NetWorthPanel /></Suspense>
        <Suspense fallback={<ChartLoading />}><CashFlowPanel block={main} periodStart={start} /></Suspense>
```

Check with `grep -rn "recharts\|NetWorthPanel\|CashFlowPanel" src/pages/OverviewPage.tsx src/components/overview/shared.tsx src/components/Layout.tsx`:
the only matches must be the lazy imports above. If `shared.tsx` imports recharts, move that
piece into the panel that uses it.

- [ ] **Step 4: Run the check in the build and the Dockerfile**

`web/package.json`: `"build": "tsc -b && vite build && node scripts/bundle-size.mjs ../src/mintage/web_dist"`.

`Dockerfile`, the `web` stage's `RUN` becomes:

```dockerfile
RUN npx vitest run && npx tsc -b && npx vite build --outDir /web/dist --emptyOutDir \
    && node scripts/bundle-size.mjs /web/dist
```

- [ ] **Step 5: Fix tests that now render a tick later**

`web/src/App.test.tsx`, the routing test becomes async:

```tsx
  ])("%s renders its page inside the layout", async (url, title) => {
    renderAt(url);
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
  });
```

Run: `cd web && npx vitest run`
For any other failure caused by lazy loading (an element that is now inside a lazy page or
chart panel), change that `getBy…` to `await findBy…`; the expected content stays the same.

- [ ] **Step 6: Build and check the size**

Run: `cd web && npx tsc -b --noEmit && npm run build`
Expected: the build ends with `Bundle size OK: Overview loads N bytes of JavaScript (budget 506250).`
(the reviewer measured about 472,400), `ls ../src/mintage/web_dist/assets/charts-*.js` lists one
file (about 449 KB), and the sign-in page loads only `index-*.js` and `react-*.js`. If the check
fails, it prints the files Overview loads up front. A `charts-` file there (or on the sign-in
page) usually means a package shared by recharts and the app landed in the charts chunk, so the
entry imports that chunk statically: find which with
`grep -o 'from"./charts-[^"]*"' ../src/mintage/web_dist/assets/index-*.js` and the shared module
names in the charts chunk, then add that package to the `react` rule (it must come before the
charts rule). Only if that isn't it, look for a static `recharts` import in Overview's path
(`grep -rln "recharts" src`).

- [ ] **Step 7: Commit**

```bash
git add web/src web/scripts web/vite.config.ts web/package.json Dockerfile
git commit -m "perf(web): lazy pages and chart panels, charts chunk, Overview size budget" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Shared alert thresholds

**Files:**
- Modify: `src/mintage/insights/alerts.py`
- Modify: `src/mintage/store/settings.py`
- Modify: `src/mintage/insights/rows.py` (`alert_list`)
- Modify: `src/mintage/tools.py` (`unusual_activity_impl`)
- Modify: `src/mintage/admin/insights_api.py` (`/admin/api/alerts`)
- Modify: `src/mintage/admin/settings_api.py` (thresholds API)
- Test: `tests/test_alerts.py`, `tests/test_settings_api.py`, `tests/test_insights_api.py`, `tests/test_insight_tools.py` (append)

**Interfaces:**
- Produces: `alerts.AlertThresholds(large_factor: float = 3.0, new_merchant_min_cents: int = 5000, duplicate_min_cents: int = 1000)`
  (frozen dataclass), `alerts.DEFAULT_THRESHOLDS`, `alerts.ThresholdsError(ValueError)`,
  `alerts.thresholds_from_dict(data: object, base: AlertThresholds = DEFAULT_THRESHOLDS) -> AlertThresholds`,
  `alerts.thresholds_to_dict(t) -> dict`;
  `alerts.find(txns, recurring_items, today, charges=None, thresholds=DEFAULT_THRESHOLDS)`;
  `store_settings.THRESHOLDS_KEY = "alert_thresholds"`, `store_settings.load_thresholds(conn) -> AlertThresholds`,
  `store_settings.save_thresholds(conn, t, now: str) -> None`;
  `rows.alert_list(conn, today, include_dismissed: bool, thresholds: AlertThresholds) -> dict`;
  `tools.unusual_checks(t: AlertThresholds) -> str`;
  `GET /admin/api/alert-thresholds` and `PUT /admin/api/alert-thresholds` →
  `{large_factor, new_merchant_min_cents, duplicate_min_cents, defaults: {...}}`.

- [ ] **Step 1: Write the failing tests**

`tests/test_alerts.py`: add `import pytest` and extend the alerts import to
`from mintage.insights.alerts import (DEFAULT_THRESHOLDS, AlertThresholds, ThresholdsError, find, thresholds_from_dict, thresholds_to_dict)`.
Append:

```python
# ---- thresholds ----------------------------------------------------------------

def test_default_thresholds_are_the_old_constants():
    assert DEFAULT_THRESHOLDS == AlertThresholds(3.0, 5_000, 1_000)


def test_thresholds_change_what_is_flagged():
    big = history() + [txn(ago(2), 9_000)]  # 2.25x the usual 40.00
    assert find(big, [], TODAY) == []
    loose = AlertThresholds(large_factor=2.0)
    assert kinds(find(big, [], TODAY, thresholds=loose)) == [("large", "Shell", 9_000)]

    first = [txn(ago(2), 3_000, merchant="Lamp Co")]
    assert find(first, [], TODAY) == []
    low = AlertThresholds(new_merchant_min_cents=2_500)
    assert kinds(find(first, [], TODAY, thresholds=low)) == [("new_merchant", "Lamp Co", 3_000)]

    pair = [txn(ago(3), 900, merchant="Cafe"), txn(ago(2), 900, merchant="Cafe")]
    assert find(pair, [], TODAY) == []
    small = AlertThresholds(duplicate_min_cents=500)
    assert kinds(find(pair, [], TODAY, thresholds=small)) == [("duplicate", "Cafe", 900)]


@pytest.mark.parametrize("data,message", [
    ({"large_factor": 1.4}, "between 1.5 and 20"),
    ({"large_factor": 21}, "between 1.5 and 20"),
    ({"large_factor": True}, "between 1.5 and 20"),
    ({"large_factor": "3"}, "between 1.5 and 20"),
    ({"large_factor": float("nan")}, "between 1.5 and 20"),
    ({"new_merchant_min_cents": -1}, "new-merchant minimum"),
    ({"new_merchant_min_cents": 1_000_001}, "new-merchant minimum"),
    ({"duplicate_min_cents": 10.5}, "duplicate minimum"),
    ("nope", "JSON object"),
])
def test_thresholds_are_validated(data, message):
    with pytest.raises(ThresholdsError, match=message):
        thresholds_from_dict(data)


def test_thresholds_round_trip_and_partial_updates():
    t = thresholds_from_dict({"large_factor": 2.5, "new_merchant_min_cents": 0,
                              "duplicate_min_cents": 1_000_000})
    assert thresholds_to_dict(t) == {"large_factor": 2.5, "new_merchant_min_cents": 0,
                                     "duplicate_min_cents": 1_000_000}
    assert thresholds_from_dict({}) == DEFAULT_THRESHOLDS
    assert thresholds_from_dict({"large_factor": 20}, base=t).new_merchant_min_cents == 0
```

Append to `tests/test_settings_api.py` (add imports `from mintage.insights.alerts import DEFAULT_THRESHOLDS`,
`from mintage.store import dialect`, `from mintage.store.schema import settings as settings_table`):

```python
def test_alert_thresholds_api(ctx):
    client, deps, session = ctx
    defaults = {"large_factor": 3.0, "new_merchant_min_cents": 5000, "duplicate_min_cents": 1000}
    assert client.get("/admin/api/alert-thresholds").json() == {**defaults, "defaults": defaults}
    hdrs = {"origin": "https://testserver", "x-csrf-token": session.csrf_token}
    r = client.put("/admin/api/alert-thresholds", headers=hdrs, json={
        "large_factor": 2.5, "new_merchant_min_cents": 10_000, "duplicate_min_cents": 1000})
    assert r.status_code == 200 and r.json()["large_factor"] == 2.5
    with deps.engine.connect() as c:
        assert store_settings.load_thresholds(c).new_merchant_min_cents == 10_000
    bad = client.put("/admin/api/alert-thresholds", headers=hdrs, json={"large_factor": 50})
    assert bad.status_code == 400 and "between 1.5 and 20" in bad.json()["error"]
    assert client.put("/admin/api/alert-thresholds", json={}).status_code == 403


def test_corrupt_stored_thresholds_fall_back_to_defaults(engine):
    with engine.begin() as c:
        dialect.upsert(c, settings_table, key=["key"], rows=[
            {"key": "alert_thresholds", "value": "{not json", "updated_at": NOW}])
    with engine.connect() as c:
        assert store_settings.load_thresholds(c) == DEFAULT_THRESHOLDS
```

Append to `tests/test_insights_api.py` (imports: `from mintage.insights.alerts import AlertThresholds`,
`from mintage.store import settings as store_settings`):

```python
def test_alerts_follow_stored_thresholds(ctx, engine):
    client, _ = ctx
    add_txns(engine, [plaid_txn(transaction_id="tools-1", date=date(2026, 11, 20), amount=75.0,
                                merchant_name="Acme Tools")])

    def keys():
        return {i["key"] for i in client.get("/admin/api/alerts").json()["items"]}

    assert "new_merchant:tools-1" in keys()
    with engine.begin() as c:
        store_settings.save_thresholds(c, AlertThresholds(new_merchant_min_cents=10_000), NOW)
    assert "new_merchant:tools-1" not in keys()
```

Append to `tests/test_insight_tools.py` (imports: `from mintage.insights.alerts import AlertThresholds`,
`from mintage.store import settings as store_settings`):

```python
def test_unusual_activity_follows_stored_thresholds(engine, seeded):
    with engine.begin() as c:
        repo.apply_sync(c, item_id=seeded, cursor="c3", now=SYNCED, modified=[], removed=[],
                        accounts=[plaid_account()],
                        added=[plaid_txn(transaction_id="tools-1", date=date(2026, 11, 25),
                                         amount=75.0, merchant_name="Acme Tools")])
        store_settings.save_thresholds(c, AlertThresholds(new_merchant_min_cents=10_000), SYNCED)
    with engine.connect() as c:
        out = tools.unusual_activity_impl(c, NOW)
    assert out["alerts"] == []
    assert "more than 3x the usual" in out["checks"]
    assert "first charge from a merchant ($100+)" in out["checks"]
```

Run: `.venv/bin/pytest tests/test_alerts.py tests/test_settings_api.py tests/test_insights_api.py tests/test_insight_tools.py -q`
Expected: FAIL (imports missing).

- [ ] **Step 2: Thresholds in `alerts.py`**

`src/mintage/insights/alerts.py`: add `import math` and `from dataclasses import dataclass`.
After the constants (they stay, as the defaults):

```python
LARGE_FACTOR_RANGE = (1.5, 20.0)
MIN_CENTS_RANGE = (0, 1_000_000)  # $0 to $10,000


class ThresholdsError(ValueError):
    """Thresholds outside their ranges; the message says which."""


@dataclass(frozen=True)
class AlertThresholds:
    """The owner's "unusual" settings, shared by Worth a look, unusual_activity and push."""
    large_factor: float = float(LARGE_FACTOR)
    new_merchant_min_cents: int = NEW_MERCHANT_MIN_CENTS
    duplicate_min_cents: int = DUPLICATE_MIN_CENTS


DEFAULT_THRESHOLDS = AlertThresholds()


def thresholds_from_dict(data: object,
                         base: AlertThresholds = DEFAULT_THRESHOLDS) -> AlertThresholds:
    """Validated thresholds; keys left out keep their value from `base`."""
    if not isinstance(data, dict):
        raise ThresholdsError("Send the thresholds as a JSON object.")
    factor = data.get("large_factor", base.large_factor)
    lo, hi = LARGE_FACTOR_RANGE
    if (isinstance(factor, bool) or not isinstance(factor, int | float)
            or not math.isfinite(factor) or not lo <= factor <= hi):
        raise ThresholdsError("The large-charge multiple must be between 1.5 and 20.")
    cents = {}
    for key, label in (("new_merchant_min_cents", "new-merchant minimum"),
                       ("duplicate_min_cents", "duplicate minimum")):
        value = data.get(key, getattr(base, key))
        if (isinstance(value, bool) or not isinstance(value, int)
                or not MIN_CENTS_RANGE[0] <= value <= MIN_CENTS_RANGE[1]):
            raise ThresholdsError(f"The {label} must be a whole number of cents from 0 to"
                                  " 1000000 ($0 to $10,000).")
        cents[key] = value
    return AlertThresholds(large_factor=float(factor), **cents)


def thresholds_to_dict(t: AlertThresholds) -> dict:
    return {"large_factor": t.large_factor, "new_merchant_min_cents": t.new_merchant_min_cents,
            "duplicate_min_cents": t.duplicate_min_cents}
```

Change `find`'s signature and the three uses of the constants:

```python
def find(txns: list[dict], recurring_items: list[dict], today: date,
         charges: list[dict] | None = None,
         thresholds: AlertThresholds = DEFAULT_THRESHOLDS) -> list[dict]:
```

- `if amount > LARGE_FACTOR * usual:` → `if amount > thresholds.large_factor * usual:`
- `if first_seen[merchant] is r and amount >= NEW_MERCHANT_MIN_CENTS:` → `... amount >= thresholds.new_merchant_min_cents:`
- `if merchant not in weekly and amount >= DUPLICATE_MIN_CENTS:` → `... amount >= thresholds.duplicate_min_cents:`

Add one sentence to `find`'s docstring: "`thresholds` are the owner's settings (defaults: the
constants above)."

- [ ] **Step 3: Store them**

`src/mintage/store/settings.py`: add `import json` and
`from mintage.insights.alerts import DEFAULT_THRESHOLDS, AlertThresholds, ThresholdsError, thresholds_from_dict, thresholds_to_dict`.
Append:

```python
THRESHOLDS_KEY = "alert_thresholds"


def load_thresholds(conn: Connection) -> AlertThresholds:
    raw = conn.execute(select(settings.c.value).where(settings.c.key == THRESHOLDS_KEY)).scalar()
    if raw is None:
        return DEFAULT_THRESHOLDS
    try:
        return thresholds_from_dict(json.loads(raw))
    except (ValueError, ThresholdsError):  # bad JSON is a ValueError too
        log.warning("stored alert thresholds invalid; using defaults",
                    extra={"event": "settings", "reason": "corrupt_thresholds"})
        return DEFAULT_THRESHOLDS


def save_thresholds(conn: Connection, t: AlertThresholds, now: str) -> None:
    dialect.upsert(conn, settings, key=["key"], rows=[
        {"key": THRESHOLDS_KEY, "value": json.dumps(thresholds_to_dict(t)), "updated_at": now}])
```

Update the module docstring to "Persists SpendingRules and AlertThresholds as validated JSON.
Corrupt data falls back to defaults."

- [ ] **Step 4: Every caller passes the stored thresholds**

`src/mintage/insights/rows.py`, `alert_list` becomes:

```python
def alert_list(conn: Connection, today: date, include_dismissed: bool,
               thresholds: alerts.AlertThresholds) -> dict:
    txns = _recurring_txns(conn, today)
    patterns = recurring.detect(txns, today)
    charges = recurring.detect(txns, today, store_settings.load_rules(conn))
    found = alerts.find(txns, patterns, today, charges, thresholds)
    dismissed = repo.dismissed_keys(conn)
    for it in found:
        it["dismissed"] = it["key"] in dismissed
    return {"items": [it for it in found if include_dismissed or not it["dismissed"]],
            "dismissed_count": sum(1 for it in found if it["dismissed"])}
```

`src/mintage/admin/insights_api.py`, in `alert_list` (the route), the body of the `with` block:

```python
        with deps.engine.connect() as conn:
            thresholds = store_settings.load_thresholds(conn)
            return JSONResponse(rows.alert_list(conn, deps.clock().date(), include, thresholds))
```

`src/mintage/tools.py`: add `from mintage.insights.alerts import AlertThresholds` and, above
`unusual_activity_impl`:

```python
def _dollars(cents: int) -> str:
    return f"${cents // 100}" if cents % 100 == 0 else f"${format_cents(cents)}"


def unusual_checks(t: AlertThresholds) -> str:
    """The `checks` text, from the owner's current thresholds."""
    return (f"Posted charges in the last 30 days: more than {t.large_factor:g}x the usual amount"
            " at that merchant (at least $20, 3+ earlier charges in 12 months); first charge"
            f" from a merchant ({_dollars(t.new_merchant_min_cents)}+); the same amount"
            f" ({_dollars(t.duplicate_min_cents)}+) at the same merchant on the same account"
            " within 2 days; a recurring charge whose price went up. Spending rules are not"
            " applied, except that price increases only cover charges that count as spending."
            " The owner sets these thresholds in Mintage.")
```

and in `unusual_activity_impl`:

```python
    thresholds = store_settings.load_thresholds(conn)
    found = rows.alert_list(conn, now.date(), include_dismissed, thresholds)
    return {
        "window_days": 30,
        "checks": unusual_checks(thresholds),
        # ...the rest unchanged...
```

(`format_cents` is already imported in `tools.py`; check, and import it from `mintage.money`
if not.)

- [ ] **Step 5: The thresholds API**

`src/mintage/admin/settings_api.py`: import
`from mintage.insights.alerts import DEFAULT_THRESHOLDS, AlertThresholds, ThresholdsError, thresholds_from_dict, thresholds_to_dict`.
Add a module function:

```python
def thresholds_payload(t: AlertThresholds) -> dict:
    return {**thresholds_to_dict(t), "defaults": thresholds_to_dict(DEFAULT_THRESHOLDS)}
```

and inside `register_settings_api`:

```python
    @mcp.custom_route("/admin/api/alert-thresholds", methods=["GET"])
    async def get_thresholds(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            return JSONResponse(thresholds_payload(store_settings.load_thresholds(conn)))

    @mcp.custom_route("/admin/api/alert-thresholds", methods=["PUT"])
    async def put_thresholds(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        try:
            body = await request.json()
        except ValueError:
            return json_error(400, "body must be JSON")
        with deps.engine.connect() as conn:
            current = store_settings.load_thresholds(conn)
        try:
            t = thresholds_from_dict(body, base=current)
        except ThresholdsError as exc:
            return json_error(400, str(exc))
        with deps.engine.begin() as conn:
            store_settings.save_thresholds(conn, t, iso(deps.clock()))
        log.info("alert thresholds saved", extra={"event": "settings"})
        return JSONResponse(thresholds_payload(t))
```

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check src tests`
Expected: PASS (the existing alerts, insights and tools tests still pass with the defaults).

- [ ] **Step 7: Commit**

```bash
git add src/mintage/insights/alerts.py src/mintage/insights/rows.py src/mintage/store/settings.py src/mintage/tools.py src/mintage/admin/insights_api.py src/mintage/admin/settings_api.py tests/test_alerts.py tests/test_settings_api.py tests/test_insights_api.py tests/test_insight_tools.py
git commit -m "feat(insights): owner-set alert thresholds shared by Worth a look and Claude" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Push storage and the push module

**Files:**
- Create: `src/mintage/store/notify_repo.py`
- Create: `src/mintage/notify/push.py`
- Modify: `src/mintage/logging_setup.py`
- Create: `tests/push_fakes.py`
- Test: `tests/test_notify_repo.py`, `tests/test_push.py` (create)

**Interfaces:**
- Consumes: tables from Task 1; `TokenCipher`.
- Produces (`notify_repo`, callers own the transaction): `TYPES = ("alerts", "connection", "bills", "digest")`,
  `count_devices(conn) -> int`,
  `upsert_device(conn, *, endpoint: str, keys_enc: str, name: str, session_id: int | None, now: str, types: list[str] | None = None) -> int`,
  `device_types(row) -> list[str]`, `list_devices(conn) -> list[RowMapping]`,
  `get_device(conn, device_id) -> RowMapping | None`, `active_devices(conn) -> list[RowMapping]`,
  `set_types(conn, device_id, types) -> bool`, `delete_device(conn, device_id) -> bool`,
  `record_success(conn, device_id, now) -> None`,
  `record_failure(conn, device_id, *, reason: str, limit: int) -> int`,
  `disable(conn, device_id, reason) -> None`,
  `existing_keys(conn, keys: Iterable[str]) -> set[str]`, `sent_keys(conn, prefix: str) -> set[str]`,
  `record_sent(conn, *, key: str, type_: str, now: str, delivered: bool) -> None`,
  `forget(conn, keys: Iterable[str]) -> int`,
  `enqueue(conn, *, key: str, type_: str, payload: dict, due_at: str) -> None`,
  `queued(conn) -> list[RowMapping]`, `delete_queued(conn, ids: list[int]) -> None`.
- Produces (`notify.push`): `Subscription(endpoint, p256dh, auth)`, `Message(type, title, body, url, tag)`
  (frozen dataclasses), `PushError(ValueError)`, `endpoint_allowed(endpoint: object) -> bool`,
  `parse_subscription(body: object) -> Subscription`, `payload(msg: Message) -> bytes`,
  `WebPushSender(private_key: str, subject: str).send(sub, data: bytes, *, ttl: int, urgency: str) -> int`,
  `PushService(engine, cipher, sender, clock=utcnow, executor=None)` with `.executor`,
  `.submit(fn, *args)`, `.encrypt_keys(sub) -> str`,
  `.deliver(msg, *, types: frozenset[str] | None = None) -> int`,
  `.deliver_to(device_id, msg) -> int`, `.close() -> None`; constants `TTL_SECONDS`,
  `TIMEOUT_SECONDS`, `MAX_FAILURES`, `URGENCY`, `TEST_MESSAGE`.
- Produces (tests): `tests/push_fakes.py` with `FakePushSender`, `Clock`, `subscription()`,
  `add_device()`, `vapid_env()`, constants `FCM`, `P256DH`, `AUTH`.

- [ ] **Step 1: Test fakes**

Create `tests/push_fakes.py`:

```python
"""A fake push service and helpers for notification tests. Nothing here touches the network."""

import json

from mintage.notify.push import Subscription
from mintage.notify.vapid import b64url, generate_keys
from mintage.store import notify_repo

P256DH = b64url(b"\x04" + bytes(range(1, 65)))  # 65-byte uncompressed point shape
AUTH = b64url(bytes(range(16)))
FCM = "https://fcm.googleapis.com/fcm/send/device-1"


class FakePushSender:
    """Records every send; answers with queued statuses, then 201."""

    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.sent: list[dict] = []

    def send(self, sub: Subscription, data: bytes, *, ttl: int, urgency: str) -> int:
        self.sent.append({"endpoint": sub.endpoint, "keys": (sub.p256dh, sub.auth),
                          "payload": json.loads(data), "ttl": ttl, "urgency": urgency})
        return self.statuses.pop(0) if self.statuses else 201

    @property
    def titles(self) -> list[str]:
        return [s["payload"]["title"] for s in self.sent]


class Clock:
    def __init__(self, now) -> None:
        self.now = now

    def __call__(self):
        return self.now


def subscription(endpoint: str = FCM, **extra) -> dict:
    return {"endpoint": endpoint, "keys": {"p256dh": P256DH, "auth": AUTH}, **extra}


def add_device(engine, cipher, *, endpoint: str = FCM, types=None, session_id=None,
               now: str = "2026-11-29T00:00:00+00:00") -> int:
    keys = cipher.encrypt(json.dumps({"p256dh": P256DH, "auth": AUTH}))
    with engine.begin() as c:
        return notify_repo.upsert_device(c, endpoint=endpoint, keys_enc=keys,
                                         name="iPhone · Safari", session_id=session_id, now=now,
                                         types=types)


def vapid_env(env: dict) -> dict:
    private, public = generate_keys()
    return {**env, "VAPID_PUBLIC_KEY": public, "VAPID_PRIVATE_KEY": private,
            "VAPID_SUBJECT": "mailto:owner@example.com"}
```

- [ ] **Step 2: Write the failing repository tests**

Create `tests/test_notify_repo.py`:

```python
from mintage.store import notify_repo
from tests.push_fakes import add_device

NOW = "2026-11-29T12:00:00+00:00"


def test_upsert_by_endpoint_updates_instead_of_duplicating(engine, cipher):
    first = add_device(engine, cipher, types=["bills"])
    with engine.begin() as c:
        notify_repo.record_failure(c, first, reason="r", limit=5)
        again = notify_repo.upsert_device(c, endpoint="https://fcm.googleapis.com/fcm/send/device-1",
                                          keys_enc="new", name="Mac · Safari", session_id=7,
                                          now=NOW)
    assert again == first
    with engine.connect() as c:
        row = notify_repo.get_device(c, first)
        assert notify_repo.count_devices(c) == 1
    assert (row["keys_enc"], row["name"], row["session_id"], row["failures"]) == (
        "new", "Mac · Safari", 7, 0)
    assert notify_repo.device_types(row) == ["bills"]  # kept when not given


def test_new_device_gets_every_type_and_failures_disable_at_the_limit(engine, cipher):
    device = add_device(engine, cipher)
    with engine.begin() as c:
        assert notify_repo.device_types(notify_repo.get_device(c, device)) == list(
            notify_repo.TYPES)
        for n in range(1, 6):
            assert notify_repo.record_failure(c, device, reason="stopped", limit=5) == n
        assert notify_repo.active_devices(c) == []
        assert notify_repo.get_device(c, device)["disabled_reason"] == "stopped"
        notify_repo.record_success(c, device, NOW)
        assert notify_repo.get_device(c, device)["failures"] == 0
        assert notify_repo.set_types(c, device, ["digest"]) is True
        assert notify_repo.set_types(c, 999, ["digest"]) is False
        assert notify_repo.delete_device(c, device) is True
        assert notify_repo.delete_device(c, device) is False


def test_sent_keys_and_queue(engine):
    with engine.begin() as c:
        notify_repo.record_sent(c, key="conn:item:1:stale", type_="connection", now=NOW,
                                delivered=True)
        notify_repo.record_sent(c, key="conn:item:1:stale", type_="connection", now=NOW,
                                delivered=False)  # a second record of the same key is ignored
        notify_repo.record_sent(c, key="alert:large:t1", type_="alerts", now=NOW,
                                delivered=False)
        assert notify_repo.sent_keys(c, "conn:") == {"conn:item:1:stale"}
        assert notify_repo.existing_keys(c, ["alert:large:t1", "alert:large:t2"]) == {
            "alert:large:t1"}
        assert notify_repo.forget(c, {"conn:item:1:stale"}) == 1
        assert notify_repo.sent_keys(c, "conn:") == set()
        notify_repo.enqueue(c, key="k", type_="alerts", payload={"title": "t"}, due_at=NOW)
        rows = notify_repo.queued(c)
        assert [(r["key"], r["payload"]) for r in rows] == [("k", '{"title": "t"}')]
        notify_repo.delete_queued(c, [r["id"] for r in rows])
        assert notify_repo.queued(c) == []
```

Run: `.venv/bin/pytest tests/test_notify_repo.py -q`
Expected: FAIL (`notify_repo` missing; `push_fakes` import of `mintage.notify.push` fails too).

- [ ] **Step 3: Implement `src/mintage/store/notify_repo.py`**

```python
"""Reads and writes for push devices, sent-notification keys and the quiet-hours queue.
Callers own the transaction."""

from __future__ import annotations

import json
from collections.abc import Iterable

from sqlalchemy import Connection, RowMapping, delete, func, select, update

from mintage.store import dialect
from mintage.store.schema import notification_queue as q
from mintage.store.schema import notifications_sent as s
from mintage.store.schema import push_devices as d

TYPES = ("alerts", "connection", "bills", "digest")
_CHUNK = 500  # keys per IN (...) query


def count_devices(conn: Connection) -> int:
    return int(conn.execute(select(func.count()).select_from(d)).scalar_one())


def upsert_device(conn: Connection, *, endpoint: str, keys_enc: str, name: str,
                  session_id: int | None, now: str, types: list[str] | None = None) -> int:
    """A new device, or the same endpoint subscribing again: new keys, failures cleared."""
    values = {"keys_enc": keys_enc, "name": name, "session_id": session_id, "failures": 0,
              "disabled_reason": None}
    if types is not None:
        values["types"] = json.dumps([t for t in TYPES if t in types])
    row = conn.execute(select(d.c.id).where(d.c.endpoint == endpoint)).first()
    if row is not None:
        conn.execute(update(d).where(d.c.id == row.id).values(**values))
        return int(row.id)
    values.setdefault("types", json.dumps(list(TYPES)))
    result = conn.execute(d.insert().values(endpoint=endpoint, created_at=now, **values))
    return int(result.inserted_primary_key[0])


def device_types(row: RowMapping) -> list[str]:
    try:
        value = json.loads(row["types"])
    except (TypeError, ValueError):
        return list(TYPES)
    return [t for t in TYPES if t in value] if isinstance(value, list) else list(TYPES)


def list_devices(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(select(d).order_by(d.c.id)).mappings())


def get_device(conn: Connection, device_id: int) -> RowMapping | None:
    return conn.execute(select(d).where(d.c.id == device_id)).mappings().first()


def active_devices(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(select(d).where(d.c.disabled_reason.is_(None))
                             .order_by(d.c.id)).mappings())


def set_types(conn: Connection, device_id: int, types: list[str]) -> bool:
    result = conn.execute(update(d).where(d.c.id == device_id).values(
        types=json.dumps([t for t in TYPES if t in types])))
    return result.rowcount > 0


def delete_device(conn: Connection, device_id: int) -> bool:
    return conn.execute(delete(d).where(d.c.id == device_id)).rowcount > 0


def record_success(conn: Connection, device_id: int, now: str) -> None:
    conn.execute(update(d).where(d.c.id == device_id).values(last_success_at=now, failures=0))


def record_failure(conn: Connection, device_id: int, *, reason: str, limit: int) -> int:
    """Counts a failed send; at `limit` the device is disabled with `reason`."""
    row = conn.execute(select(d.c.failures).where(d.c.id == device_id)).first()
    if row is None:
        return 0
    failures = int(row.failures or 0) + 1
    values: dict = {"failures": failures}
    if failures >= limit:
        values["disabled_reason"] = reason
    conn.execute(update(d).where(d.c.id == device_id).values(**values))
    return failures


def disable(conn: Connection, device_id: int, reason: str) -> None:
    conn.execute(update(d).where(d.c.id == device_id).values(disabled_reason=reason))


# ---- sent keys ---------------------------------------------------------------

def existing_keys(conn: Connection, keys: Iterable[str]) -> set[str]:
    keys = list(keys)
    found: set[str] = set()
    for i in range(0, len(keys), _CHUNK):
        found |= set(conn.execute(select(s.c.key).where(s.c.key.in_(keys[i:i + _CHUNK])))
                     .scalars())
    return found


def sent_keys(conn: Connection, prefix: str) -> set[str]:
    return set(conn.execute(select(s.c.key).where(s.c.key.startswith(prefix, autoescape=True)))
               .scalars())


def record_sent(conn: Connection, *, key: str, type_: str, now: str, delivered: bool) -> None:
    dialect.insert_ignore(conn, s, key=["key"], row={"key": key, "type": type_, "sent_at": now,
                                                     "delivered": delivered})


def forget(conn: Connection, keys: Iterable[str]) -> int:
    keys = list(keys)
    gone = 0
    for i in range(0, len(keys), _CHUNK):
        gone += conn.execute(delete(s).where(s.c.key.in_(keys[i:i + _CHUNK]))).rowcount
    return gone


# ---- quiet-hours queue ---------------------------------------------------------

def enqueue(conn: Connection, *, key: str, type_: str, payload: dict, due_at: str) -> None:
    conn.execute(q.insert().values(key=key, type=type_, payload=json.dumps(payload),
                                   due_at=due_at))


def queued(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(select(q).order_by(q.c.id)).mappings())


def delete_queued(conn: Connection, ids: list[int]) -> None:
    if ids:
        conn.execute(delete(q).where(q.c.id.in_(ids)))
```

- [ ] **Step 4: Write the failing push tests**

Create `tests/test_push.py`:

```python
import json
import logging
from datetime import UTC, datetime

import pytest
import requests

from mintage.logging_setup import QUIET_LOGGERS, SAFE_EXTRAS, JsonFormatter
from mintage.notify import push
from mintage.notify.push import Message, PushError, PushService
from mintage.store import notify_repo
from tests.fakes import InlineExecutor
from tests.push_fakes import AUTH, FCM, P256DH, Clock, FakePushSender, add_device, subscription

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
ALERT = Message("alerts", "Unusual charge: Best Buy", "$842.10 on Amex ••1004",
                "/admin/dashboard#worth-a-look", "alert:large:t1")
BILL = Message("bills", "Netflix tomorrow", "Usually $22.99", "/admin/recurring", "bill:x")


def service(engine, cipher, *statuses):
    sender = FakePushSender(*statuses)
    return PushService(engine, cipher, sender, Clock(NOW), executor=InlineExecutor()), sender


@pytest.mark.parametrize("endpoint", [
    "https://fcm.googleapis.com/fcm/send/abc",
    "https://web.push.apple.com/QGxs",
    "https://updates.push.services.mozilla.com/wpush/v2/gAAA",
    "https://wns2-par02p.notify.windows.com/w/?token=BQYAAA",
    "https://fcm.googleapis.com:443/fcm/send/abc",
])
def test_allowlisted_push_services(endpoint):
    assert push.endpoint_allowed(endpoint)


@pytest.mark.parametrize("endpoint", [
    "http://fcm.googleapis.com/fcm/send/abc",
    "https://evil.example/fcm/send/abc",
    "https://push.apple.com.evil.example/x",
    "https://push.apple.com/x",
    "https://notify.windows.com/x",
    "https://fcm.googleapis.com:8443/x",
    "https://user:pw@fcm.googleapis.com/x",
    "https://fcm.googleapis.com.evil.example/x",
    "https://x\\.push.apple.com/abc",
    "https://" + "a" * 3000,
    "", None, 42,
])
def test_everything_else_is_refused(endpoint):
    assert not push.endpoint_allowed(endpoint)


def test_parse_subscription():
    sub = push.parse_subscription(subscription())
    assert (sub.endpoint, sub.p256dh, sub.auth) == (FCM, P256DH, AUTH)
    with pytest.raises(PushError, match="push service"):
        push.parse_subscription(subscription("https://evil.example/x"))
    for keys in ({"p256dh": P256DH[:-4], "auth": AUTH}, {"p256dh": P256DH, "auth": AUTH + "AAAA"},
                 {"p256dh": "not base64!", "auth": AUTH}, {"p256dh": P256DH}, "x"):
        with pytest.raises(PushError, match="keys"):
            push.parse_subscription({"endpoint": FCM, "keys": keys})
    with pytest.raises(PushError):
        push.parse_subscription("nope")


def test_deliver_sends_the_exact_payload_with_ttl_and_urgency(engine, cipher):
    device = add_device(engine, cipher)
    svc, sender = service(engine, cipher)
    assert svc.deliver(ALERT) == 1
    assert svc.deliver(BILL) == 1
    alert, bill = sender.sent
    assert alert["payload"] == {"title": "Unusual charge: Best Buy",
                                "body": "$842.10 on Amex ••1004",
                                "url": "/admin/dashboard#worth-a-look", "tag": "alert:large:t1"}
    assert (alert["ttl"], alert["urgency"], bill["urgency"]) == (86_400, "high", "normal")
    assert alert["keys"] == (P256DH, AUTH)
    with engine.connect() as c:
        row = notify_repo.get_device(c, device)
    assert row["last_success_at"] == "2026-11-29T12:00:00+00:00" and row["failures"] == 0


def test_devices_get_only_their_types(engine, cipher):
    add_device(engine, cipher, endpoint=FCM + "a", types=["bills"])
    add_device(engine, cipher, endpoint=FCM + "b")
    add_device(engine, cipher, endpoint=FCM + "c", types=["digest"])
    svc, sender = service(engine, cipher)
    svc.deliver(ALERT)
    assert [s["endpoint"] for s in sender.sent] == [FCM + "b"]
    sender.sent.clear()
    svc.deliver(ALERT, types=frozenset({"alerts", "bills"}))  # a mixed summary
    assert [s["endpoint"] for s in sender.sent] == [FCM + "a", FCM + "b"]


@pytest.mark.parametrize("status", [404, 410])
def test_gone_subscriptions_are_deleted(engine, cipher, status):
    add_device(engine, cipher)
    svc, _ = service(engine, cipher, status)
    assert svc.deliver(ALERT) == 0
    with engine.connect() as c:
        assert notify_repo.count_devices(c) == 0


def test_five_failures_disable_the_device(engine, cipher):
    device = add_device(engine, cipher)
    svc, sender = service(engine, cipher, 500, 0, 429, 503, 500)
    for _ in range(5):
        svc.deliver(ALERT)
    svc.deliver(ALERT)  # disabled: not tried again
    assert len(sender.sent) == 5
    with engine.connect() as c:
        reason = notify_repo.get_device(c, device)["disabled_reason"]
    assert "5 failed sends" in reason and "HTTP 500" in reason


def test_unreadable_keys_or_endpoint_disable_without_sending(engine, cipher):
    with engine.begin() as c:
        bad_keys = notify_repo.upsert_device(c, endpoint=FCM, keys_enc="garbage", name="x",
                                             session_id=None, now="t")
        notify_repo.upsert_device(c, endpoint="https://evil.example/x",
                                  keys_enc=cipher.encrypt(json.dumps({"p256dh": P256DH,
                                                                      "auth": AUTH})),
                                  name="x", session_id=None, now="t")
    svc, sender = service(engine, cipher)
    assert svc.deliver(ALERT) == 0 and sender.sent == []
    with engine.connect() as c:
        assert notify_repo.active_devices(c) == []
        assert "keys" in notify_repo.get_device(c, bad_keys)["disabled_reason"]


def test_deliver_to_ignores_type_filters_but_not_disabled_devices(engine, cipher):
    device = add_device(engine, cipher, types=["bills"])
    svc, sender = service(engine, cipher)
    assert svc.deliver_to(device, push.TEST_MESSAGE) == 201
    assert sender.sent[0]["payload"]["title"] == "Mintage test notification"
    with engine.begin() as c:
        notify_repo.disable(c, device, "stopped")
    assert svc.deliver_to(device, push.TEST_MESSAGE) == 0
    assert svc.deliver_to(999, push.TEST_MESSAGE) == 0


def test_logs_carry_no_content_or_endpoint(engine, cipher, caplog):
    device = add_device(engine, cipher)
    svc, _ = service(engine, cipher, 500)
    with caplog.at_level(logging.INFO, logger="mintage.push"):
        svc.deliver(ALERT)
    lines = [JsonFormatter().format(r) for r in caplog.records]
    assert lines and all("Best Buy" not in line and "842" not in line and "fcm" not in line
                         and P256DH not in line for line in lines)
    entry = json.loads(lines[-1])
    assert (entry["push_device_id"], entry["reason"], entry["status"]) == (device, "alerts", 500)
    assert "push_device_id" in SAFE_EXTRAS
    assert {"urllib3", "requests", "pywebpush"} <= set(QUIET_LOGGERS)


def test_web_push_sender_call(monkeypatch):
    calls = []

    class Resp:
        status_code = 201

    def fake_webpush(**kwargs):
        calls.append(kwargs)
        return Resp()

    monkeypatch.setattr(push, "webpush", fake_webpush)
    sender = push.WebPushSender("private-key", "mailto:owner@example.com")
    sub = push.Subscription(FCM, P256DH, AUTH)
    assert sender.send(sub, b"{}", ttl=86_400, urgency="high") == 201
    kw = calls[0]
    assert kw["subscription_info"] == {"endpoint": FCM, "keys": {"p256dh": P256DH, "auth": AUTH}}
    assert (kw["ttl"], kw["timeout"], kw["headers"]) == (86_400, 10, {"Urgency": "high"})
    assert kw["vapid_claims"] == {"sub": "mailto:owner@example.com"}
    assert isinstance(kw["requests_session"], push._NoRedirects)
    assert sender.send(push.Subscription("https://evil.example/x", P256DH, AUTH), b"{}",
                       ttl=1, urgency="high") == 0  # the allowlist is checked here too
    assert len(calls) == 1

    for error in (requests.ConnectionError("down"), ValueError("bad key"),
                  RuntimeError("http_ece")):
        def failing(error=error, **kwargs):
            raise error

        monkeypatch.setattr(push, "webpush", failing)
        assert sender.send(sub, b"{}", ttl=1, urgency="high") == 0


def test_push_sessions_never_follow_redirects(monkeypatch):
    seen = {}

    def fake_request(self, method, url, *args, **kwargs):
        seen.update(kwargs)
        return "response"

    monkeypatch.setattr(requests.Session, "request", fake_request)
    assert push._NoRedirects().post(FCM, data=b"") == "response"
    assert seen["allow_redirects"] is False
```

Run: `.venv/bin/pytest tests/test_push.py tests/test_notify_repo.py -q`
Expected: FAIL (`mintage.notify.push` missing).

- [ ] **Step 5: Implement `src/mintage/notify/push.py`**

```python
"""The only code that talks to push services (Web Push with VAPID, via pywebpush).

Every send re-checks the endpoint against the allowlist. Sends run on one dedicated thread
(`PushService.executor`), never on a request handler or the sync executor. Logs carry
push_device_id, the notification type (`reason`) and the HTTP outcome (`status`) only: never
the title, body, endpoint or keys.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

import requests
from cryptography.fernet import InvalidToken
from pywebpush import WebPushException, webpush
from sqlalchemy import Engine

from mintage.clock import iso, utcnow
from mintage.crypto import TokenCipher
from mintage.store import notify_repo

log = logging.getLogger("mintage.push")

EXACT_HOSTS = frozenset({"fcm.googleapis.com", "updates.push.services.mozilla.com"})
HOST_SUFFIXES = (".push.apple.com", ".notify.windows.com")
MAX_ENDPOINT = 2048
TTL_SECONDS = 24 * 3600
TIMEOUT_SECONDS = 10
MAX_FAILURES = 5
URGENCY = {"alerts": "high", "connection": "high", "bills": "normal", "digest": "normal",
           "test": "normal"}
OK_STATUSES = frozenset(range(200, 300))  # services answer 201 or 202; any 2xx is a delivery
GONE_STATUSES = frozenset({404, 410})
_B64URL = re.compile(r"^[A-Za-z0-9_-]{1,200}={0,2}$")
_HOSTNAME = re.compile(r"^[a-z0-9.-]+$")


class PushError(ValueError):
    """A subscription the server won't store; the message says why."""


@dataclass(frozen=True)
class Subscription:
    endpoint: str
    p256dh: str
    auth: str


@dataclass(frozen=True)
class Message:
    type: str  # alerts | connection | bills | digest | test
    title: str
    body: str
    url: str
    tag: str


TEST_MESSAGE = Message("test", "Mintage test notification", "Notifications work on this device.",
                       "/admin/settings/notifications", "test")


def endpoint_allowed(endpoint: object) -> bool:
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > MAX_ENDPOINT:
        return False
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    if not _HOSTNAME.fullmatch(host):  # e.g. "x\\.push.apple.com" would pass the suffix test
        return False
    return host in EXACT_HOSTS or any(host.endswith(suffix) for suffix in HOST_SUFFIXES)


def _decoded_length(value: object) -> int:
    if not isinstance(value, str) or not _B64URL.fullmatch(value):
        return -1
    bare = value.rstrip("=")
    try:
        return len(base64.urlsafe_b64decode(bare + "=" * (-len(bare) % 4)))
    except (binascii.Error, ValueError):
        return -1


def parse_subscription(body: object) -> Subscription:
    """Validates what the browser's PushManager returned before anything is stored."""
    if not isinstance(body, dict):
        raise PushError("Send the subscription as a JSON object.")
    endpoint = body.get("endpoint")
    if not endpoint_allowed(endpoint):
        raise PushError("That push service isn't one Mintage sends to.")
    keys = body.get("keys")
    if (not isinstance(keys, dict) or _decoded_length(keys.get("p256dh")) != 65
            or _decoded_length(keys.get("auth")) != 16):
        raise PushError("The subscription's keys aren't valid.")
    return Subscription(endpoint, keys["p256dh"].rstrip("="), keys["auth"].rstrip("="))


def payload(msg: Message) -> bytes:
    return json.dumps({"title": msg.title, "body": msg.body, "url": msg.url, "tag": msg.tag},
                      ensure_ascii=False).encode()


class _NoRedirects(requests.Session):
    """A push service that redirects is answered with its redirect status, not followed."""

    def request(self, method, url, *args, **kwargs):
        kwargs["allow_redirects"] = False
        return super().request(method, url, *args, **kwargs)


class WebPushSender:
    """Encrypts and posts one message. Returns the HTTP status, or 0 when there was none."""

    def __init__(self, private_key: str, subject: str) -> None:
        self._key = private_key
        self._subject = subject
        self._session = _NoRedirects()

    def send(self, sub: Subscription, data: bytes, *, ttl: int, urgency: str) -> int:
        if not endpoint_allowed(sub.endpoint):
            return 0
        try:
            resp = webpush(
                subscription_info={"endpoint": sub.endpoint,
                                   "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=data, vapid_private_key=self._key,
                vapid_claims={"sub": self._subject},  # pywebpush adds aud and exp to this dict
                ttl=ttl, headers={"Urgency": urgency}, timeout=TIMEOUT_SECONDS,
                requests_session=self._session)
        except WebPushException as exc:
            resp = exc.response
        except Exception:  # noqa: BLE001 - py_vapid/http_ece/requests errors: one device, not the batch
            return 0
        return int(resp.status_code) if resp is not None else 0


def _failure_reason(status: int) -> str:
    answer = "no response" if status == 0 else f"HTTP {status}"
    return (f"Stopped after {MAX_FAILURES} failed sends in a row (last answer: {answer})."
            " Remove this device and enable notifications on it again.")


class PushService:
    def __init__(self, engine: Engine, cipher: TokenCipher, sender,
                 clock: Callable[[], datetime] = utcnow, executor=None) -> None:
        self._engine = engine
        self._cipher = cipher
        self._sender = sender
        self._clock = clock
        # The one thread for all notification work: sends, evaluations and clock ticks.
        self.executor = executor or ThreadPoolExecutor(max_workers=1,
                                                       thread_name_prefix="mintage-push")

    def submit(self, fn, *args):
        return self.executor.submit(fn, *args)

    def close(self) -> None:
        if isinstance(self.executor, ThreadPoolExecutor):
            self.executor.shutdown(wait=False, cancel_futures=True)

    def encrypt_keys(self, sub: Subscription) -> str:
        return self._cipher.encrypt(json.dumps({"p256dh": sub.p256dh, "auth": sub.auth}))

    def deliver(self, msg: Message, *, types: frozenset[str] | None = None) -> int:
        """Sends to every active device that takes this type (or, when `types` is given, any of
        those types: a mixed summary). Returns how many accepted it. One device failing never
        stops the rest."""
        wanted = types or frozenset({msg.type})
        with self._engine.connect() as conn:
            devices = notify_repo.active_devices(conn)
        return sum(1 for row in devices
                   if wanted & set(notify_repo.device_types(row))
                   and self._send_one(row, msg) in OK_STATUSES)

    def deliver_to(self, device_id: int, msg: Message) -> int:
        """One device, whatever its types (the test button). Returns the HTTP status."""
        with self._engine.connect() as conn:
            row = notify_repo.get_device(conn, device_id)
        if row is None or row["disabled_reason"] is not None:
            return 0
        return self._send_one(row, msg)

    def _disable(self, device_id: int, reason: str, code: str) -> None:
        with self._engine.begin() as conn:
            notify_repo.disable(conn, device_id, reason)
        log.warning("push device disabled", extra={"event": "push", "push_device_id": device_id,
                                                   "error_code": code})

    def _send_one(self, row, msg: Message) -> int:
        device_id = row["id"]
        try:
            keys = json.loads(self._cipher.decrypt(row["keys_enc"]))
            sub = Subscription(row["endpoint"], keys["p256dh"], keys["auth"])
        except (InvalidToken, ValueError, KeyError, TypeError):
            self._disable(device_id, "Mintage can't read this device's keys. Remove it and"
                                     " enable notifications on it again.", "keys_unreadable")
            return 0
        if not endpoint_allowed(sub.endpoint):
            self._disable(device_id, "This device's push service isn't allowed. Remove it and"
                                     " enable notifications on it again.", "endpoint_not_allowed")
            return 0
        status = self._sender.send(sub, payload(msg), ttl=TTL_SECONDS,
                                   urgency=URGENCY.get(msg.type, "normal"))
        now = iso(self._clock())
        with self._engine.begin() as conn:
            if status in OK_STATUSES:
                notify_repo.record_success(conn, device_id, now)
                outcome, level = "push sent", logging.INFO
            elif status in GONE_STATUSES:
                notify_repo.delete_device(conn, device_id)
                outcome, level = "push subscription gone", logging.INFO
            else:
                failures = notify_repo.record_failure(conn, device_id,
                                                      reason=_failure_reason(status),
                                                      limit=MAX_FAILURES)
                outcome = "push device disabled" if failures >= MAX_FAILURES else "push failed"
                level = logging.WARNING
        log.log(level, outcome, extra={"event": "push", "push_device_id": device_id,
                                       "reason": msg.type, "status": status})
        return status
```

(If Task 1 Step 1 showed different parameter names for `pywebpush.webpush`, use those names
here and in `test_web_push_sender_call`; keep everything else.)

- [ ] **Step 6: Logging allowlist**

`src/mintage/logging_setup.py`:
- `QUIET_LOGGERS = ("httpx", "httpcore", "urllib3", "requests", "pywebpush")`, and extend the
  comment above it: "…OAuth codes, push endpoints."
- `SAFE_EXTRAS = ("event", "item_id", "trigger", "status", "error_code", "reason", "count", "email_account_id", "push_device_id")`

- [ ] **Step 7: Run the tests**

Run: `.venv/bin/pytest tests/test_push.py tests/test_notify_repo.py tests/test_logging_setup.py -q && .venv/bin/ruff check src tests`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add src/mintage/store/notify_repo.py src/mintage/notify/push.py src/mintage/logging_setup.py tests/push_fakes.py tests/test_notify_repo.py tests/test_push.py
git commit -m "feat(push): allowlisted Web Push sender, device storage and failure handling" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Device subscription API and test notifications

**Files:**
- Create: `src/mintage/admin/notifications_api.py`
- Modify: `src/mintage/admin/deps.py` (add `push: object = None` after `google`)
- Modify: `src/mintage/app.py`
- Test: `tests/test_notifications_api.py` (create), `tests/test_app.py` (append)

**Interfaces:**
- Consumes: `PushService`, `parse_subscription`, `PushError`, `TEST_MESSAGE`, `WebPushSender`
  (Task 6); `notify_repo` (Task 6); `device_name`, `AdminSession.id` (Task 2).
- Produces: `register_notifications_api(mcp, deps) -> None`; `AdminDeps.push`;
  `create_app(settings, *, gateway=None, github=None, google=None, push_sender=None, push_executor=None, executor=None, clock=utcnow, web_dist=None)`.
  Routes:
  - `GET /admin/api/notifications` → `{"enabled": false}` or
    `{"enabled": true, "public_key": str, "this_session_remembered": bool, "devices": [{id, name, types, created_at, last_success_at, failures, disabled_reason}]}`;
  - (push enabled only) `POST /admin/api/notifications/devices` body `{endpoint, keys: {p256dh, auth}, types?}` → 201 `{"id": int}`;
    `POST /admin/api/notifications/devices/{id}` body `{types}` → `{"ok": true}`;
    `DELETE /admin/api/notifications/devices/{id}` → `{"ok": true}`;
    `POST /admin/api/notifications/devices/{id}/test` → 202 `{"queued": true}`;
    unknown id → 404 `unknown_push_device`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_notifications_api.py`:

```python
from datetime import UTC, datetime

import pytest
from fastmcp import FastMCP
from sqlalchemy import select
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.notifications_api import register_notifications_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.config import load_settings
from mintage.notify.push import PushService
from mintage.store import notify_repo
from mintage.store.schema import push_devices
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync
from tests.push_fakes import FCM, Clock, FakePushSender, subscription, vapid_env

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
IPHONE_APP = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15"
              " (KHTML, like Gecko) Mobile/15E148")


def build(settings, engine, cipher, *, enabled=True):
    clock = Clock(NOW)
    sender = FakePushSender()
    push = (PushService(engine, cipher, sender, clock, executor=InlineExecutor())
            if enabled else None)
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=clock, push=push)
    mcp = FastMCP("t")
    register_notifications_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, session = deps.sessions.create(remember=True, device="iPhone · Safari")
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, session, sender


@pytest.fixture
def ctx(env, engine, cipher):
    return build(load_settings(vapid_env(env)), engine, cipher)


def h(session):
    return {"origin": "https://testserver", "x-csrf-token": session.csrf_token}


def test_off_reports_enabled_false_and_registers_nothing_else(settings, engine, cipher):
    client, _, session, _ = build(settings, engine, cipher, enabled=False)
    assert client.get("/admin/api/notifications").json() == {"enabled": False}
    r = client.post("/admin/api/notifications/devices", json=subscription(), headers=h(session))
    assert r.status_code == 404


def test_subscribe_stores_encrypted_keys_and_lists_no_endpoint(ctx, engine, cipher):
    client, deps, session, _ = ctx
    r = client.post("/admin/api/notifications/devices", json=subscription(),
                    headers={**h(session), "user-agent": IPHONE_APP})
    assert r.status_code == 201
    device_id = r.json()["id"]
    with engine.connect() as c:
        row = c.execute(select(push_devices)).mappings().one()
    assert row["id"] == device_id and row["session_id"] == session.id
    assert row["name"] == "iPhone · Safari" and "p256dh" not in row["keys_enc"]
    assert "p256dh" in cipher.decrypt(row["keys_enc"])
    body = client.get("/admin/api/notifications").json()
    assert body["enabled"] is True and body["this_session_remembered"] is True
    assert body["public_key"] == deps.settings.vapid_public_key
    assert body["devices"] == [{
        "id": device_id, "name": "iPhone · Safari",
        "types": ["alerts", "connection", "bills", "digest"],
        "created_at": "2026-11-29T12:00:00+00:00", "last_success_at": None, "failures": 0,
        "disabled_reason": None}]
    assert FCM not in client.get("/admin/api/notifications").text


def test_same_endpoint_updates_its_row(ctx, engine):
    client, _, session, _ = ctx
    first = client.post("/admin/api/notifications/devices", json=subscription(),
                        headers=h(session)).json()["id"]
    again = client.post("/admin/api/notifications/devices",
                        json=subscription(types=["bills"]), headers=h(session)).json()["id"]
    assert again == first
    with engine.connect() as c:
        assert notify_repo.count_devices(c) == 1
        assert notify_repo.device_types(notify_repo.get_device(c, first)) == ["bills"]


@pytest.mark.parametrize("body,message", [
    (subscription("https://evil.example/push"), "push service"),
    (subscription("http://fcm.googleapis.com/fcm/send/x"), "push service"),
    ({"endpoint": FCM, "keys": {"p256dh": "short", "auth": "short"}}, "keys"),
    (subscription(types=["alerts", "everything"]), "notification types"),
    (["not", "an", "object"], "JSON object"),
])
def test_subscribe_validates(ctx, body, message):
    client, _, session, _ = ctx
    r = client.post("/admin/api/notifications/devices", json=body, headers=h(session))
    assert r.status_code == 400 and message in r.json()["error"]


def test_session_without_an_id_must_sign_in_again(ctx, engine):
    client, deps, _, _ = ctx
    from mintage.admin.sessions import AdminSession, hash_session_id
    from mintage.store.schema import admin_sessions
    with engine.begin() as c:  # a session row from before the id column existed
        c.execute(admin_sessions.insert().values(
            id_hash=hash_session_id("old"), csrf_token="tok", created_at="2026-11-29T12:00:00+00:00",
            last_seen_at="2026-11-29T12:00:00+00:00", expires_at="2026-11-29T20:00:00+00:00"))
    client.cookies.set(SESSION_COOKIE, "old")
    old = AdminSession(hash_session_id("old"), "tok")
    r = client.post("/admin/api/notifications/devices", json=subscription(), headers=h(old))
    assert r.status_code == 400 and "Sign in again" in r.json()["error"]
    assert client.get("/admin/api/notifications").json()["this_session_remembered"] is False


def test_writes_need_csrf(ctx):
    client, _, _, _ = ctx
    assert client.post("/admin/api/notifications/devices", json=subscription()).status_code == 403
    assert client.delete("/admin/api/notifications/devices/1").status_code == 403
    client.cookies.clear()
    assert client.get("/admin/api/notifications").status_code == 401


def test_types_delete_and_test_send(ctx, engine):
    client, _, session, sender = ctx
    device = client.post("/admin/api/notifications/devices", json=subscription(),
                         headers=h(session)).json()["id"]
    r = client.post(f"/admin/api/notifications/devices/{device}", json={"types": ["digest"]},
                    headers=h(session))
    assert r.json() == {"ok": True}
    bad = client.post(f"/admin/api/notifications/devices/{device}", json={"types": "digest"},
                      headers=h(session))
    assert bad.status_code == 400
    r = client.post(f"/admin/api/notifications/devices/{device}/test", headers=h(session))
    assert r.status_code == 202 and r.json() == {"queued": True}
    assert sender.titles == ["Mintage test notification"]  # sent although types = digest only
    assert client.post("/admin/api/notifications/devices/999/test",
                       headers=h(session)).status_code == 404
    assert client.delete(f"/admin/api/notifications/devices/{device}",
                         headers=h(session)).json() == {"ok": True}
    assert client.delete(f"/admin/api/notifications/devices/{device}",
                         headers=h(session)).status_code == 404
```

Append to `tests/test_app.py`:

```python
def test_push_routes_only_when_configured(env, dist):
    from mintage.config import load_settings
    from tests.push_fakes import FakePushSender, vapid_env

    off = create_app(load_settings(env), gateway=FakeGateway(), github=FakeGitHub(),
                     executor=InlineExecutor(), web_dist=dist)
    with TestClient(off, base_url="https://testserver") as c:
        assert c.post("/admin/api/notifications/devices").status_code in (404, 405)
        assert c.get("/admin/api/notifications").status_code == 401  # registered, signed out

    on = create_app(load_settings(vapid_env(env)), gateway=FakeGateway(), github=FakeGitHub(),
                    executor=InlineExecutor(), push_sender=FakePushSender(),
                    push_executor=InlineExecutor(), web_dist=dist)
    with TestClient(on, base_url="https://testserver") as c:
        assert c.post("/admin/api/notifications/devices").status_code == 401
```

Run: `.venv/bin/pytest tests/test_notifications_api.py tests/test_app.py -q`
Expected: FAIL (module missing; `AdminDeps` has no `push`).

- [ ] **Step 2: Implement `src/mintage/admin/notifications_api.py`**

```python
"""Push notification API: status, this owner's devices and test sends. Everything except
GET /admin/api/notifications is registered only when push is enabled (VAPID_* set).
A push device belongs to the session that subscribed it and is deleted with that session."""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.admin.sessions import device_name
from mintage.clock import iso
from mintage.notify.push import TEST_MESSAGE, PushError, parse_subscription
from mintage.store import notify_repo

log = logging.getLogger("mintage.admin")
TYPES_ERROR = "Choose notification types from alerts, connection, bills and digest."


async def _json(request: Request) -> object:
    try:
        return await request.json()
    except ValueError:
        return None


def _types(value: object) -> list[str] | None:
    """A valid list of types, or None when it isn't one."""
    if not isinstance(value, list) or any(t not in notify_repo.TYPES for t in value):
        return None
    return [t for t in notify_repo.TYPES if t in value]


def device_json(row) -> dict:
    return {"id": row["id"], "name": row["name"], "types": notify_repo.device_types(row),
            "created_at": row["created_at"], "last_success_at": row["last_success_at"],
            "failures": row["failures"], "disabled_reason": row["disabled_reason"]}


def register_notifications_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/notifications", methods=["GET"])
    async def status(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        if deps.push is None:
            return JSONResponse({"enabled": False})
        with deps.engine.connect() as conn:
            devices = [device_json(r) for r in notify_repo.list_devices(conn)]
        return JSONResponse({"enabled": True, "public_key": deps.settings.vapid_public_key,
                             "this_session_remembered": guard.remembered, "devices": devices})

    if deps.push is None:
        return

    def known(device_id: int) -> bool:
        with deps.engine.connect() as conn:
            return notify_repo.get_device(conn, device_id) is not None

    @mcp.custom_route("/admin/api/notifications/devices", methods=["POST"])
    async def subscribe(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        if guard.id is None:  # a session from before ids existed: a device must belong to one
            return json_error(400, "Sign in again to turn on notifications on this device.")
        body = await _json(request)
        try:
            sub = parse_subscription(body)
        except PushError as exc:
            return json_error(400, str(exc))
        types = None
        if "types" in body:
            types = _types(body["types"])
            if types is None:
                return json_error(400, TYPES_ERROR)
        with deps.engine.begin() as conn:
            device_id = notify_repo.upsert_device(
                conn, endpoint=sub.endpoint, keys_enc=deps.push.encrypt_keys(sub),
                name=device_name(request.headers.get("user-agent")), session_id=guard.id,
                now=iso(deps.clock()), types=types)
        log.info("push device saved", extra={"event": "push", "push_device_id": device_id})
        return JSONResponse({"id": device_id}, status_code=201)

    @mcp.custom_route("/admin/api/notifications/devices/{device_id:int}", methods=["POST"])
    async def set_types(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        body = await _json(request)
        types = _types(body.get("types")) if isinstance(body, dict) else None
        if types is None:
            return json_error(400, TYPES_ERROR)
        with deps.engine.begin() as conn:
            found = notify_repo.set_types(conn, request.path_params["device_id"], types)
        return JSONResponse({"ok": True}) if found else json_error(404, "unknown_push_device")

    @mcp.custom_route("/admin/api/notifications/devices/{device_id:int}", methods=["DELETE"])
    async def remove(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        device_id = request.path_params["device_id"]
        with deps.engine.begin() as conn:
            found = notify_repo.delete_device(conn, device_id)
        if not found:
            return json_error(404, "unknown_push_device")
        log.info("push device removed", extra={"event": "push", "push_device_id": device_id})
        return JSONResponse({"ok": True})

    @mcp.custom_route("/admin/api/notifications/devices/{device_id:int}/test", methods=["POST"])
    async def test_send(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        device_id = request.path_params["device_id"]
        if not known(device_id):
            return json_error(404, "unknown_push_device")
        deps.push.submit(deps.push.deliver_to, device_id, TEST_MESSAGE)  # never on this request
        return JSONResponse({"queued": True}, status_code=202)
```

- [ ] **Step 3: Wire it into the app**

`src/mintage/admin/deps.py`: add `push: object = None` after `google: object = None`.

`src/mintage/app.py`:
- imports: `from mintage.admin.notifications_api import register_notifications_api` and
  `from mintage.notify.push import PushService, WebPushSender`.
- `create_app` signature gains `push_sender=None, push_executor=None` after `google=None`.
- after `sync = SyncEngine(...)`:

```python
    push = None
    if settings.push_enabled:
        sender = push_sender or WebPushSender(settings.vapid_private_key, settings.vapid_subject)
        push = PushService(engine, cipher, sender, clock, executor=push_executor)
```

- add `push=push` to the `AdminDeps(...)` call, and call `register_notifications_api(mcp, deps)`
  right after `register_devices_api(mcp, deps)`.
- in the lifespan's `finally`, after the task-cancel loop: `if push is not None: push.close()`.

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check src tests`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mintage/admin/notifications_api.py src/mintage/admin/deps.py src/mintage/app.py tests/test_notifications_api.py tests/test_app.py
git commit -m "feat(push): subscribe devices, per-device types and test notifications" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Notify engine (unusual charges, over-limit, connection problems)

**Files:**
- Create: `src/mintage/notify/settings.py`, `src/mintage/notify/content.py`, `src/mintage/notify/triggers.py`, `src/mintage/notify/engine.py`
- Modify: `src/mintage/store/repo.py` (`last_sync_runs`)
- Modify: `src/mintage/sync.py`, `src/mintage/webhook.py`, `src/mintage/gmail/service.py` (hooks)
- Modify: `src/mintage/admin/deps.py` (add `notifier: object = None` after `push`), `src/mintage/admin/notifications_api.py` (baseline), `src/mintage/app.py`
- Modify: `tests/push_fakes.py` (helpers)
- Modify: `src/mintage/store/queries.py`, `src/mintage/admin/insights_api.py`, `web/src/components/TransactionList.tsx`, `web/src/pages/TransactionsPage.tsx` (a `txn` filter, so the over-limit tap opens that transaction)
- Test: `tests/test_notify_settings.py`, `tests/test_notify_engine.py` (create); `tests/test_sync.py`, `tests/test_webhook.py`, `tests/test_gmail_service.py`, `tests/test_notifications_api.py`, `tests/test_insights_api.py` (append); `web/src/pages/TransactionsPage.test.tsx` (append)

**Interfaces:**
- Consumes: `rows.alert_list(conn, today, include_dismissed, thresholds)`, `store_settings.load_thresholds`
  (Task 5); `PushService`, `Message` (Task 6); `notify_repo` (Task 6).
- Produces:
  - `notify.settings`: `NotifySettings` (frozen; fields `types: frozenset[str]`, `bill_lead_days: int = 1`,
    `bill_time: str = "08:00"`, `digest_day: int = 6`, `digest_time: str = "18:00"`,
    `quiet_enabled: bool = True`, `quiet_start: str = "22:00"`, `quiet_end: str = "07:00"`,
    `timezone: str | None = None`, `over_limit_cents: int | None = None`,
    `muted_accounts: frozenset[str]`, `muted_merchants: frozenset[str]`; methods `zone() -> ZoneInfo`,
    `is_muted(account_id, merchant) -> bool`), `DEFAULT_NOTIFY`, `NotifySettingsError(ValueError)`,
    `parse_settings(data, *, account_exists=None, merchant_exists=None) -> NotifySettings`,
    `to_dict(s) -> dict`, `load_notify_settings(conn) -> NotifySettings`,
    `save_notify_settings(conn, s, now: str) -> None`, `NOTIFY_KEY = "notifications"`.
  - `notify.content`: `trim`, `money`, `whole_money`, `account_label`, `short_date`,
    `unusual_charge(item) -> Message`, `over_limit(txn, limit_cents) -> Message`,
    `item_problem(kind, institution, item_id, last_success: date | None) -> Message`,
    `gmail_problem(address, account_id) -> Message`, `summary(type_, count) -> Message`,
    `SUMMARY_TYPES = ("alerts", "connection")`.
  - `notify.triggers`: `Candidate(key: str, message: Message, muted: bool = False)`,
    `alert_candidates(conn, today, s, thresholds) -> list[Candidate]`,
    `connection_candidates(conn, now: datetime, tz: ZoneInfo) -> list[Candidate]`.
  - `notify.engine`: `Notifier(engine, push, clock=utcnow)` with `request_evaluation()`,
    `evaluate()`, `baseline(conn)`; `SUMMARY_OVER = 3`.
  - `repo.last_sync_runs(conn, item_id, limit) -> list[Row]` (newest first).
  - `TxnFilter.transaction_id: str | None = None`; `GET /admin/api/transactions?…&txn=<id>`
    (400 for an id that isn't `[A-Za-z0-9_-]{1,128}`); the Transactions page reads `?txn=` and
    shows a removable "Transaction" chip; web `TxnFilter.txn?: string`.
  - Hooks: `SyncEngine.on_finished: Callable[[], None] | None`;
    `handle_event(..., on_status=None)` and `register_webhook_route(..., on_status=None)`;
    `EmailService(..., on_reconnect=None)`; `AdminDeps.notifier`.
  - `tests/push_fakes.py`: `SYNCED`, `make_notifier(engine, cipher, clock, *statuses) -> (Notifier, FakePushSender)`,
    `add_txns(engine, item_id, *txns)`, `charge(tid, merchant, amount, day=date(2026, 11, 28))`,
    `save_prefs(engine, **values)`, `sent(engine) -> dict[str, bool]`.

- [ ] **Step 1: Write the failing settings tests**

Create `tests/test_notify_settings.py`:

```python
import pytest

from mintage.notify.settings import (
    DEFAULT_NOTIFY,
    NotifySettingsError,
    load_notify_settings,
    parse_settings,
    save_notify_settings,
    to_dict,
)
from mintage.store import dialect
from mintage.store.schema import settings as settings_table


def test_defaults_match_the_spec():
    assert parse_settings({}) == DEFAULT_NOTIFY
    assert to_dict(DEFAULT_NOTIFY) == {
        "types": ["alerts", "connection", "bills", "digest"], "bill_lead_days": 1,
        "bill_time": "08:00", "digest_day": 6, "digest_time": "18:00",
        "quiet_hours": {"enabled": True, "start": "22:00", "end": "07:00"},
        "timezone": None, "over_limit_cents": None, "muted_accounts": [], "muted_merchants": []}


def test_round_trip_through_storage(engine):
    s = parse_settings({**to_dict(DEFAULT_NOTIFY), "timezone": "America/New_York",
                        "bill_lead_days": 3, "muted_merchants": ["Netflix"],
                        "over_limit_cents": 50_000})
    with engine.begin() as c:
        save_notify_settings(c, s, "2026-11-29T00:00:00+00:00")
    with engine.connect() as c:
        assert load_notify_settings(c) == s
    assert s.zone().key == "America/New_York"
    assert s.is_muted("acc-9", "Netflix") and not s.is_muted("acc-9", "Hulu")
    assert DEFAULT_NOTIFY.zone().key == "UTC"


@pytest.mark.parametrize("patch,message", [
    ({"types": ["alerts", "sms"]}, "Notification types"),
    ({"bill_lead_days": 2}, "same day, 1 day or 3 days"),
    ({"bill_lead_days": True}, "same day, 1 day or 3 days"),
    ({"bill_time": "8:00"}, "bill reminder time"),
    ({"digest_time": "24:00"}, "digest time"),
    ({"digest_day": 7}, "digest day"),
    ({"quiet_hours": {"enabled": "yes"}}, "Quiet hours"),
    ({"quiet_hours": {"enabled": True, "start": "22:60"}}, "quiet hours start"),
    ({"timezone": "Mars/Base"}, "time zone"),
    ({"timezone": "../../etc/passwd"}, "time zone"),
    ({"over_limit_cents": 0}, "charge limit"),
    ({"over_limit_cents": True}, "charge limit"),
    ({"muted_merchants": ["x" * 201]}, "Muted merchants"),
    ({"muted_accounts": "acc-1"}, "Muted accounts"),
])
def test_invalid_settings_are_refused(patch, message):
    with pytest.raises(NotifySettingsError, match=message):
        parse_settings(patch)


def test_mutes_must_exist_when_checked():
    with pytest.raises(NotifySettingsError, match="muted accounts"):
        parse_settings({"muted_accounts": ["nope"]}, account_exists=lambda a: False)
    with pytest.raises(NotifySettingsError, match="muted merchants"):
        parse_settings({"muted_merchants": ["Nobody"]}, merchant_exists=lambda m: False)
    s = parse_settings({"muted_merchants": ["Netflix"]}, merchant_exists=lambda m: True)
    assert s.muted_merchants == {"Netflix"}


def test_corrupt_stored_settings_fall_back_to_defaults(engine):
    with engine.begin() as c:
        dialect.upsert(c, settings_table, key=["key"], rows=[
            {"key": "notifications", "value": "[]", "updated_at": "t"}])
    with engine.connect() as c:
        assert load_notify_settings(c) == DEFAULT_NOTIFY
```

Run: `.venv/bin/pytest tests/test_notify_settings.py -q`
Expected: FAIL (module missing).

- [ ] **Step 2: Implement `src/mintage/notify/settings.py`**

```python
"""Notification preferences, stored as the `notifications` setting: types, timing, quiet
hours, time zone, the any-charge-over limit and mutes. Validated on the way in and out."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

from sqlalchemy import Connection, select

from mintage.store import dialect
from mintage.store.notify_repo import TYPES
from mintage.store.schema import settings as settings_table

log = logging.getLogger("mintage.settings")
NOTIFY_KEY = "notifications"
LEAD_DAYS = (0, 1, 3)
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_MUTES = 200
MAX_MERCHANT = 200
MAX_ACCOUNT_ID = 128
OVER_LIMIT_RANGE = (100, 100_000_000)  # $1 to $1,000,000


class NotifySettingsError(ValueError):
    """Settings the owner can fix; the message says how."""


@dataclass(frozen=True)
class NotifySettings:
    types: frozenset[str] = frozenset(TYPES)
    bill_lead_days: int = 1
    bill_time: str = "08:00"
    digest_day: int = 6  # Monday = 0 ... Sunday = 6
    digest_time: str = "18:00"
    quiet_enabled: bool = True
    quiet_start: str = "22:00"
    quiet_end: str = "07:00"
    timezone: str | None = None  # IANA name; None (UTC) until the first device is enabled
    over_limit_cents: int | None = None  # notification-only "any charge over $X"; None = off
    muted_accounts: frozenset[str] = frozenset()
    muted_merchants: frozenset[str] = frozenset()

    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone or "UTC")

    def is_muted(self, account_id: str | None, merchant: str | None) -> bool:
        return account_id in self.muted_accounts or merchant in self.muted_merchants


DEFAULT_NOTIFY = NotifySettings()


@lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    return frozenset(available_timezones())


def to_dict(s: NotifySettings) -> dict:
    return {
        "types": [t for t in TYPES if t in s.types],
        "bill_lead_days": s.bill_lead_days, "bill_time": s.bill_time,
        "digest_day": s.digest_day, "digest_time": s.digest_time,
        "quiet_hours": {"enabled": s.quiet_enabled, "start": s.quiet_start, "end": s.quiet_end},
        "timezone": s.timezone, "over_limit_cents": s.over_limit_cents,
        "muted_accounts": sorted(s.muted_accounts), "muted_merchants": sorted(s.muted_merchants),
    }


def _time(value: object, label: str) -> str:
    if not isinstance(value, str) or not HHMM.fullmatch(value):
        raise NotifySettingsError(f"{label} must be a time like 08:00.")
    return value


def _names(value: object, label: str, longest: int) -> list[str]:
    if (not isinstance(value, list) or len(value) > MAX_MUTES
            or any(not isinstance(v, str) or not 1 <= len(v) <= longest for v in value)):
        raise NotifySettingsError(f"{label} must be a list of at most {MAX_MUTES} names.")
    return value


def parse_settings(data: object, *, account_exists: Callable[[str], bool] | None = None,
                   merchant_exists: Callable[[str], bool] | None = None) -> NotifySettings:
    """Validated settings; keys left out take their defaults. The existence checks run only
    when given (the API passes them; stored settings already passed them)."""
    if not isinstance(data, dict):
        raise NotifySettingsError("Send the settings as a JSON object.")
    d = DEFAULT_NOTIFY
    types = data.get("types", list(d.types))
    if not isinstance(types, list) or any(t not in TYPES for t in types):
        raise NotifySettingsError(
            "Notification types must be some of: alerts, connection, bills, digest.")
    lead = data.get("bill_lead_days", d.bill_lead_days)
    if isinstance(lead, bool) or not isinstance(lead, int) or lead not in LEAD_DAYS:
        raise NotifySettingsError(
            "Bill reminders can come the same day, 1 day or 3 days before.")
    day = data.get("digest_day", d.digest_day)
    if isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6:
        raise NotifySettingsError("The digest day must be 0 (Monday) to 6 (Sunday).")
    quiet = data.get("quiet_hours", {})
    if not isinstance(quiet, dict) or not isinstance(quiet.get("enabled", d.quiet_enabled), bool):
        raise NotifySettingsError("Quiet hours need enabled (true or false), start and end.")
    tz = data.get("timezone", d.timezone)
    if tz is not None and (not isinstance(tz, str) or tz not in _zones()):
        raise NotifySettingsError("Choose a time zone such as America/New_York.")
    over = data.get("over_limit_cents", d.over_limit_cents)
    if over is not None and (isinstance(over, bool) or not isinstance(over, int)
                             or not OVER_LIMIT_RANGE[0] <= over <= OVER_LIMIT_RANGE[1]):
        raise NotifySettingsError("The charge limit must be between $1 and $1,000,000, or off.")
    accounts = _names(data.get("muted_accounts", []), "Muted accounts", MAX_ACCOUNT_ID)
    merchants = _names(data.get("muted_merchants", []), "Muted merchants", MAX_MERCHANT)
    if account_exists is not None and not all(account_exists(a) for a in accounts):
        raise NotifySettingsError(
            "One of the muted accounts isn't in Mintage. Reload the page and try again.")
    if merchant_exists is not None and not all(merchant_exists(m) for m in merchants):
        raise NotifySettingsError("One of the muted merchants has no transactions in Mintage."
                                  " Use the name exactly as Mintage shows it.")
    return NotifySettings(
        types=frozenset(types), bill_lead_days=lead,
        bill_time=_time(data.get("bill_time", d.bill_time), "The bill reminder time"),
        digest_day=day,
        digest_time=_time(data.get("digest_time", d.digest_time), "The digest time"),
        quiet_enabled=quiet.get("enabled", d.quiet_enabled),
        quiet_start=_time(quiet.get("start", d.quiet_start), "The quiet hours start"),
        quiet_end=_time(quiet.get("end", d.quiet_end), "The quiet hours end"),
        timezone=tz, over_limit_cents=over,
        muted_accounts=frozenset(accounts), muted_merchants=frozenset(merchants))


def load_notify_settings(conn: Connection) -> NotifySettings:
    raw = conn.execute(select(settings_table.c.value)
                       .where(settings_table.c.key == NOTIFY_KEY)).scalar()
    if raw is None:
        return DEFAULT_NOTIFY
    try:
        return parse_settings(json.loads(raw))
    except ValueError:  # bad JSON and NotifySettingsError are both ValueErrors
        log.warning("stored notification settings invalid; using defaults",
                    extra={"event": "settings", "reason": "corrupt_notifications"})
        return DEFAULT_NOTIFY


def save_notify_settings(conn: Connection, s: NotifySettings, now: str) -> None:
    dialect.upsert(conn, settings_table, key=["key"], rows=[
        {"key": NOTIFY_KEY, "value": json.dumps(to_dict(s)), "updated_at": now}])
```

Run: `.venv/bin/pytest tests/test_notify_settings.py -q`
Expected: PASS.

- [ ] **Step 3: Test helpers**

Append to `tests/push_fakes.py` (add imports at the top: `from datetime import date`,
`from sqlalchemy import select`, `from mintage.notify.engine import Notifier`,
`from mintage.notify.push import PushService`,
`from mintage.notify.settings import NotifySettings, save_notify_settings`,
`from mintage.store import repo`, `from mintage.store.schema import notifications_sent`,
`from tests.factories import plaid_account, plaid_txn`, `from tests.fakes import InlineExecutor`):

```python
SYNCED = "2026-11-29T01:00:00+00:00"


def make_notifier(engine, cipher, clock, *statuses):
    sender = FakePushSender(*statuses)
    push = PushService(engine, cipher, sender, clock, executor=InlineExecutor())
    return Notifier(engine, push, clock), sender


def add_txns(engine, item_id, *txns):
    """A successful sync of these transactions on the default Checking ••0001 account."""
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()], added=list(txns),
                        modified=[], removed=[], cursor="c", now=SYNCED)


def charge(tid, merchant, amount, day=date(2026, 11, 28)):
    return plaid_txn(transaction_id=tid, merchant_name=merchant, amount=amount, date=day)


def save_prefs(engine, **values):
    with engine.begin() as c:
        save_notify_settings(c, NotifySettings(**values), SYNCED)


def sent(engine) -> dict[str, bool]:
    with engine.connect() as c:
        return {r.key: bool(r.delivered) for r in c.execute(select(notifications_sent))}
```

- [ ] **Step 4: Write the failing engine tests**

Create `tests/test_notify_engine.py`:

```python
from datetime import UTC, date, datetime, timedelta

import pytest

from mintage.notify.engine import Notifier
from mintage.notify.push import PushService
from mintage.store import email_repo, repo
from tests.factories import seed_item
from tests.push_fakes import (
    FCM,
    SYNCED,
    Clock,
    FakePushSender,
    add_device,
    add_txns,
    charge,
    make_notifier,
    save_prefs,
    sent,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # a Sunday, outside quiet hours (UTC)


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def item(engine, cipher):
    return seed_item(engine, cipher)


@pytest.fixture
def notify(engine, cipher, clock):
    return make_notifier(engine, cipher, clock)


def test_new_unusual_charge_notifies_once(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item, charge("tv", "TV Store", 900.0))
    notifier.evaluate()
    notifier.evaluate()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "Unusual charge: TV Store",
        "body": "$900.00 on Checking ••0001 · First charge from this merchant",
        "url": "/admin/dashboard#worth-a-look", "tag": "alert:new_merchant:tv"}]
    assert sender.sent[0]["urgency"] == "high"
    assert sent(engine) == {"alert:new_merchant:tv": True}


def test_large_charge_wording(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item, *[charge(f"s{k}", "Shell", 40.0, date(2026, 8, 1 + k))
                             for k in range(3)], charge("big", "Shell", 200.0))
    notifier.evaluate()
    assert sender.sent[0]["payload"]["body"] == "$200.00 on Checking ••0001 · 5.0× your usual there"


def test_no_devices_no_records_and_old_charges_are_ignored(engine, cipher, item, notify):
    notifier, sender = notify
    add_txns(engine, item, charge("old", "Old Shop", 900.0, date(2026, 11, 20)),
             charge("tv", "TV Store", 900.0))
    notifier.evaluate()
    assert sent(engine) == {}
    add_device(engine, cipher)
    notifier.evaluate()
    assert sender.titles == ["Unusual charge: TV Store"]  # Nov 20 is older than 3 days


def test_baseline_on_first_enable(engine, cipher, item, notify):
    notifier, sender = notify
    add_txns(engine, item, charge("tv", "TV Store", 900.0))
    with engine.begin() as c:
        notifier.baseline(c)
    add_device(engine, cipher)
    notifier.evaluate()
    assert sender.sent == [] and sent(engine) == {"alert:new_merchant:tv": False}
    add_txns(engine, item, charge("lamp", "Lamp Co", 120.0))
    notifier.evaluate()
    assert sender.titles == ["Unusual charge: Lamp Co"]


def test_more_than_three_become_one_summary(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item, *[charge(f"n{i}", f"Shop {i}", 100.0) for i in range(4)])
    notifier.evaluate()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "4 unusual charges", "body": "Open Worth a look to review them.",
        "url": "/admin/dashboard#worth-a-look", "tag": "alerts-summary"}]
    assert sent(engine) == {f"alert:new_merchant:n{i}": True for i in range(4)}


def test_dismissed_and_muted_charges_are_skipped(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item, charge("tv", "TV Store", 900.0), charge("lamp", "Lamp Co", 120.0),
             charge("desk", "Desk Co", 300.0))
    with engine.begin() as c:
        repo.dismiss_alert(c, "new_merchant:lamp", SYNCED)
    save_prefs(engine, muted_merchants=frozenset({"TV Store"}))
    notifier.evaluate()
    assert sender.titles == ["Unusual charge: Desk Co"]
    assert sent(engine) == {"alert:new_merchant:tv": False, "alert:new_merchant:desk": True}
    save_prefs(engine)  # unmuting never pushes the old charge
    notifier.evaluate()
    assert len(sender.sent) == 1


def test_types_turned_off_and_per_device_types(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher, endpoint=FCM + "a", types=["bills"])
    add_device(engine, cipher, endpoint=FCM + "b")
    add_txns(engine, item, charge("tv", "TV Store", 900.0))
    save_prefs(engine, types=frozenset({"connection", "bills", "digest"}))
    notifier.evaluate()
    assert sender.sent == [] and sent(engine) == {"alert:new_merchant:tv": False}
    save_prefs(engine)
    add_txns(engine, item, charge("lamp", "Lamp Co", 120.0))
    notifier.evaluate()
    assert [s["endpoint"] for s in sender.sent] == [FCM + "b"]


def test_any_charge_over_the_limit(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item, *[charge(f"d{m}", "Delta", 600.0, date(2026, m, 1))
                             for m in (8, 9, 10)], charge("flight", "Delta", 612.40),
             charge("tv", "TV Store", 900.0))
    save_prefs(engine, over_limit_cents=50_000)
    notifier.evaluate()
    payloads = {s["payload"]["tag"]: s["payload"] for s in sender.sent}
    assert payloads["alert:over:flight"] == {
        "title": "Charge over $500: Delta", "body": "$612.40 on Checking ••0001",
        "url": "/admin/transactions?account=acc-1&txn=flight", "tag": "alert:over:flight"}
    assert "alert:over:tv" not in payloads  # already notified as an unusual charge
    save_prefs(engine, over_limit_cents=50_000, muted_accounts=frozenset({"acc-1"}))
    add_txns(engine, item, charge("flight2", "Delta", 640.0, date(2026, 11, 29)))
    notifier.evaluate()
    assert len(sender.sent) == 2
    assert sent(engine)["alert:over:flight2"] is False


def set_status(engine, item_id, status):
    with engine.begin() as c:
        repo.set_item_status(c, item_id, status, None if status == "ok" else "ITEM_LOGIN_REQUIRED")


def test_connection_problem_notifies_once_and_again_after_recovery(engine, cipher, item, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item)
    set_status(engine, item, "login_required")
    notifier.evaluate()
    notifier.evaluate()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "Test Bank needs you to log in again",
        "body": "Transactions stopped updating Nov 29", "url": "/admin/settings/banks",
        "tag": f"conn:item:{item}"}]
    assert sender.sent[0]["urgency"] == "high"
    set_status(engine, item, "ok")
    notifier.evaluate()
    assert sent(engine) == {}  # cleared on recovery
    set_status(engine, item, "login_required")
    notifier.evaluate()
    assert len(sender.sent) == 2


def test_failing_then_stale_bank(engine, cipher, item, notify, clock):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item)
    with engine.begin() as c:
        for _ in range(2):
            repo.record_sync_run(c, item_id=item, trigger="schedule", started_at=SYNCED,
                                 finished_at=SYNCED, error_code="INSTITUTION_DOWN")
    notifier.evaluate()
    assert sender.titles == ["Test Bank isn't syncing"]
    clock.now = NOW + timedelta(days=2)
    notifier.evaluate()  # failing still outranks stale: nothing new
    assert len(sender.sent) == 1
    with engine.begin() as c:
        repo.record_sync_run(c, item_id=item, trigger="schedule", started_at=SYNCED,
                             finished_at=SYNCED)
    notifier.evaluate()
    assert sender.titles[-1] == "Test Bank hasn't updated in 2 days"
    assert sender.sent[-1]["payload"]["body"] == "Transactions stopped updating Nov 29"
    assert set(sent(engine)) == {f"conn:item:{item}:stale"}


def test_gmail_needs_reconnect_and_recovers(engine, cipher, notify):
    notifier, sender = notify
    add_device(engine, cipher)
    with engine.begin() as c:
        acct = email_repo.upsert_account(c, address="me@example.com", refresh_token_enc="t",
                                         now=SYNCED)
        email_repo.set_status(c, acct, "needs_reconnect", "invalid_grant")
    notifier.evaluate()
    msg = sender.sent[0]["payload"]
    assert msg["title"] == "Gmail needs reconnecting" and msg["url"] == "/admin/settings/email"
    assert "me@example.com" in msg["body"]
    with engine.begin() as c:  # reconnected
        email_repo.upsert_account(c, address="me@example.com", refresh_token_enc="t2", now=SYNCED)
    notifier.evaluate()
    assert sent(engine) == {}


class HeldExecutor:
    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append((fn, args))


def test_evaluation_requests_are_coalesced_and_failures_contained(engine, cipher, clock,
                                                                  monkeypatch):
    held = HeldExecutor()
    notifier = Notifier(engine, PushService(engine, cipher, FakePushSender(), clock,
                                            executor=held), clock)
    notifier.request_evaluation()
    notifier.request_evaluation()
    assert len(held.jobs) == 1
    monkeypatch.setattr(notifier, "evaluate", lambda: 1 / 0)
    fn, args = held.jobs.pop()
    fn(*args)  # logged, not raised
    notifier.request_evaluation()
    assert len(held.jobs) == 1
```

Run: `.venv/bin/pytest tests/test_notify_engine.py -q`
Expected: FAIL (`mintage.notify.engine` missing).

- [ ] **Step 5: `repo.last_sync_runs`**

`src/mintage/store/repo.py`, after `recent_sync_runs`:

```python
def last_sync_runs(conn: Connection, item_id: int, limit: int) -> list[Row]:
    """The item's most recent sync runs, newest first."""
    return list(conn.execute(
        select(sync_runs.c.error_code, sync_runs.c.finished_at)
        .where(sync_runs.c.item_id == item_id).order_by(sync_runs.c.id.desc()).limit(limit)
    ).all())
```

- [ ] **Step 6: `src/mintage/notify/content.py`**

```python
"""Notification text. Bank text (merchant and bank names) is cleaned, trimmed to 60 characters
and used only in titles and bodies, never in a URL."""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from mintage.notify.push import Message

MAX_TEXT = 60
ALERTS_URL = "/admin/dashboard#worth-a-look"
BANKS_URL = "/admin/settings/banks"
EMAIL_URL = "/admin/settings/email"
SUMMARY_TYPES = ("alerts", "connection")
ITEM_TITLES = {
    "login_required": "{bank} needs you to log in again",
    "pending_expiration": "{bank} needs you to log in again soon",
    "failing": "{bank} isn't syncing",
    "stale": "{bank} hasn't updated in 2 days",
}


def trim(text: str | None, limit: int = MAX_TEXT) -> str:
    clean = " ".join((text or "").split())  # no newlines or runs of spaces from bank data
    return clean if len(clean) <= limit else clean[:limit - 1].rstrip() + "…"


def _amount(cents: int, currency: str | None, text: str) -> str:
    sign = "-" if cents < 0 else ""
    cur = currency or "USD"
    return f"{sign}${text}" if cur == "USD" else f"{sign}{text} {cur}"


def money(cents: int, currency: str | None = "USD") -> str:
    whole, frac = divmod(abs(cents), 100)
    return _amount(cents, currency, f"{whole:,}.{frac:02d}")


def whole_money(cents: int, currency: str | None = "USD") -> str:
    return _amount(cents, currency, f"{round(abs(cents) / 100):,}")


def account_label(name: str | None, mask: str | None) -> str:
    label = trim(name) or "an account"
    return f"{label} ••{mask}" if mask else label


def short_date(d: date) -> str:
    return f"{d:%b} {d.day}"


def unusual_charge(item: dict) -> Message:
    """One Worth a look item (from rows.alert_list)."""
    merchant = item["merchant"]
    reason = item["reason"]
    if item["kind"] == "large":  # "5.0× your usual at Best Buy": the title already names it
        reason = reason.replace(f" at {merchant}", " there")
    body = (f"{money(item['amount_cents'], item['currency'])} on "
            f"{account_label(item['account_name'], item['account_mask'])} · {trim(reason, 100)}")
    return Message("alerts", f"Unusual charge: {trim(merchant)}", body, ALERTS_URL,
                   f"alert:{item['key']}")


def over_limit(txn: dict, limit_cents: int) -> Message:
    """A charge over the owner's notification-only limit (a row from rows.txn_rows)."""
    # Opens that one transaction (the default 3-month period always covers the last 3 days).
    url = "/admin/transactions?" + urlencode({"account": txn["account_id"], "txn": txn["id"]})
    title = f"Charge over {whole_money(limit_cents)}: {trim(txn['merchant']) or 'a merchant'}"
    body = (f"{money(txn['amount_cents'], txn['currency'])} on "
            f"{account_label(txn['account_name'], txn['account_mask'])}")
    return Message("alerts", title, body, url, f"alert:over:{txn['id']}")


def item_problem(kind: str, institution: str | None, item_id: int,
                 last_success: date | None) -> Message:
    bank = trim(institution) or "A bank"
    body = (f"Transactions stopped updating {short_date(last_success)}" if last_success
            else "Transactions haven't updated yet")
    return Message("connection", ITEM_TITLES[kind].format(bank=bank), body, BANKS_URL,
                   f"conn:item:{item_id}")


def gmail_problem(address: str, account_id: int) -> Message:
    return Message("connection", "Gmail needs reconnecting",
                   f"{trim(address)} stopped working. Reconnect it in Settings → Email.",
                   EMAIL_URL, f"conn:gmail:{account_id}")


def summary(type_: str, count: int) -> Message:
    if type_ == "alerts":
        return Message("alerts", f"{count} unusual charges", "Open Worth a look to review them.",
                       ALERTS_URL, "alerts-summary")
    return Message("connection", f"{count} connection problems",
                   "Open Settings → Banks to fix them.", BANKS_URL, "connection-summary")
```

- [ ] **Step 7: `src/mintage/notify/triggers.py`**

```python
"""What qualifies for a notification right now. Each candidate carries its once-only key;
the engine decides whether it is new, muted, quiet or part of a summary."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Connection

from mintage.clock import parse_iso
from mintage.insights import rows
from mintage.insights.alerts import AlertThresholds
from mintage.notify import content
from mintage.notify.push import Message
from mintage.notify.settings import NotifySettings
from mintage.store import email_repo, repo

RECENT_DAYS = 3  # charges dated today or the 2 days before
STALE_AFTER = timedelta(hours=48)
FAILING_RUNS = 2
PROBLEM_ORDER = ("login_required", "pending_expiration", "failing", "stale")


@dataclass(frozen=True)
class Candidate:
    key: str
    message: Message
    muted: bool = False


def alert_candidates(conn: Connection, today: date, s: NotifySettings,
                     thresholds: AlertThresholds) -> list[Candidate]:
    """Not-dismissed Worth a look items dated in the last 3 days, plus (when set) any outflow
    over the any-charge-over limit that isn't already one of them."""
    since = today - timedelta(days=RECENT_DAYS - 1)
    items = [it for it in rows.alert_list(conn, today, False, thresholds)["items"]
             if since <= date.fromisoformat(it["date"]) <= today]
    out = [Candidate(f"alert:{it['key']}", content.unusual_charge(it),
                     s.is_muted(it["account_id"], it["merchant"])) for it in items]
    if s.over_limit_cents is not None:
        flagged = {it["key"].split(":", 1)[1] for it in items}
        for t in rows.txn_rows(conn, since):  # posted, visible accounts; positive = money out
            if t["date"] <= today and t["amount_cents"] > s.over_limit_cents \
                    and t["id"] not in flagged:
                out.append(Candidate(f"alert:over:{t['id']}",
                                     content.over_limit(t, s.over_limit_cents),
                                     s.is_muted(t["account_id"], t["merchant"])))
    return out


def _item_problem(conn: Connection, item, now: datetime) -> str | None:
    found = set()
    if item.status in ("login_required", "pending_expiration"):
        found.add(item.status)
    runs = repo.last_sync_runs(conn, item.id, FAILING_RUNS)
    if len(runs) == FAILING_RUNS and all(r.error_code for r in runs):
        found.add("failing")
    if now - parse_iso(item.last_success_at or item.created_at) >= STALE_AFTER:
        found.add("stale")
    return next((kind for kind in PROBLEM_ORDER if kind in found), None)


def connection_candidates(conn: Connection, now: datetime, tz: ZoneInfo) -> list[Candidate]:
    """One problem per linked bank (the most specific), and Gmail accounts to reconnect."""
    out = []
    for item in repo.list_items(conn):
        kind = _item_problem(conn, item, now)
        if kind is None:
            continue
        last = (parse_iso(item.last_success_at).astimezone(tz).date()
                if item.last_success_at else None)
        out.append(Candidate(f"conn:item:{item.id}:{kind}",
                             content.item_problem(kind, item.institution_name, item.id, last)))
    for acct in email_repo.active_accounts(conn):
        if acct["status"] == "needs_reconnect":
            out.append(Candidate(f"conn:gmail:{acct['id']}",
                                 content.gmail_problem(acct["address"], acct["id"])))
    return out
```

- [ ] **Step 8: `src/mintage/notify/engine.py`**

```python
"""Decides what to notify and when. All of it runs on PushService's single thread: hooks and
the clock loop only submit work there, so notifications_sent has one writer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Connection, Engine

from mintage.clock import iso, utcnow
from mintage.notify import content, triggers
from mintage.notify.push import Message, PushService
from mintage.notify.settings import NotifySettings, load_notify_settings
from mintage.notify.triggers import Candidate
from mintage.store import notify_repo
from mintage.store import settings as store_settings

log = logging.getLogger("mintage.notify")
SUMMARY_OVER = 3  # more than this many new messages of one type at once: one summary instead


class Notifier:
    def __init__(self, engine: Engine, push: PushService,
                 clock: Callable[[], datetime] = utcnow) -> None:
        self._engine = engine
        self._push = push
        self._clock = clock
        self._lock = threading.Lock()
        self._evaluation_queued = False

    # ---- from any thread -------------------------------------------------------

    def request_evaluation(self) -> None:
        """Called after syncs, webhook status changes and Gmail reconnect marks. Requests made
        before the check runs collapse into one."""
        with self._lock:
            if self._evaluation_queued:
                return
            self._evaluation_queued = True
        self._push.submit(self._evaluate_safely)

    def _evaluate_safely(self) -> None:
        with self._lock:
            self._evaluation_queued = False
        try:
            self.evaluate()
        except Exception as exc:  # a broken check must never take the push thread down
            log.error("notification check failed",
                      extra={"event": "notify", "error_code": type(exc).__name__})

    # ---- on the push thread ------------------------------------------------------

    def _current(self, conn: Connection, s: NotifySettings,
                 now: datetime) -> tuple[list[Candidate], list[Candidate]]:
        today = now.astimezone(s.zone()).date()
        thresholds = store_settings.load_thresholds(conn)
        return (triggers.alert_candidates(conn, today, s, thresholds),
                triggers.connection_candidates(conn, now, s.zone()))

    def evaluate(self) -> None:
        """Unusual charges, over-limit charges and connection problems."""
        now = self._clock()
        with self._engine.connect() as conn:
            if notify_repo.count_devices(conn) == 0:
                return
            s = load_notify_settings(conn)
            alerts, problems = self._current(conn, s, now)
            stored = notify_repo.sent_keys(conn, "conn:")
        resolved = stored - {c.key for c in problems}
        if resolved:  # fixed since: a later breakage notifies again
            with self._engine.begin() as conn:
                notify_repo.forget(conn, resolved)
        self._dispatch("alerts", alerts, s, now)
        self._dispatch("connection", problems, s, now)

    def baseline(self, conn: Connection) -> None:
        """Runs inside the transaction that adds the first device: everything that qualifies
        now is recorded as handled, so the new device gets only what happens next."""
        now = self._clock()
        s = load_notify_settings(conn)
        alerts, problems = self._current(conn, s, now)
        found = alerts + problems
        for c in found:
            notify_repo.record_sent(conn, key=c.key, type_=c.message.type, now=iso(now),
                                    delivered=False)
        log.info("notification baseline", extra={"event": "notify", "count": len(found)})

    def _dispatch(self, type_: str, candidates: list[Candidate], s: NotifySettings,
                  now: datetime) -> None:
        if not candidates:
            return
        with self._engine.connect() as conn:
            done = notify_repo.existing_keys(conn, [c.key for c in candidates])
        fresh = [c for c in candidates if c.key not in done]
        if not fresh:
            return
        # Muted or switched-off types are recorded too, so turning them back on never
        # pushes old items.
        loud = [c for c in fresh if not c.muted and type_ in s.types]
        stamp = iso(now)
        with self._engine.begin() as conn:
            for c in fresh:
                notify_repo.record_sent(conn, key=c.key, type_=type_, now=stamp,
                                        delivered=c in loud)
        if loud:
            self._send(type_, [c.message for c in loud])

    def _send(self, type_: str, messages: list[Message]) -> None:
        if type_ in content.SUMMARY_TYPES and len(messages) > SUMMARY_OVER:
            messages = [content.summary(type_, len(messages))]
        for msg in messages:
            self._push.deliver(msg)
```

Run: `.venv/bin/pytest tests/test_notify_engine.py -q`
Expected: PASS.

- [ ] **Step 9: Write the failing hook tests**

Append to `tests/test_sync.py`:

```python
def test_on_finished_runs_after_every_sync_and_never_breaks_one(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    calls = []
    sync.on_finished = lambda: calls.append("done")
    gateway.sync_script = [sync_page(), PlaidError("ITEM_LOGIN_REQUIRED")]
    assert sync.sync_item(item_id, "manual").ok is True
    assert sync.sync_item(item_id, "manual").ok is False
    assert calls == ["done", "done"]
    sync.on_finished = lambda: 1 / 0
    gateway.sync_script = [sync_page(next_cursor="c2")]
    assert sync.sync_item(item_id, "manual").ok is True
```

Append to `tests/test_webhook.py` (use the file's existing imports of `handle_event`,
`seed_item`, `RecordingSync` and `InlineExecutor`; add any that are missing):

```python
def test_status_changes_request_a_notification_check(engine, cipher):
    seed_item(engine, cipher)
    calls = []

    def send(payload):
        return handle_event({**payload, "item_id": "item-1"}, engine=engine,
                            sync=RecordingSync(), executor=InlineExecutor(),
                            on_status=lambda: calls.append(payload["webhook_code"]))

    send({"webhook_type": "ITEM", "webhook_code": "PENDING_EXPIRATION"})
    send({"webhook_type": "ITEM", "webhook_code": "ERROR",
          "error": {"error_code": "ITEM_LOGIN_REQUIRED"}})
    send({"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE"})
    assert calls == ["PENDING_EXPIRATION", "ERROR"]
```

Append to `tests/test_gmail_service.py`:

```python
def test_reconnect_mark_requests_a_notification_check(engine, cipher, google, ids):
    with engine.begin() as c:
        email_repo.upsert_account(c, address="c@example.com", refresh_token_enc="garbage", now=NOW)
    calls = []
    EmailService(engine, google, cipher, on_reconnect=lambda: calls.append(1)).search(
        query="invoice")
    assert calls == [1]
```

Run: `.venv/bin/pytest tests/test_sync.py tests/test_webhook.py tests/test_gmail_service.py -q`
Expected: the three new tests FAIL.

- [ ] **Step 10: The hooks**

`src/mintage/sync.py`:
- in `SyncEngine.__init__`, add at the end:
  `self.on_finished: Callable[[], None] | None = None  # set by the app when push is on`
- replace `sync_item` with:

```python
    def sync_item(self, item_id: int, trigger: str) -> SyncResult:
        with self._lock:
            try:
                result = self._sync_locked(item_id, trigger)
            except Exception as exc:  # never let a sync crash the scheduler/webhook
                code = type(exc).__name__
                log.warning("sync failed", extra={"event": "sync", "item_id": item_id,
                                                  "trigger": trigger, "error_code": code})
                self._record_failure(item_id, trigger, iso(self._clock()), code)
                result = SyncResult(item_id, ok=False, error_code=code)
        self._finished()
        return result

    def _finished(self) -> None:
        """Tells the notifier a sync ended (it only queues a check; it never blocks here)."""
        if self.on_finished is None:
            return
        try:
            self.on_finished()
        except Exception as exc:
            log.warning("notification hook failed",
                        extra={"event": "notify", "error_code": type(exc).__name__})
```

`src/mintage/webhook.py`:
- `handle_event` (`Callable` is already imported in this module) gains a
  keyword `on_status: Callable[[], None] | None = None`, and in both status branches, right
  after the `with engine.begin()` block that calls `repo.set_item_status`, add
  `_notify(on_status)`. Add the helper above `handle_event`:

```python
def _notify(on_status: Callable[[], None] | None) -> None:
    if on_status is None:
        return
    try:
        on_status()
    except Exception as exc:
        log.warning("notification hook failed",
                    extra={"event": "notify", "error_code": type(exc).__name__})
```

- `register_webhook_route` gains `on_status: Callable[[], None] | None = None` and passes
  `on_status=on_status` to `handle_event`.

`src/mintage/gmail/service.py`:
- `EmailService.__init__` gains the keyword `on_reconnect: Callable[[], None] | None = None`
  (after `pdf_extractor`) and stores `self._on_reconnect = on_reconnect`.
- at the end of `_mark_reconnect`, after the log line:

```python
        if self._on_reconnect is not None:
            try:
                self._on_reconnect()
            except Exception as exc:
                log.warning("notification hook failed",
                            extra={"event": "notify", "error_code": type(exc).__name__})
```

- [ ] **Step 11: Baseline on the first device, and app wiring**

`src/mintage/admin/deps.py`: add `notifier: object = None` after `push: object = None`.

`src/mintage/admin/notifications_api.py`: add `from starlette.concurrency import run_in_threadpool`.
In `subscribe`, the `with deps.engine.begin()` block becomes a function run in a worker thread
(the baseline reads 25 months of transactions; it must not block the event loop):

```python
        name = device_name(request.headers.get("user-agent"))

        def save() -> int:
            # With pysqlite the baseline's SELECTs run before SQLite's deferred BEGIN; its
            # writes and the device row commit together, so an evaluation sees both or neither.
            # Its writes are insert_ignore, so racing the push thread only drops a duplicate.
            with deps.engine.begin() as conn:
                if deps.notifier is not None and notify_repo.count_devices(conn) == 0:
                    deps.notifier.baseline(conn)
                return notify_repo.upsert_device(
                    conn, endpoint=sub.endpoint, keys_enc=deps.push.encrypt_keys(sub), name=name,
                    session_id=guard.id, now=iso(deps.clock()), types=types)

        device_id = await run_in_threadpool(save)
```

`src/mintage/app.py`:
- import `from mintage.notify.engine import Notifier`.
- after the `push = ...` block:

```python
    notifier = Notifier(engine, push, clock) if push is not None else None
    on_change = notifier.request_evaluation if notifier is not None else None
    sync.on_finished = on_change
```

- `EmailService(engine, google, cipher)` → `EmailService(engine, google, cipher, on_reconnect=on_change)`.
- `register_webhook_route(...)` gains `on_status=on_change`.
- `AdminDeps(...)` gains `notifier=notifier`.

`tests/test_notifications_api.py`: in `build`, create the notifier and pass it (add imports
`from datetime import date`, `from mintage.notify.engine import Notifier`,
`from mintage.store import repo`, `from tests.factories import plaid_account, plaid_txn, seed_item`):

```python
    push = (PushService(engine, cipher, sender, clock, executor=InlineExecutor())
            if enabled else None)
    notifier = Notifier(engine, push, clock) if push is not None else None
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=clock, push=push,
                     notifier=notifier)
```

and append:

```python
def test_first_device_records_a_baseline_instead_of_pushing_old_alerts(ctx, engine, cipher):
    client, deps, session, sender = ctx
    item = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item, accounts=[plaid_account()], modified=[], removed=[],
                        cursor="c", now="2026-11-29T01:00:00+00:00",
                        added=[plaid_txn(transaction_id="tv", merchant_name="TV Store",
                                         amount=900.0, date=date(2026, 11, 28))])
    client.post("/admin/api/notifications/devices", json=subscription(), headers=h(session))
    with engine.connect() as c:
        assert notify_repo.existing_keys(c, ["alert:new_merchant:tv"]) == {
            "alert:new_merchant:tv"}
    deps.notifier.evaluate()
    assert sender.sent == []
```

- [ ] **Step 12: A `txn` filter so the over-limit tap opens that transaction**

No existing filter fits: the page has no exact-day filter, and `merchant=` would put bank text in
the URL. Add a minimal one.

Append to `tests/test_insights_api.py`:

```python
def test_transactions_filter_by_id(ctx):
    client, _ = ctx
    q = "/admin/api/transactions?start=2026-11-01&end=2026-11-30"
    body = client.get(q + "&txn=t001").json()
    assert body["total"] == 1 and [r["id"] for r in body["rows"]] == ["t001"]
    assert client.get(q + "&txn=nope").json()["total"] == 0
    bad = client.get(q + "&txn=" + "x" * 200)
    assert bad.status_code == 400
```

Append to `web/src/pages/TransactionsPage.test.tsx` (inside `describe("TransactionsPage", ...)`;
add `waitFor` to the testing-library import if missing):

```tsx
  it("opens one transaction from a notification link", async () => {
    const list = vi.spyOn(apiModule.api, "transactions").mockResolvedValue({ total: 0, rows: [] });
    renderPage("/transactions?account=acc-1&txn=flight");
    await waitFor(() => expect(list).toHaveBeenCalledWith(expect.objectContaining({ txn: "flight" })));
    await userEvent.click(await screen.findByRole("button", { name: "Remove transaction filter: One transaction" }));
    expect(screen.getByTestId("where")).not.toHaveTextContent("txn=");
  });
```

(Check the file imports `userEvent`; add `import userEvent from "@testing-library/user-event";` if not.)

Run: `.venv/bin/pytest tests/test_insights_api.py -q && (cd web && npx vitest run src/pages/TransactionsPage.test.tsx)`
Expected: the new tests FAIL.

Implement:
- `src/mintage/store/queries.py`: add `transaction_id: str | None = None` as the last field of
  `TxnFilter`, and in `search_transactions`, after the `category_exact` condition:
  `if f.transaction_id is not None: conds.append(t.c.plaid_transaction_id == f.transaction_id)`
  (on two lines).
- `src/mintage/admin/insights_api.py`: add `TXN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")`
  next to `CATEGORY_RE`; in the `transactions` route, after the category check:

```python
        txn = qp.get("txn") or None
        if txn is not None and not TXN_ID_RE.fullmatch(txn):
            return json_error(400, "That isn't a transaction id.")
```

  and pass `transaction_id=txn` to `TxnFilter(...)`.
- `web/src/components/TransactionList.tsx`: add `txn?: string` to `TxnFilter`; destructure
  `txn = ""` with the others, add `txn` to the `queryKey` array and to the `api.transactions({...})`
  call (the API's `query()` drops empty values).
- `web/src/pages/TransactionsPage.tsx`: `const txn = params.get("txn") ?? "";`, pass `txn` in the
  `TransactionList` filter, and include it in the chips: change the condition to
  `(merchant || category || txn)` and add
  `{txn && <FilterChip kind="Transaction" label="One transaction" onRemove={() => patch({ txn: "" })} />}`.

Run the two test commands again. Expected: PASS.

- [ ] **Step 13: Run everything**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check src tests && (cd web && npx vitest run && npx tsc -b --noEmit)`
Expected: PASS.

- [ ] **Step 14: Commit**

```bash
git add src/mintage/notify src/mintage/store/repo.py src/mintage/store/queries.py src/mintage/sync.py src/mintage/webhook.py src/mintage/gmail/service.py src/mintage/admin/deps.py src/mintage/admin/notifications_api.py src/mintage/admin/insights_api.py src/mintage/app.py tests/push_fakes.py tests/test_notify_settings.py tests/test_notify_engine.py tests/test_sync.py tests/test_webhook.py tests/test_gmail_service.py tests/test_notifications_api.py tests/test_insights_api.py web/src/components/TransactionList.tsx web/src/pages/TransactionsPage.tsx web/src/pages/TransactionsPage.test.tsx
git commit -m "feat(push): notify on unusual charges, over-limit charges and connection problems" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Clock loop (bills, weekly digest, quiet hours)

**Files:**
- Create: `src/mintage/notify/schedule.py`
- Modify: `src/mintage/notify/content.py` (bill, digest), `src/mintage/notify/triggers.py` (bills, digest), `src/mintage/notify/engine.py` (quiet queue, `tick`, `notify_loop`, baseline with bills)
- Modify: `src/mintage/app.py` (start the loop in the lifespan; give the notifier the session store)
- Test: `tests/test_notify_schedule.py` (create)

**Interfaces:**
- Consumes: everything from Task 8; `SessionStore.sweep_expired()` (Task 2);
  `PushService.deliver(msg, *, types=None)` (Task 6).
- Produces: `schedule.hhmm(text) -> time`, `schedule.is_quiet(s, local: datetime) -> bool`,
  `schedule.quiet_ends_at(s, local: datetime) -> datetime`, `schedule.due(local: datetime, at: str) -> bool`,
  `schedule.week_key(d: date) -> str`; `content.bill(item, days, key) -> Message`,
  `content.digest(total_cents, usual_cents, top, to_review, currency) -> Message`,
  `content.category_label(code) -> str`; `triggers.recurring_key(merchant, currency) -> str`,
  `triggers.bill_candidates(conn, today, s) -> list[Candidate]`,
  `triggers.digest_candidate(conn, today, thresholds) -> Candidate`;
  `content.away_summary(counts: dict[str, int]) -> Message`;
  `Notifier(engine, push, clock=utcnow, sessions=None)` (new keyword), `Notifier.tick()`,
  `Notifier.submit_tick()`; `engine.notify_loop(notifier, interval=TICK_SECONDS)`,
  `TICK_SECONDS = 60`, `SWEEP_EVERY = timedelta(hours=1)`, `QUIET_TYPES = ("alerts", "connection")`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_notify_schedule.py`:

```python
import asyncio
import contextlib
from datetime import UTC, date, datetime, timedelta

import pytest

from mintage.notify import schedule
from mintage.notify.engine import notify_loop
from mintage.notify.settings import NotifySettings
from mintage.notify.triggers import recurring_key
from mintage.store import email_repo, notify_repo, repo
from tests.factories import seed_item
from tests.push_fakes import (
    Clock,
    add_device,
    add_txns,
    charge,
    make_notifier,
    save_prefs,
    sent,
)


def at(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


@pytest.fixture
def item(engine, cipher):
    return seed_item(engine, cipher)


def monthly_bill(engine, item_id, due: date, merchant="Netflix", amount=15.99):
    """Five monthly charges 30 days apart, so recurring detection expects the next on `due`."""
    add_txns(engine, item_id, *[charge(f"{merchant}-{k}", merchant, amount,
                                       due - timedelta(days=30 * k)) for k in range(1, 6)])


def bill_key(merchant, due):
    return f"bill:{recurring_key(merchant, 'USD')}:{due}"


# ---- pure rules ----------------------------------------------------------------

@pytest.mark.parametrize("start,end,now,quiet", [
    ("22:00", "07:00", "23:30", True), ("22:00", "07:00", "06:59", True),
    ("22:00", "07:00", "07:00", False), ("22:00", "07:00", "12:00", False),
    ("13:00", "15:00", "14:00", True), ("13:00", "15:00", "15:00", False),
    ("08:00", "08:00", "08:00", False),
])
def test_is_quiet(start, end, now, quiet):
    h, m = map(int, now.split(":"))
    local = at(2026, 11, 29, h, m)
    assert schedule.is_quiet(NotifySettings(quiet_start=start, quiet_end=end), local) is quiet
    off = NotifySettings(quiet_enabled=False, quiet_start=start, quiet_end=end)
    assert schedule.is_quiet(off, local) is False


def test_quiet_end_due_and_week_keys():
    s = NotifySettings()
    assert schedule.quiet_ends_at(s, at(2026, 11, 29, 23)) == at(2026, 11, 30, 7)
    assert schedule.quiet_ends_at(s, at(2026, 11, 29, 3)) == at(2026, 11, 29, 7)
    assert schedule.due(at(2026, 11, 29, 8), "08:00") and not schedule.due(at(2026, 11, 29, 7, 59), "08:00")
    assert schedule.week_key(date(2026, 11, 29)) == "2026-W48"
    assert schedule.week_key(date(2027, 1, 1)) == "2026-W53"


# ---- bills ---------------------------------------------------------------------

def test_bill_goes_out_once_at_the_bill_hour_even_across_restarts(engine, cipher, item):
    clock = Clock(at(2026, 11, 29, 7, 59))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"bills"}))
    monthly_bill(engine, item, date(2026, 11, 30))
    notifier.tick()
    assert sender.sent == []
    for minute in (0, 1):
        clock.now = at(2026, 11, 29, 8, minute)
        notifier.tick()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "Netflix tomorrow", "body": "Usually $15.99 on Checking ••0001",
        "url": "/admin/recurring", "tag": bill_key("Netflix", "2026-11-30")}]
    assert sender.sent[0]["urgency"] == "normal"
    restarted, again = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 9)))
    restarted.tick()
    assert again.sent == []


def test_bill_missed_while_down_goes_out_later_that_day(engine, cipher, item):
    notifier, sender = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 15)))
    add_device(engine, cipher)
    monthly_bill(engine, item, date(2026, 11, 30))
    notifier.tick()
    assert sender.titles == ["Netflix tomorrow"]


def test_bill_lead_time_and_mutes(engine, cipher, item):
    add_device(engine, cipher)
    monthly_bill(engine, item, date(2026, 12, 2))  # 3 days away
    monthly_bill(engine, item, date(2026, 11, 30), merchant="Spotify", amount=11.99)
    save_prefs(engine, types=frozenset({"bills"}), muted_merchants=frozenset({"Spotify"}))
    notifier, sender = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 9)))
    notifier.tick()
    assert sender.sent == []  # Netflix is too far off; Spotify is muted
    assert sent(engine) == {bill_key("Spotify", "2026-11-30"): False}
    save_prefs(engine, types=frozenset({"bills"}), bill_lead_days=3,
               muted_merchants=frozenset({"Spotify"}))
    later, sender = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 10)))
    later.tick()
    assert sender.titles == ["Netflix in 3 days"]


def test_bill_hour_across_spring_forward(engine, cipher, item):
    clock = Clock(at(2026, 3, 8, 6, 59))  # 01:59 EST
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"bills"}), timezone="America/New_York",
               bill_time="02:30")  # a time that doesn't exist on this day
    monthly_bill(engine, item, date(2026, 3, 9))
    notifier.tick()
    assert sender.sent == []
    clock.now = at(2026, 3, 8, 7, 0)  # 03:00 EDT
    notifier.tick()
    assert sender.titles == ["Netflix tomorrow"]


def test_bill_hour_across_fall_back(engine, cipher, item):
    clock = Clock(at(2026, 11, 1, 5, 29))  # 01:29 EDT
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"bills"}), timezone="America/New_York",
               bill_time="01:30")  # happens twice on this day
    monthly_bill(engine, item, date(2026, 11, 2))
    notifier.tick()
    clock.now = at(2026, 11, 1, 5, 30)  # 01:30 EDT
    notifier.tick()
    assert sender.titles == ["Netflix tomorrow"]
    restarted, again = make_notifier(engine, cipher, Clock(at(2026, 11, 1, 6, 30)))  # 01:30 EST
    restarted.tick()
    assert again.sent == []


# ---- digest --------------------------------------------------------------------

def test_weekly_digest(engine, cipher, item):
    sunday = date(2026, 11, 29)
    add_txns(engine, item, *[charge(f"wf{k}", "Whole Foods", 500.0, sunday - timedelta(days=7 * k))
                             for k in range(1, 13)],
             charge("wf0", "Whole Foods", 410.0, date(2026, 11, 27)))
    clock = Clock(at(2026, 11, 29, 17, 59))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"digest"}))
    notifier.tick()
    assert sender.sent == []
    clock.now = at(2026, 11, 29, 18, 0)
    notifier.tick()
    notifier.tick()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "Your week: $410 spent",
        "body": "18% under usual · top: Food and drink $410 · nothing to review",
        "url": "/admin/spending", "tag": "digest"}]
    assert sent(engine) == {"digest:2026-W48": True}
    monday, again = make_notifier(engine, cipher, Clock(at(2026, 11, 30, 18, 30)))
    monday.tick()
    assert again.sent == []


# ---- quiet hours ---------------------------------------------------------------

def test_alerts_wait_for_quiet_hours_to_end(engine, cipher, item):
    clock = Clock(at(2026, 11, 29, 23))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"alerts"}))
    add_txns(engine, item, charge("tv", "TV Store", 900.0))
    notifier.evaluate()
    assert sender.sent == []
    with engine.connect() as c:
        assert [r["due_at"] for r in notify_repo.queued(c)] == ["2026-11-30T07:00:00+00:00"]
    clock.now = at(2026, 11, 30, 6, 59)
    notifier.tick()
    assert sender.sent == []
    clock.now = at(2026, 11, 30, 7, 0)
    notifier.tick()
    notifier.tick()
    assert sender.titles == ["Unusual charge: TV Store"]


def test_a_quiet_flush_of_more_than_three_is_one_summary(engine, cipher, item):
    clock = Clock(at(2026, 11, 29, 23))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"alerts", "connection"}))
    add_txns(engine, item, charge("a", "Shop A", 100.0), charge("b", "Shop B", 100.0))
    with engine.begin() as c:
        repo.set_item_status(c, item, "login_required", "ITEM_LOGIN_REQUIRED")
        acct = email_repo.upsert_account(c, address="me@example.com", refresh_token_enc="t",
                                         now="2026-11-29T01:00:00+00:00")
        email_repo.set_status(c, acct, "needs_reconnect", "invalid_grant")
    notifier.evaluate()  # 2 alerts + 2 connection problems, all held
    clock.now = at(2026, 11, 30, 7)
    notifier.tick()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "4 notifications while you were away",
        "body": "2 unusual charges · 2 connection problems", "url": "/admin/dashboard",
        "tag": "away-summary"}]
    assert sender.sent[0]["urgency"] == "high"


def test_a_flush_drops_connection_problems_that_resolved(engine, cipher, item):
    clock = Clock(at(2026, 11, 29, 23))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    add_txns(engine, item)
    with engine.begin() as c:
        repo.set_item_status(c, item, "login_required", "ITEM_LOGIN_REQUIRED")
    notifier.evaluate()
    with engine.begin() as c:  # fixed overnight
        repo.set_item_status(c, item, "ok", None)
    clock.now = at(2026, 11, 30, 7)
    notifier.tick()
    assert sender.sent == []
    with engine.connect() as c:
        assert notify_repo.queued(c) == []


def test_clock_sweeps_expired_sessions_and_their_devices_hourly(engine, cipher):
    from mintage.admin.sessions import SessionStore
    from mintage.notify.engine import Notifier
    from mintage.notify.push import PushService
    from tests.fakes import InlineExecutor
    from tests.push_fakes import FakePushSender

    clock = Clock(at(2026, 11, 29, 12))
    sessions = SessionStore(engine, clock)
    _, tab = sessions.create()
    _, phone = sessions.create(remember=True, device="iPhone · Safari")
    add_device(engine, cipher, endpoint="https://fcm.googleapis.com/fcm/send/tab",
               session_id=tab.id)
    add_device(engine, cipher, endpoint="https://fcm.googleapis.com/fcm/send/phone",
               session_id=phone.id)
    push = PushService(engine, cipher, FakePushSender(), clock, executor=InlineExecutor())
    notifier = Notifier(engine, push, clock, sessions=sessions)
    notifier.tick()  # first tick sweeps; nothing expired yet
    clock.now = at(2026, 11, 29, 20, 30)  # the tab's 8 hours are over
    notifier.tick()
    with engine.connect() as c:
        assert [d["session_id"] for d in notify_repo.list_devices(c)] == [phone.id]


def test_turning_quiet_hours_off_flushes_at_the_next_tick(engine, cipher, item):
    clock = Clock(at(2026, 11, 29, 23))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"alerts"}))
    add_txns(engine, item, charge("tv", "TV Store", 900.0))
    notifier.evaluate()
    save_prefs(engine, types=frozenset({"alerts"}), quiet_enabled=False)
    clock.now = at(2026, 11, 29, 23, 1)
    notifier.tick()
    assert sender.titles == ["Unusual charge: TV Store"]


def test_bills_are_sent_inside_quiet_hours_when_set_there(engine, cipher, item):
    notifier, sender = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 23)))
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"bills"}), bill_time="23:00")
    monthly_bill(engine, item, date(2026, 11, 30))
    notifier.tick()
    assert sender.titles == ["Netflix tomorrow"]


def test_first_device_baseline_includes_bills(engine, cipher, item):
    monthly_bill(engine, item, date(2026, 11, 30))
    clock = Clock(at(2026, 11, 29, 7))
    notifier, sender = make_notifier(engine, cipher, clock)
    with engine.begin() as c:
        notifier.baseline(c)
    add_device(engine, cipher)
    clock.now = at(2026, 11, 29, 8)
    notifier.tick()
    assert sender.sent == []
    assert sent(engine)[bill_key("Netflix", "2026-11-30")] is False


async def test_notify_loop_ticks_until_cancelled():
    ticks = []

    class Fake:
        def submit_tick(self):
            ticks.append(1)

    task = asyncio.create_task(notify_loop(Fake(), interval=0.01))
    await asyncio.sleep(0.05)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert len(ticks) >= 2
```

Run: `.venv/bin/pytest tests/test_notify_schedule.py -q`
Expected: FAIL (`mintage.notify.schedule` missing).

- [ ] **Step 2: `src/mintage/notify/schedule.py`**

```python
"""Local-time rules: quiet hours, due times and ISO week keys. Times are compared on the
local wall clock (zoneinfo), so daylight-saving changes need no special cases: after a
spring-forward gap the first tick past the gap is due, and after a fall-back repeat the
once-only keys stop a second send."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from mintage.notify.settings import NotifySettings


def hhmm(text: str) -> time:
    return time.fromisoformat(text)


def is_quiet(s: NotifySettings, local: datetime) -> bool:
    if not s.quiet_enabled:
        return False
    start, end, now = hhmm(s.quiet_start), hhmm(s.quiet_end), local.time()
    if start == end:
        return False
    return start <= now < end if start < end else (now >= start or now < end)


def quiet_ends_at(s: NotifySettings, local: datetime) -> datetime:
    """The next time quiet hours end after `local` (an aware local datetime)."""
    end = hhmm(s.quiet_end)
    today = datetime.combine(local.date(), end, tzinfo=local.tzinfo)
    if today > local:
        return today
    return datetime.combine(local.date() + timedelta(days=1), end, tzinfo=local.tzinfo)


def due(local: datetime, at: str) -> bool:
    """From `at` (local HH:MM) until midnight."""
    return local.time() >= hhmm(at)


def week_key(d: date) -> str:
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"
```

- [ ] **Step 3: Bill and digest text**

Append to `src/mintage/notify/content.py`:

```python
RECURRING_URL = "/admin/recurring"
SPENDING_URL = "/admin/spending"


def category_label(code: str | None) -> str:
    return (code or "UNCATEGORIZED").replace("_", " ").capitalize()


def bill(item: dict, days: int, key: str) -> Message:
    """An active recurring charge (from rows.recurring_summary) due in `days` days."""
    when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
    body = f"Usually {money(item['typical_cents'], item['currency'])}"
    if item["accounts"]:
        acct = item["accounts"][0]  # most recently used
        body += f" on {account_label(acct['name'], acct['mask'])}"
    return Message("bills", f"{trim(item['merchant'])} {when}", body, RECURRING_URL, key)


AWAY_LABELS = {"alerts": ("unusual charge", "unusual charges"),
               "connection": ("connection problem", "connection problems")}


def away_summary(counts: dict[str, int]) -> Message:
    """One message for a quiet-hours flush of more than 3, whatever their types."""
    total = sum(counts.values())
    parts = [f"{n} {AWAY_LABELS[t][0] if n == 1 else AWAY_LABELS[t][1]}"
             for t, n in counts.items() if n and t in AWAY_LABELS]
    type_ = "alerts" if counts.get("alerts") else "connection"  # both are urgent
    return Message(type_, f"{total} notifications while you were away", " · ".join(parts),
                   "/admin/dashboard", "away-summary")


def digest(total_cents: int, usual_cents: int, top: dict | None, to_review: int,
           currency: str) -> Message:
    parts = []
    if usual_cents > 0:
        pct = round(abs(total_cents - usual_cents) * 100 / usual_cents)
        direction = "under" if total_cents < usual_cents else "over"
        parts.append("about usual" if pct == 0 else f"{pct}% {direction} usual")
    if top is not None:
        parts.append(f"top: {category_label(top['key'])} "
                     f"{whole_money(top['total_cents'], currency)}")
    parts.append(f"{to_review} to review" if to_review else "nothing to review")
    return Message("digest", f"Your week: {whole_money(total_cents, currency)} spent",
                   " · ".join(parts), SPENDING_URL, "digest")
```

- [ ] **Step 4: Bill and digest candidates**

`src/mintage/notify/triggers.py`: add imports `import hashlib`,
`from mintage.insights import spending as insight_spending`,
`from mintage.notify import schedule`, `from mintage.store import queries`,
`from mintage.store import settings as store_settings`,
`from mintage.store.queries import SummaryFilter`. Append:

```python
DIGEST_USUAL_WEEKS = 12


def recurring_key(merchant: str, currency: str) -> str:
    """Stable id for a recurring charge; keeps bank text out of notification keys."""
    return hashlib.sha256(f"{merchant}\x1f{currency}".encode()).hexdigest()[:16]


def bill_candidates(conn: Connection, today: date, s: NotifySettings) -> list[Candidate]:
    """Active recurring charges (as the spending rules define them) due within the lead time."""
    out = []
    for it in rows.recurring_summary(conn, today)["out"]:
        days = (date.fromisoformat(it["next_date"]) - today).days
        if not 0 <= days <= s.bill_lead_days:
            continue
        acct = it["accounts"][0] if it["accounts"] else None
        muted = (it["merchant"] in s.muted_merchants
                 or (acct is not None and acct["account_id"] in s.muted_accounts))
        key = f"bill:{recurring_key(it['merchant'], it['currency'])}:{it['next_date']}"
        out.append(Candidate(key, content.bill(it, days, key), muted))
    return out


def _spending(conn: Connection, rules, start: date, end: date) -> list[dict]:
    return queries.summarize(conn, SummaryFilter(start=start, end=end, group_by="category",
                                                 direction="out", top_n=rows.ALL), rules)


def digest_candidate(conn: Connection, today: date,
                     thresholds: AlertThresholds) -> Candidate:
    """The 7 days ending today against the average week of the 12 before, spending rules
    applied, in the main currency; plus how many Worth a look items are open."""
    rules = store_settings.load_rules(conn)
    start = today - timedelta(days=6)
    week = _spending(conn, rules, start, today)
    prior = _spending(conn, rules, start - timedelta(weeks=DIGEST_USUAL_WEEKS),
                      start - timedelta(days=1))
    currency, _ = insight_spending.pick_currency(week + prior)
    this = insight_spending.by_currency(week).get(currency, {"total_cents": 0, "groups": []})
    before = insight_spending.by_currency(prior).get(currency, {"total_cents": 0})
    usual = round(before["total_cents"] / DIGEST_USUAL_WEEKS)
    top = this["groups"][0] if this["groups"] else None
    to_review = len(rows.alert_list(conn, today, False, thresholds)["items"])
    return Candidate(f"digest:{schedule.week_key(today)}",
                     content.digest(this["total_cents"], usual, top, to_review, currency))
```

- [ ] **Step 5: Quiet hours, the tick and the loop in the engine**

`src/mintage/notify/engine.py`:
- add imports `import asyncio`, `import contextlib`, `import json`,
  `from concurrent.futures import Future`, `from dataclasses import asdict`; change
  `from datetime import datetime` to `from datetime import date, datetime`; and import
  `schedule` with the others: `from mintage.notify import content, schedule, triggers`.
- constants after `SUMMARY_OVER`:

```python
QUIET_TYPES = ("alerts", "connection")  # bills and the digest are scheduled, so never held
TICK_SECONDS = 60
```

- `__init__` gains a keyword `sessions=None` (a `SessionStore`, for the hourly sweep) and keeps
  it as `self._sessions`; also add `self._bills_day: date | None = None`,
  `self._digest_day: date | None = None` (in-memory "already ran today"; after a restart the keys
  stop repeats) and `self._swept_at: datetime | None = None`. Add `from datetime import timedelta`
  to the `datetime` import and the constant `SWEEP_EVERY = timedelta(hours=1)`.
- `baseline` gains bills; replace its `found = alerts + problems` line with:

```python
        today = now.astimezone(s.zone()).date()
        found = alerts + problems + triggers.bill_candidates(conn, today, s)
```

- in `_dispatch`, replace the final `if loud:` block with:

```python
        if not loud:
            return
        local = now.astimezone(s.zone())
        if type_ in QUIET_TYPES and schedule.is_quiet(s, local):
            due_at = iso(schedule.quiet_ends_at(s, local))
            with self._engine.begin() as conn:
                for c in loud:
                    notify_repo.enqueue(conn, key=c.key, type_=type_, payload=asdict(c.message),
                                        due_at=due_at)
            return
        self._send(type_, [c.message for c in loud])
```

- add these methods to `Notifier`:

```python
    def submit_tick(self):
        return self._push.submit(self._tick_safely)

    def _tick_safely(self) -> None:
        try:
            self.tick()
        except Exception as exc:
            log.error("notification clock failed",
                      extra={"event": "notify", "error_code": type(exc).__name__})

    def tick(self) -> None:
        """Every minute: hourly, sweep expired sessions (and their push devices); flush held
        messages once quiet hours are over; bills from the bill hour and the digest from its
        time on its day (each checked once a day)."""
        now = self._clock()
        if self._sessions is not None and (self._swept_at is None
                                           or now - self._swept_at >= SWEEP_EVERY):
            self._swept_at = now
            gone = self._sessions.sweep_expired()
            if gone:
                log.info("expired sessions swept", extra={"event": "notify", "count": gone})
        with self._engine.connect() as conn:
            if notify_repo.count_devices(conn) == 0:
                return
            s = load_notify_settings(conn)
        local = now.astimezone(s.zone())
        today = local.date()
        if not schedule.is_quiet(s, local):
            self._flush(s, now)
        if self._bills_day != today and schedule.due(local, s.bill_time):
            self._bills_day = today
            with self._engine.connect() as conn:
                bills = triggers.bill_candidates(conn, today, s)
            self._dispatch("bills", bills, s, now)
        if (self._digest_day != today and local.weekday() == s.digest_day
                and schedule.due(local, s.digest_time)):
            self._digest_day = today
            with self._engine.connect() as conn:
                digest = triggers.digest_candidate(conn, today,
                                                   store_settings.load_thresholds(conn))
            self._dispatch("digest", [digest], s, now)

    def _flush(self, s: NotifySettings, now: datetime) -> None:
        """Sends what quiet hours held: connection problems that resolved meanwhile are
        dropped; more than 3 messages in all become one summary."""
        with self._engine.connect() as conn:
            waiting = notify_repo.queued(conn)
            if not waiting:
                return
            still_broken = {c.key for c in triggers.connection_candidates(conn, now, s.zone())}
        with self._engine.begin() as conn:
            notify_repo.delete_queued(conn, [r["id"] for r in waiting])
        messages: list[Message] = []
        for r in waiting:
            if r["type"] == "connection" and r["key"] not in still_broken:
                continue
            try:
                messages.append(Message(**json.loads(r["payload"])))
            except (TypeError, ValueError):
                continue
        if len(messages) > SUMMARY_OVER:
            counts: dict[str, int] = {}
            for m in messages:
                counts[m.type] = counts.get(m.type, 0) + 1
            self._push.deliver(content.away_summary(counts), types=frozenset(counts))
            return
        for msg in messages:
            self._push.deliver(msg)
```

- at module level, after the class:

```python
async def notify_loop(notifier: Notifier, interval: float = TICK_SECONDS) -> None:
    """Started in the app lifespan, like the backup loop. The work runs on the push thread."""
    while True:
        pending = notifier.submit_tick()
        if isinstance(pending, Future):
            with contextlib.suppress(Exception):  # _tick_safely logs its own failures
                await asyncio.wrap_future(pending)
        await asyncio.sleep(interval)
```

- [ ] **Step 6: Start the loop**

`src/mintage/app.py`: import `notify_loop` from `mintage.notify.engine`. Create the session store
once, before the notifier (`sessions = SessionStore(engine, clock)`), pass it to both
`Notifier(engine, push, clock, sessions=sessions)` and `AdminDeps(..., sessions=sessions, ...)`.
In the lifespan, after `backup_task` is created:

```python
            notify_task = (asyncio.create_task(notify_loop(notifier))
                           if notifier is not None else None)
```

and add `notify_task` to the `for t in (...)` cancel tuple.

- [ ] **Step 7: Run everything**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check src tests`
Expected: PASS (including `test_push_routes_only_when_configured`, whose lifespan now runs one
tick with no devices).

- [ ] **Step 8: Commit**

```bash
git add src/mintage/notify src/mintage/app.py tests/test_notify_schedule.py
git commit -m "feat(push): bill reminders, weekly digest and quiet hours on a DST-safe clock" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Notification settings API and the Settings → Notifications page

**Files:**
- Modify: `src/mintage/admin/notifications_api.py` (settings routes)
- Modify: `web/src/lib/types.ts`, `web/src/lib/api.ts`
- Create: `web/src/lib/push.ts`
- Create: `web/src/pages/NotificationsPage.tsx`, `web/src/pages/NotificationsPage.test.tsx`
- Modify: `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/components/Layout.test.tsx`
- Test: `tests/test_notifications_api.py` (append)

**Interfaces:**
- Consumes: `parse_settings`, `to_dict`, `load_notify_settings`, `save_notify_settings`,
  `NotifySettingsError` (Task 8); all routes from Tasks 2, 5 and 7; `isStandalone`, `WORKER_URL` (Tasks 2-3).
- Produces: `GET/PUT /admin/api/notifications/settings` (push enabled only) with the `to_dict`
  shape; web types `NotifyType`, `PushDevice`, `NotificationsStatus`, `NotifySettings`,
  `AlertThresholds`, `AlertThresholdsPayload`, `RememberedDevice`, `PushSubscriptionBody`;
  `api.notifications`, `api.addPushDevice`, `api.setPushDeviceTypes`, `api.removePushDevice`,
  `api.testPushDevice`, `api.notifySettings`, `api.saveNotifySettings`, `api.alertThresholds`,
  `api.saveAlertThresholds`, `api.devices`, `api.signOutDevice`; `lib/push.ts`:
  `pushSupport(): "ok" | "install_first" | "unsupported"`, `savedDeviceId(): number | null`,
  `saveDeviceId(id: number | null)`, `subscribeThisDevice(publicKey): Promise<PushSubscriptionBody>`,
  `unsubscribeThisDevice(): Promise<void>`, `PushPermissionError`; route `/settings/notifications`.

- [ ] **Step 1: Write the failing API test**

Append to `tests/test_notifications_api.py`:

```python
def test_notification_settings_api(ctx, engine, cipher):
    client, _, session, _ = ctx
    item = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item, accounts=[plaid_account()], modified=[], removed=[],
                        cursor="c", now="2026-11-29T01:00:00+00:00",
                        added=[plaid_txn(transaction_id="n1", merchant_name="Netflix")])
    body = client.get("/admin/api/notifications/settings").json()
    assert body["quiet_hours"] == {"enabled": True, "start": "22:00", "end": "07:00"}
    assert body["timezone"] is None and body["bill_time"] == "08:00"
    new = {**body, "timezone": "America/New_York", "bill_time": "09:30",
           "muted_accounts": ["acc-1"], "muted_merchants": ["Netflix"]}
    r = client.put("/admin/api/notifications/settings", json=new, headers=h(session))
    assert r.status_code == 200 and r.json() == new
    assert client.get("/admin/api/notifications/settings").json() == new
    for patch, message in (({"muted_accounts": ["acc-404"]}, "muted accounts"),
                           ({"muted_merchants": ["Nobody"]}, "muted merchants"),
                           ({"timezone": "Nowhere/City"}, "time zone"),
                           ({"bill_time": "25:00"}, "bill reminder time")):
        bad = client.put("/admin/api/notifications/settings", json={**new, **patch},
                         headers=h(session))
        assert bad.status_code == 400 and message in bad.json()["error"], patch
    assert client.put("/admin/api/notifications/settings", json=new).status_code == 403


def test_settings_routes_need_push(settings, engine, cipher):
    client, _, _, _ = build(settings, engine, cipher, enabled=False)
    assert client.get("/admin/api/notifications/settings").status_code == 404
```

Run: `.venv/bin/pytest tests/test_notifications_api.py -q`
Expected: the two new tests FAIL (404 on the settings route).

- [ ] **Step 2: Settings routes**

`src/mintage/admin/notifications_api.py`: add imports `from sqlalchemy import Connection, select`,
`from mintage.notify.settings import NotifySettingsError, load_notify_settings, parse_settings, save_notify_settings, to_dict`,
`from mintage.store.queries import MERCHANT_KEY`,
`from mintage.store.schema import accounts as accounts_table`,
`from mintage.store.schema import transactions as transactions_table`. Module helpers:

```python
def _account_exists(conn: Connection, account_id: str) -> bool:
    return conn.execute(select(accounts_table.c.plaid_account_id)
                        .where(accounts_table.c.plaid_account_id == account_id)).first() is not None


def _merchant_exists(conn: Connection, merchant: str) -> bool:
    """A mute key must be a merchant as Mintage shows it (merchant name, else description)."""
    return conn.execute(select(transactions_table.c.plaid_transaction_id)
                        .where(MERCHANT_KEY == merchant).limit(1)).first() is not None
```

Inside `register_notifications_api`, after the test route:

```python
    @mcp.custom_route("/admin/api/notifications/settings", methods=["GET"])
    async def get_settings(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            return JSONResponse(to_dict(load_notify_settings(conn)))

    @mcp.custom_route("/admin/api/notifications/settings", methods=["PUT"])
    async def put_settings(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        body = await _json(request)
        with deps.engine.connect() as conn:
            try:
                s = parse_settings(body, account_exists=lambda a: _account_exists(conn, a),
                                   merchant_exists=lambda m: _merchant_exists(conn, m))
            except NotifySettingsError as exc:
                return json_error(400, str(exc))
        with deps.engine.begin() as conn:
            save_notify_settings(conn, s, iso(deps.clock()))
        log.info("notification settings saved", extra={"event": "settings"})
        return JSONResponse(to_dict(s))
```

Run: `.venv/bin/pytest tests/test_notifications_api.py -q`
Expected: PASS.

- [ ] **Step 3: Web types and API calls**

Append to `web/src/lib/types.ts`:

```ts
export type NotifyType = "alerts" | "connection" | "bills" | "digest";

export type PushDevice = {
  id: number;
  name: string;
  types: NotifyType[];
  created_at: string;
  last_success_at: string | null;
  failures: number;
  disabled_reason: string | null;
};

export type NotificationsStatus =
  | { enabled: false }
  | { enabled: true; public_key: string; this_session_remembered: boolean; devices: PushDevice[] };

export type NotifySettings = {
  types: NotifyType[];
  bill_lead_days: 0 | 1 | 3;
  bill_time: string;
  digest_day: number; // 0 = Monday … 6 = Sunday
  digest_time: string;
  quiet_hours: { enabled: boolean; start: string; end: string };
  timezone: string | null;
  over_limit_cents: number | null;
  muted_accounts: string[];
  muted_merchants: string[];
};

export type AlertThresholds = {
  large_factor: number;
  new_merchant_min_cents: number;
  duplicate_min_cents: number;
};
export type AlertThresholdsPayload = AlertThresholds & { defaults: AlertThresholds };

export type RememberedDevice = {
  id: number;
  name: string;
  created_at: string;
  last_used_at: string;
  current: boolean;
};

export type PushSubscriptionBody = {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  types?: NotifyType[];
};
```

`web/src/lib/api.ts`:
- add the new types to the `import type { ... } from "./types"` list.
- `mutate`'s `method` parameter becomes `"POST" | "PUT" | "DELETE"`.
- add to `api` (before `logout`):

```ts
  notifications: () => request<NotificationsStatus>("/admin/api/notifications"),
  addPushDevice: (sub: PushSubscriptionBody) =>
    mutate<{ id: number }>("/admin/api/notifications/devices", "POST", sub),
  setPushDeviceTypes: (id: number, types: NotifyType[]) =>
    mutate<{ ok: true }>(`/admin/api/notifications/devices/${id}`, "POST", { types }),
  removePushDevice: (id: number) =>
    mutate<{ ok: true }>(`/admin/api/notifications/devices/${id}`, "DELETE"),
  testPushDevice: (id: number) =>
    mutate<{ queued: true }>(`/admin/api/notifications/devices/${id}/test`, "POST"),
  notifySettings: () => request<NotifySettings>("/admin/api/notifications/settings"),
  saveNotifySettings: (s: NotifySettings) =>
    mutate<NotifySettings>("/admin/api/notifications/settings", "PUT", s),
  alertThresholds: () => request<AlertThresholdsPayload>("/admin/api/alert-thresholds"),
  saveAlertThresholds: (t: AlertThresholds) =>
    mutate<AlertThresholdsPayload>("/admin/api/alert-thresholds", "PUT", t),
  devices: () => request<{ devices: RememberedDevice[] }>("/admin/api/devices"),
  signOutDevice: (id: number) =>
    mutate<{ ok: true; signed_out_current: boolean }>(`/admin/api/devices/${id}/sign-out`, "POST"),
```

- add to `ERROR_TEXT`:

```ts
  unknown_push_device: "That device no longer gets notifications. Reload the page to see the current list.",
  unknown_device: "That device is already signed out. Reload the page to see the current list.",
```

- [ ] **Step 4: Browser push helpers**

Create `web/src/lib/push.ts`:

```ts
import { isStandalone, WORKER_URL } from "./pwa";
import type { PushSubscriptionBody } from "./types";

const DEVICE_KEY = "mintage.pushDeviceId"; // this browser's push device id (not financial data)

export class PushPermissionError extends Error {
  constructor() {
    super("permission_denied");
  }
}

function isIos(): boolean {
  return /iPhone|iPad|iPod/.test(navigator.userAgent)
    || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export type PushSupport = "ok" | "install_first" | "unsupported";

/** iPhone allows notifications only from the installed app, never from a Safari tab. */
export function pushSupport(): PushSupport {
  if (isIos() && !isStandalone()) return "install_first";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    return "unsupported";
  }
  return "ok";
}

export function savedDeviceId(): number | null {
  const id = Number(localStorage.getItem(DEVICE_KEY));
  return Number.isInteger(id) && id > 0 ? id : null;
}

export function saveDeviceId(id: number | null): void {
  if (id === null) localStorage.removeItem(DEVICE_KEY);
  else localStorage.setItem(DEVICE_KEY, String(id));
}

function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = base64url + "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob(padded.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** Asks for permission first (iOS only shows the prompt straight from a tap), then subscribes. */
export async function subscribeThisDevice(publicKey: string): Promise<PushSubscriptionBody> {
  if ((await Notification.requestPermission()) !== "granted") throw new PushPermissionError();
  const reg = await navigator.serviceWorker.register(WORKER_URL, { scope: "/admin/" });
  await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: keyBytes(publicKey),
  });
  const json = sub.toJSON();
  return { endpoint: json.endpoint ?? "", keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" } };
}

export async function unsubscribeThisDevice(): Promise<void> {
  const reg = await navigator.serviceWorker.getRegistration("/admin/");
  const sub = await reg?.pushManager.getSubscription();
  await sub?.unsubscribe();
}
```

(If `tsc` rejects the `Uint8Array<ArrayBuffer>` annotation with the installed TypeScript,
drop the annotation and pass `keyBytes(publicKey).buffer as ArrayBuffer`.)

- [ ] **Step 5: Write the failing page tests**

Create `web/src/pages/NotificationsPage.test.tsx`:

```tsx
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
  savedDeviceId: vi.fn(),
  saveDeviceId: vi.fn(),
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

function renderWith(status: NotificationsStatus) {
  vi.spyOn(apiModule.api, "notifications").mockResolvedValue(status);
  vi.spyOn(apiModule.api, "notifySettings").mockResolvedValue(SETTINGS);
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
  vi.mocked(push.savedDeviceId).mockReturnValue(null);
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

  it("enables this device and saves the browser's time zone the first time", async () => {
    vi.mocked(push.subscribeThisDevice).mockResolvedValue(
      { endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "p", auth: "a" } });
    const add = vi.spyOn(apiModule.api, "addPushDevice").mockResolvedValue({ id: 7 });
    const save = vi.spyOn(apiModule.api, "saveNotifySettings").mockResolvedValue(SETTINGS);
    renderWith(ON);
    await userEvent.click(await screen.findByRole("button", { name: "Enable on this device" }));
    await waitFor(() => expect(push.saveDeviceId).toHaveBeenCalledWith(7));
    expect(push.subscribeThisDevice).toHaveBeenCalledWith("BPUB");
    expect(add).toHaveBeenCalledWith(
      { endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "p", auth: "a" } });
    expect(save).toHaveBeenCalledWith(expect.objectContaining(
      { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }));
  });

  it("shows this device's types and sends a test", async () => {
    vi.mocked(push.savedDeviceId).mockReturnValue(7);
    const test = vi.spyOn(apiModule.api, "testPushDevice").mockResolvedValue({ queued: true });
    renderWith({ ...ON, devices: [{ id: 7, name: "iPhone · Safari", types: ["alerts"],
      created_at: DAY, last_success_at: null, failures: 0, disabled_reason: null }] });
    await userEvent.click(await screen.findByRole("button", { name: "Send a test" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith(7));
    expect(screen.getByRole("switch", { name: "This device: Unusual charges" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "This device: Upcoming bills" })).not.toBeChecked();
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
```

Run: `cd web && npx vitest run src/pages/NotificationsPage.test.tsx`
Expected: FAIL (page missing).

- [ ] **Step 6: The page**

Create `web/src/pages/NotificationsPage.tsx`:

```tsx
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
    mutationFn: api.saveNotifySettings,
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
    mutationFn: api.saveNotifySettings,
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
```

(Check `text-seal` exists in `globals.css`, as `LoginPage` uses it; check `Input` forwards
`type`, `step`, `min`, `max` and `inputMode`, which a shadcn `Input` does.)

- [ ] **Step 7: Route and sidebar link**

`web/src/App.tsx`: add
`const NotificationsPage = lazy(() => import("@/pages/NotificationsPage").then((m) => ({ default: m.NotificationsPage })));`
and `<Route path="notifications" element={<NotificationsPage />} />` after the `email` route
inside `settings`.

`web/src/components/Layout.tsx`: add `Bell` to the lucide import and insert
`{ to: "/settings/notifications", label: "Notifications", icon: Bell },` after the Email entry
in `SETTINGS_LINKS`.

`web/src/components/Layout.test.tsx`: in `SETTINGS`, insert
`["Notifications", "/settings/notifications"],` after the Email pair.

- [ ] **Step 8: Run the web checks and build**

Run: `cd web && npx vitest run && npx tsc -b --noEmit && npm run build`
Expected: all tests pass, types check, and the bundle check still reports OK (the page is its
own lazy chunk).

- [ ] **Step 9: Commit**

```bash
git add src/mintage/admin/notifications_api.py tests/test_notifications_api.py web/src
git commit -m "feat(web): Settings → Notifications with devices, timing, thresholds and mutes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Docs, spec notes and final verification

**Files:**
- Modify: `README.md`, `.env.example`, `docs/superpowers/specs/2026-12-06-pwa-notifications-design.md`

- [ ] **Step 1: `.env.example`**

Append:

```
# Optional: push notifications to your phone. All three or none. See README → Phone app and
# notifications. Generate the pair with: docker compose run --rm mintage mintage-vapid-keys
# VAPID_SUBJECT is a mailto: address or your BASE_URL.
# VAPID_PUBLIC_KEY=
# VAPID_PRIVATE_KEY=
# VAPID_SUBJECT=
```

- [ ] **Step 2: README**

1. **What you get → admin web app** list: add, after the Email bullet,
   "- **Notifications** (Settings): install the app on your phone, get alerts for unusual
   charges, connection problems, upcoming bills and a weekly digest, and set what counts as
   unusual (shared with Worth a look and Claude)."
2. **Safety model**:
   - **What leaves the server**: after the Google clause add "the push service of each phone or
     browser you enable notifications on (Apple, Google, Mozilla or Microsoft; only when push is
     enabled; messages are end-to-end encrypted to the device)".
   - **What is stored where**: add "For notifications: each device's push subscription (its
     keys encrypted with `TOKEN_ENCRYPTION_KEY`) and the keys of notifications already sent, never
     their text."
   - New bullet **Nothing financial on the phone.** "The installed app caches only Mintage's own
     code (scripts, styles, fonts, the page shell). API responses, sign-in pages and MCP traffic
     always go to the server, so no balances or transactions are stored on the device."
3. New section **## Phone app and notifications** after "## Gmail (optional)":

```markdown
## Phone app and notifications

**Install the app.** On iPhone, open `BASE_URL/admin` in Safari, tap Share → **Add to Home
Screen**, and open Mintage from the new icon. On Android, open it in Chrome and choose
**Install app** (or Add to Home screen). When you sign in from the installed app, **Remember
this device** keeps you signed in for 30 days after you last use it (you sign in with GitHub
again at least every 90 days). Browser tabs keep the usual 30-minute idle / 8-hour limit.
Settings → Notifications lists remembered devices and signs any of them out. Notifications
belong to the sign-in that turned them on: signing out (or the sign-in expiring) stops them, so
enable them from the installed app with Remember this device ticked.

**Turn on notifications** (optional; off unless all three keys are set):

1. Generate a key pair: `docker compose run --rm mintage mintage-vapid-keys`.
2. Put the two printed lines in `.env`, plus `VAPID_SUBJECT=` a `mailto:` address or your
   `BASE_URL`. Keep the private key out of the repo, like your other secrets. Restart.
3. In the installed app, open **Settings → Notifications → Enable on this device** and allow
   notifications. On iPhone this works only in the installed app, not in a Safari tab.
4. **Send a test** to check it arrives.

**What you get:**

| Type | Example | When |
| --- | --- | --- |
| Unusual charge | "Unusual charge: Best Buy" · "$842.10 on Amex ••1004 · 5.0× your usual there" | As soon as a sync finds it (charges from the last 3 days) |
| Charge over a limit | "Charge over $500: Delta" · "$612.40 on Visa ••2211" (opens that transaction) | Same; off unless you set a limit |
| Connection problem | "Chase needs you to log in again" · "Transactions stopped updating Dec 4" | When a bank or Gmail account needs you; once per problem |
| Upcoming bill | "Netflix tomorrow" · "Usually $22.99 on Visa ••2211" | At 08:00, same day, 1 or 3 days before (default 1) |
| Weekly digest | "Your week: $1,240 spent" · "18% under usual · top: Groceries $410 · 2 to review" | Sunday 18:00 |

Alerts and connection problems arriving during quiet hours (default 22:00-07:00) wait until
they end (problems fixed meanwhile are dropped); more than three at once arrive as one summary. Times follow the time zone saved when
you first enable notifications (changeable in Settings). Each type can be turned off, each
device can choose its types, and accounts or merchants can be muted (notifications only: they
still show everywhere in the app). The "what counts as unusual" thresholds are shared with
Worth a look and Claude's `unusual_activity` tool.

**Privacy.** Notifications go from your server straight to your phone's push service (Apple's
for iPhone, Google's for Android Chrome), end-to-end encrypted, so the push service can't read
them. They show full detail (merchant, amount, account) on your lock screen; turn off lock-screen
previews for Mintage in your phone's settings if you don't want that. No third-party
notification service is involved.
```

4. **Operations → Logs**: change "HTTP client libraries are held at `WARNING`…" to also name
   the push libraries, and add "Push logs carry the device id, notification type and the push
   service's answer code only: never the text or the push address."

- [ ] **Step 3: Spec notes**

Append to `docs/superpowers/specs/2026-12-06-pwa-notifications-design.md`:

```markdown
## Implementation notes (from the plan)

- The Overview's two chart panels load lazily, like the routes, so recharts stays out of the
  Overview's initial code.
- Bills and the digest are checked once a day, on the first tick at or after their time, and
  ignore quiet hours; the queue of held alerts is flushed whenever it is not quiet.
- One connection notification per bank at a time, most specific first (login required,
  expiring, failing syncs, no success for 48 h).
- In one evaluation, more than 3 alerts → "N unusual charges" and more than 3 connection
  problems → "N connection problems". A quiet-hours flush of more than 3 messages of any types →
  one "N notifications while you were away" opening `/admin/dashboard`; held connection problems
  that resolved before the flush are dropped.
- A push device lives only as long as the session that subscribed it: logout, Devices → Sign
  out, session expiry and an hourly sweep of expired sessions all delete it. A remembered phone
  keeps notifications for up to 30 days idle / 90 days; a browser-tab subscription ends with
  that sign-in, and the Notifications page says so.
- The over-limit notification opens `/admin/transactions?account=<id>&txn=<transaction id>`;
  the transactions API and page gained a `txn` filter for it.
- The digest compares the 7 days ending on the digest day with the average of the 12 weeks
  before.
- Per-device types are changed with `POST /admin/api/notifications/devices/{id}`.
- The bundle-size check runs after `vite build` (npm and Docker builds).
```

- [ ] **Step 4: Full verification**

Run, from the repo root:
`.venv/bin/pytest -q && .venv/bin/ruff check src tests && (cd web && npx vitest run && npx tsc -b --noEmit && npm run build) && docker build -q -t mintage:dev .`
Expected: everything passes; the build prints "Bundle size OK"; the image builds (proves
`pywebpush`, `tzdata` and the worker ship). Then:
`docker run --rm --entrypoint mintage-vapid-keys mintage:dev`
Expected: two `VAPID_*` lines. And
`docker run --rm --entrypoint python mintage:dev -c "import zoneinfo; print(zoneinfo.ZoneInfo('America/New_York'))"`
Expected: `America/New_York`.

Check the public-repo rule: `git diff main~11 --stat` and
`git grep -nE "[a-z0-9-]+\.(ts\.net|duckdns|local)|@gmail|[0-9]{1,3}(\.[0-9]{1,3}){3}" -- README.md .env.example docs src web/src tests`
shows no owner-specific hostname, address or id (example values like `mintage.example.com` and
`owner@example.com` are fine).

- [ ] **Step 5: Commit and push**

```bash
git add README.md .env.example docs/superpowers/specs/2026-12-06-pwa-notifications-design.md
git commit -m "docs: phone app, notifications, VAPID setup and what leaves the server" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 12: Deploy and try it on the phone (needs the owner)

- [ ] **Step 1:** Generate keys on the server with `docker compose run --rm mintage mintage-vapid-keys`
  and add `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` (`BASE_URL`) to the
  deployment's `.env` (keep it `chmod 600`).
- [ ] **Step 2:** Wait for CI to publish the image, then pull and restart the container (commands
  are in the gitignored `deploy/*.local.md`).
- [ ] **Step 3:** Verify: container healthy; the image revision label matches the pushed commit;
  `/healthz` returns 200; `/admin/manifest.webmanifest` and `/admin/sw.js` return 200 with
  `cache-control: no-cache`.
- [ ] **Step 4:** On the owner's iPhone: Add to Home Screen, open it, sign in with **Remember this
  device** ticked, then confirm the session survives closing and reopening the app (this also
  confirms the GitHub sign-in round trip lands its cookie in the installed app). Settings →
  Notifications → **Enable on this device**, allow, **Send a test**, and tap the notification:
  it must open Mintage on the Notifications page.

---

## Self-review

**Spec coverage.**

| Spec item | Task |
| --- | --- |
| Manifest (name, standalone, start_url, scope, colours, 192/512/maskable icons) | 3 |
| `index.html` manifest link, apple-touch-icon 180, theme-color, apple-mobile-web-app-capable | 3 |
| `/admin/sw.js` and manifest with `no-cache`, before the SPA catch-all, outside `/admin/assets/` | 3 |
| Worker `push`, `notificationclick` (same-origin `/admin/` only), `fetch` for app code | 3 |
| `vite-plugin-pwa` injectManifest; hashed assets cache-first; shell from cache then refreshed; old caches deleted | 3 |
| Never cached: `/admin/api/*`, login, callback, google, `/mcp`, `/auth/*`, manifest, worker | 3 (matcher + tests) |
| `React.lazy` routes, charts chunk, sign-in page without chart code, ≤ 50% build-size test | 4 |
| CSP unchanged; icons generated once from an SVG | 3 (`ADMIN_CSP` asserted on both routes) |
| Remember this device: standalone-only checkbox, through the login cookie, 30 d / 90 d, cookie 90 d | 2 |
| `admin_sessions.remembered`, `device_name` (from UA), `id` | 2 |
| Devices list, current marked, Sign out deletes session and push subscription | 2 (API), 10 (UI) |
| Push device lives with its session: logout, sign-out, expiry, hourly sweep (owner decision) | 2 (store + tests), 7 (session id required), 9 (sweep), 10 (page note) |
| Session ids monotonic, never reused | 2 |
| `VAPID_*` all-or-none, `mintage-vapid-keys`, `GET /admin/api/notifications` `{"enabled": false}` | 1, 7 |
| Enable button, iOS "Add to Home Screen first", subscribe with `userVisibleOnly`, CSRF POST | 10, 7 |
| Endpoint allowlist, key validation, re-subscribe updates the row | 6, 7 |
| `push_devices`, `notifications_sent`, `notification_queue`; `notifications` and `alert_thresholds` settings | 1, 5, 8 |
| pywebpush only in `notify/push.py`, allowlist re-checked, TTL 24 h, urgency, 10 s, no redirects | 6 |
| Payload `{title, body, url, tag}`; 201/202, 404/410, failures → disabled at 5 | 6 |
| Dedicated single sender thread | 6 (executor), 7 (test send), 8-9 (all notify work) |
| Logs: event, `push_device_id`, type, outcome only; `push_device_id` in `SAFE_EXTRAS` | 6 |
| Baseline on first enable (off the event loop); summary over 3 in an evaluation; one mixed summary for a flush of more than 3, resolved problems dropped | 8, 9 |
| Over-limit tap opens that transaction (`txn` filter) | 8 |
| Triggers after every sync, webhook status change, Gmail `needs_reconnect` | 8 |
| Unusual charges (last 3 days, not dismissed, not muted), any-charge-over (`alert:over:<id>`) | 8 |
| Connection problems (login_required, pending_expiration, 2 failed syncs, 48 h, Gmail), cleared on recovery | 8 |
| Upcoming bills (lead same day/1/3, bill hour, mutes) | 9 |
| Weekly digest (spending vs usual with spending rules, top category, open Worth a look count) | 9 |
| Clock loop every 60 s in the lifespan, zoneinfo/DST, keyed so restarts never repeat, same-day catch-up | 9 |
| Quiet hours queue and flush; bills/digest inside quiet hours sent anyway | 9 |
| Content table (titles, bodies, tap targets); merchant names trimmed to 60, never in URLs | 8, 9 |
| Settings page: this device, types and timing, thresholds, mutes, devices | 10 |
| Shared thresholds (Worth a look, `unusual_activity`, notifications), ranges, constants as defaults | 5 |
| Admin API list (settings, thresholds, devices, test, devices list, sign-out), input validation | 2, 5, 7, 10 |
| Web tests: push off, Safari guidance, enable flow, settings save, devices and sign out, standalone checkbox | 2, 10 |
| README section, "What leaves the server", `.env.example` | 11 |
| Manual iPhone check | 12 |

No gaps found.

**Review fixes applied:** a separate `react` chunk (Task 4) and corrected failure hint;
`vite/client` types (Task 3); monotonic session ids (Task 2); `TimingForm` remounts on new
settings (Task 10); push devices tied to their session (Tasks 2, 7, 9, 10); `safeTarget` rejects
never-cached paths and `notificationclick` falls back to `openWindow` (Task 3); hostname
character check and catch-all in `WebPushSender.send` (Task 6); baseline off the event loop and
accurate atomicity wording (Decisions 4 and 7, Task 8); whole-flush summary and dropping resolved
problems (Task 9); over-limit opens the transaction (Task 8).

**Placeholder scan.** No "TBD"/"TODO"/"similar to Task N". Three steps tell the engineer to
check something in the installed environment and adapt (the `pywebpush.webpush` parameter
names, the `Uint8Array<ArrayBuffer>` annotation, `getBy` → `findBy` for lazily rendered
content); each names the exact fallback.

**Type and name consistency** (checked across tasks):
- `SessionStore.create(*, remember, device)`, `AdminSession.id/.remembered`, `destroy_by_id`,
  `destroy`, `sweep_expired()`, `remembered_sessions()` keys `id/name/created_at/last_used_at`:
  Tasks 2, 7, 9.
- `notify_repo` signatures (`upsert_device(..., session_id, now, types)`, `record_sent(..., type_, now, delivered)`,
  `record_failure(..., reason, limit)`, `enqueue(..., type_, payload, due_at)`): Tasks 6, 7, 8, 9.
- `Message(type, title, body, url, tag)` and `Candidate(key, message, muted)`: Tasks 6, 8, 9.
- `rows.alert_list(conn, today, include_dismissed, thresholds)`: Tasks 5, 8, 9.
- `PushService(engine, cipher, sender, clock, executor)` with `.submit`, `.deliver(msg, *, types=None)`,
  `.deliver_to`, `.encrypt_keys`, `.close`: Tasks 6-9.
- `Notifier(engine, push, clock, sessions=None)` with `request_evaluation/evaluate/baseline/tick/submit_tick`,
  `notify_loop`: Tasks 8, 9 (Task 9 adds the `sessions` keyword; the app passes the one `SessionStore`).
- `GET /admin/api/notifications` gains `this_session_remembered` (Task 7), used by the web type and
  page (Task 10).
- `TxnFilter.transaction_id` (Python) and `txn` (query param and web `TxnFilter`): Task 8;
  `content.over_limit` builds `?account=…&txn=…` in the same task.
- `NotifySettings` fields and `to_dict` JSON (`quiet_hours: {enabled, start, end}`, lists for
  types and mutes) match the web `NotifySettings` type: Tasks 8, 10.
- `AdminDeps` field order: `..., google, push, notifier`: Tasks 7, 8.

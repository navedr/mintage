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


def is_zone(name: object) -> bool:
    """An IANA time zone name Mintage knows, such as America/New_York."""
    return isinstance(name, str) and name in _zones()


ZONE_ERROR = "Choose a time zone such as America/New_York."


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
            "Notification types must be some of: alerts, connection, bills, digest, refunds.")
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
    if tz is not None and not is_zone(tz):
        raise NotifySettingsError(ZONE_ERROR)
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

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

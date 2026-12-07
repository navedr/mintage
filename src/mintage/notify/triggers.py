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

"""What qualifies for a notification right now. Each candidate carries its once-only key;
the engine decides whether it is new, muted, quiet or part of a summary."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Connection

from mintage.clock import parse_iso
from mintage.insights import rows
from mintage.insights import spending as insight_spending
from mintage.insights.alerts import AlertThresholds
from mintage.insights.recurring import counts_by_rules
from mintage.notify import content, schedule
from mintage.notify.push import Message
from mintage.notify.settings import NotifySettings
from mintage.store import email_repo, queries, repo
from mintage.store import settings as store_settings
from mintage.store.queries import SummaryFilter

RECENT_DAYS = 3  # charges dated today or the 2 days before
STALE_AFTER = timedelta(hours=48)
FAILING_RUNS = 2
PROBLEM_ORDER = ("login_required", "pending_expiration", "failing", "stale")


@dataclass(frozen=True)
class Candidate:
    key: str
    message: Message
    muted: bool = False
    account_id: str | None = None  # what a mute is checked against, kept for the quiet queue
    merchant: str | None = None


def alert_candidates(conn: Connection, today: date, s: NotifySettings,
                     thresholds: AlertThresholds) -> list[Candidate]:
    """Not-dismissed Worth a look items dated in the last 3 days, plus (when set) any outflow
    over the any-charge-over limit that isn't already one of them."""
    since = today - timedelta(days=RECENT_DAYS - 1)
    items = [it for it in rows.alert_list(conn, today, False, thresholds)["items"]
             if since <= date.fromisoformat(it["date"]) <= today]
    out = [Candidate(f"alert:{it['key']}", content.unusual_charge(it),
                     s.is_muted(it["account_id"], it["merchant"]),
                     it["account_id"], it["merchant"]) for it in items]
    if s.over_limit_cents is not None:
        flagged = {it["key"].split(":", 1)[1] for it in items}
        for t in rows.txn_rows(conn, since):  # posted, visible accounts; positive = money out
            if t["date"] <= today and t["amount_cents"] > s.over_limit_cents \
                    and t["id"] not in flagged:
                out.append(Candidate(f"alert:over:{t['id']}",
                                     content.over_limit(t, s.over_limit_cents),
                                     s.is_muted(t["account_id"], t["merchant"]),
                                     t["account_id"], t["merchant"]))
    return out


def refund_candidates(conn: Connection, today: date, s: NotifySettings) -> list[Candidate]:
    """Posted money in from the last 3 days that counts as spending under the owner's rules
    (categories and description phrases), so paychecks and transfers are out. Loan payments
    are out too: a mortgage or card account receiving a payment is not a refund."""
    since = today - timedelta(days=RECENT_DAYS - 1)
    rules = store_settings.load_rules(conn)
    return [Candidate(f"refund:{t['id']}", content.refund(t),
                      s.is_muted(t["account_id"], t["merchant"]), t["account_id"], t["merchant"])
            for t in rows.txn_rows(conn, since)  # posted, visible accounts; negative = money in
            if t["date"] <= today and t["amount_cents"] < 0
            and t["category_primary"] != "LOAN_PAYMENTS" and counts_by_rules(rules, t, "out")]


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

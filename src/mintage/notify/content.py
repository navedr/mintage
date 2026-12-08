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
TRANSACTIONS_URL = "/admin/transactions"
SUMMARY_TYPES = ("alerts", "connection", "refunds")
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
    title = f"Charge over {whole_money(limit_cents)}: {trim(txn['merchant']) or 'a merchant'}"
    body = (f"{money(txn['amount_cents'], txn['currency'])} on "
            f"{account_label(txn['account_name'], txn['account_mask'])}")
    return Message("alerts", title, body, txn_url(txn), f"alert:over:{txn['id']}")


def txn_url(txn: dict) -> str:
    """Opens that one transaction (the default 3-month period always covers the last 3 days)."""
    return "/admin/transactions?" + urlencode({"account": txn["account_id"], "txn": txn["id"]})


def refund(txn: dict) -> Message:
    """Money back from a merchant: a posted inflow that counts as spending (rows.txn_rows)."""
    body = (f"{money(-txn['amount_cents'], txn['currency'])} back on "
            f"{account_label(txn['account_name'], txn['account_mask'])}")
    return Message("refunds", f"Refund: {trim(txn['merchant']) or 'a merchant'}", body,
                   txn_url(txn), f"refund:{txn['id']}")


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
    if type_ == "refunds":
        return Message("refunds", f"{count} refunds", "Open Transactions to see them.",
                       TRANSACTIONS_URL, "refunds-summary")
    return Message("connection", f"{count} connection problems",
                   "Open Settings → Banks to fix them.", BANKS_URL, "connection-summary")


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
               "connection": ("connection problem", "connection problems"),
               "refunds": ("refund", "refunds")}


def away_summary(counts: dict[str, int]) -> Message:
    """One message for a quiet-hours flush of more than 3, whatever their types."""
    total = sum(counts.values())
    parts = [f"{n} {AWAY_LABELS[t][0] if n == 1 else AWAY_LABELS[t][1]}"
             for t, n in counts.items() if n and t in AWAY_LABELS]
    # Delivered to devices that take any of the types, so this only labels the message.
    type_ = next((t for t in AWAY_LABELS if counts.get(t)), "alerts")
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

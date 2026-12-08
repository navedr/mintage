from datetime import UTC, date, datetime, timedelta

import pytest

from mintage.notify.engine import Notifier
from mintage.notify.push import PushService
from mintage.spending import SpendingRules
from mintage.store import email_repo, notify_repo, repo
from mintage.store import settings as store_settings
from tests.factories import plaid_txn, seed_item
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


def test_baseline_drops_messages_held_for_earlier_devices(engine, cipher, item, notify):
    notifier, sender = notify
    with engine.begin() as c:  # held overnight for a device that has since been removed
        notify_repo.enqueue(c, key="alert:new_merchant:old", type_="alerts",
                            due_at="2026-11-29T07:00:00+00:00",
                            payload={"message": {"type": "alerts", "title": "Old", "body": "b",
                                                 "url": "/admin/", "tag": "t"},
                                     "account_id": None, "merchant": None})
        notifier.baseline(c)
    add_device(engine, cipher)
    with engine.connect() as c:
        assert notify_repo.queued(c) == []
    notifier.tick()  # outside quiet hours: a flush would send what was held
    assert sender.sent == []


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


def test_login_repaired_does_not_alert_on_stale_failures_before_the_repair_sync(
        engine, cipher, item, notify):
    from mintage.webhook import handle_event
    from tests.fakes import InlineExecutor, RecordingSync

    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item)
    with engine.begin() as c:
        for _ in range(2):
            repo.record_sync_run(c, item_id=item, trigger="schedule", started_at=SYNCED,
                                 finished_at=SYNCED, error_code="ITEM_LOGIN_REQUIRED")
    set_status(engine, item, "login_required")
    notifier.evaluate()
    assert sender.titles == ["Test Bank needs you to log in again"]
    calls = []
    handle_event({"webhook_type": "ITEM", "webhook_code": "LOGIN_REPAIRED", "item_id": "item-1"},
                 engine=engine, sync=RecordingSync(), executor=InlineExecutor(),
                 on_status=lambda: calls.append(1))
    assert calls == []  # no check before the repair sync has run
    assert len(sender.sent) == 1
    with engine.begin() as c:  # the repair sync succeeds
        repo.record_sync_run(c, item_id=item, trigger="webhook", started_at=SYNCED,
                             finished_at=SYNCED)
    notifier.evaluate()
    assert len(sender.sent) == 1 and sent(engine) == {}


def credit(tid, merchant, amount, primary, detailed, name=None, day=date(2026, 11, 28)):
    return plaid_txn(transaction_id=tid, merchant_name=merchant, amount=-amount, date=day,
                     name=name or merchant.upper(),
                     personal_finance_category={"primary": primary, "detailed": detailed})


def test_refunds_notify_once_and_skip_income_transfers_and_never_count(engine, cipher, item,
                                                                       notify):
    notifier, sender = notify
    add_device(engine, cipher)
    with engine.begin() as conn:
        store_settings.save_rules(conn, SpendingRules(never_count=("CASHBACK",)), NOW.isoformat())
    add_txns(engine, item,
             credit("ret", "Amazon", 23.45, "GENERAL_MERCHANDISE",
                    "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES"),
             credit("pay", "Acme Corp", 2500.0, "INCOME", "INCOME_WAGES"),
             credit("xfer", "Savings", 300.0, "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER"),
             credit("mort", "Payment", 2689.31, "LOAN_PAYMENTS", "LOAN_PAYMENTS_MORTGAGE_PAYMENT"),
             credit("cb", "Card Rewards", 5.0, "GENERAL_SERVICES", "GENERAL_SERVICES_OTHER",
                    name="CASHBACK REWARD"),
             credit("old", "Target", 10.0, "GENERAL_MERCHANDISE",
                    "GENERAL_MERCHANDISE_SUPERSTORES", day=date(2026, 11, 20)))
    notifier.evaluate()
    notifier.evaluate()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "Refund: Amazon", "body": "$23.45 back on Checking ••0001",
        "url": "/admin/transactions?account=acc-1&txn=ret", "tag": "refund:ret"}]
    assert sent(engine) == {"refund:ret": True}


def test_refunds_follow_types_mutes_and_quiet_hours(engine, cipher, item, notify, clock):
    notifier, sender = notify
    add_device(engine, cipher, types=["alerts"])
    add_txns(engine, item, credit("r1", "Amazon", 5.0, "GENERAL_MERCHANDISE", None))
    notifier.evaluate()
    assert sender.sent == []  # this device doesn't take refunds
    save_prefs(engine, muted_merchants=frozenset({"Amazon"}))
    add_device(engine, cipher, endpoint=FCM + "b")
    add_txns(engine, item, credit("r2", "Amazon", 6.0, "GENERAL_MERCHANDISE", None))
    notifier.evaluate()
    assert sender.sent == [] and sent(engine)["refund:r2"] is False
    save_prefs(engine)
    clock.now = datetime(2026, 11, 29, 23, 0, tzinfo=UTC)  # quiet hours
    add_txns(engine, item, credit("r3", "Target", 7.0, "GENERAL_MERCHANDISE", None,
                                  day=date(2026, 11, 29)))
    notifier.evaluate()
    assert sender.sent == []
    clock.now = datetime(2026, 11, 30, 7, 1, tzinfo=UTC)
    notifier.tick()
    assert [s["payload"]["title"] for s in sender.sent] == ["Refund: Target"]


def test_more_than_three_refunds_become_one_summary(engine, cipher, item, notify, clock):
    notifier, sender = notify
    add_device(engine, cipher)
    add_txns(engine, item, *[credit(f"r{i}", f"Shop {i}", 10.0, "GENERAL_MERCHANDISE", None)
                             for i in range(4)])
    notifier.evaluate()
    assert [s["payload"] for s in sender.sent] == [{
        "title": "4 refunds", "body": "Open Transactions to see them.",
        "url": "/admin/transactions", "tag": "refunds-summary"}]


def test_refunds_held_overnight_join_the_away_summary(engine, cipher, item, notify, clock):
    notifier, sender = notify
    add_device(engine, cipher, types=["refunds"])
    clock.now = datetime(2026, 11, 29, 23, 0, tzinfo=UTC)
    add_txns(engine, item, *[credit(f"r{i}", f"Shop {i}", 10.0, "GENERAL_MERCHANDISE", None)
                             for i in range(2)], charge("tv", "TV Store", 900.0),
             charge("cam", "Camera Shop", 800.0))
    notifier.evaluate()
    clock.now = datetime(2026, 11, 30, 7, 1, tzinfo=UTC)
    notifier.tick()
    assert [(s["payload"]["title"], s["payload"]["body"]) for s in sender.sent] == [
        ("4 notifications while you were away", "2 unusual charges · 2 refunds")]

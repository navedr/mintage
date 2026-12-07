import asyncio
import contextlib
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from mintage.notify import schedule
from mintage.notify.engine import notify_loop
from mintage.notify.settings import NotifySettings
from mintage.notify.triggers import recurring_key
from mintage.store import email_repo, notify_repo, repo
from mintage.store.schema import accounts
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
    assert schedule.due(at(2026, 11, 29, 8), "08:00")
    assert not schedule.due(at(2026, 11, 29, 7, 59), "08:00")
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


# ---- fix round 1 -----------------------------------------------------------------

def test_a_failed_bills_run_is_retried_on_the_next_tick(engine, cipher, item, monkeypatch):
    from mintage.notify import triggers
    notifier, sender = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 9)))
    add_device(engine, cipher)
    monthly_bill(engine, item, date(2026, 11, 30))
    real, calls = triggers.bill_candidates, []

    def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(*args)

    monkeypatch.setattr(triggers, "bill_candidates", flaky)
    notifier._tick_safely()
    assert sender.sent == []
    notifier._tick_safely()
    assert sender.titles == ["Netflix tomorrow"]


def test_a_failed_digest_run_is_retried_on_the_next_tick(engine, cipher, item, monkeypatch):
    from mintage.notify import triggers
    notifier, sender = make_notifier(engine, cipher, Clock(at(2026, 11, 29, 18, 5)))
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"digest"}))
    real, calls = triggers.digest_candidate, []

    def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(*args)

    monkeypatch.setattr(triggers, "digest_candidate", flaky)
    notifier._tick_safely()
    assert sender.sent == []
    notifier._tick_safely()
    assert len(sender.sent) == 1


@pytest.mark.parametrize("change", ["mute_merchant", "mute_account", "alerts_off"])
def test_a_flush_honours_settings_changed_while_queued(engine, cipher, item, change):
    clock = Clock(at(2026, 11, 29, 23))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    save_prefs(engine, types=frozenset({"alerts"}))
    add_txns(engine, item, charge("tv", "TV Store", 900.0))
    notifier.evaluate()
    with engine.connect() as c:
        assert len(notify_repo.queued(c)) == 1
        account_id = c.execute(select(accounts.c.plaid_account_id)).scalar_one()
    changed = {"mute_merchant": dict(types=frozenset({"alerts"}),
                                     muted_merchants=frozenset({"TV Store"})),
               "mute_account": dict(types=frozenset({"alerts"}),
                                    muted_accounts=frozenset({account_id})),
               "alerts_off": dict(types=frozenset({"bills"}))}[change]
    save_prefs(engine, **changed)
    clock.now = at(2026, 11, 30, 7)
    notifier.tick()
    assert sender.sent == []
    with engine.connect() as c:
        assert notify_repo.queued(c) == []
    assert len(sent(engine)) == 1  # still recorded, so it is never pushed later


def test_a_flush_skips_an_unreadable_queued_payload(engine, cipher, item):
    clock = Clock(at(2026, 11, 30, 7))
    notifier, sender = make_notifier(engine, cipher, clock)
    add_device(engine, cipher)
    with engine.begin() as c:
        notify_repo.enqueue(c, key="alert:x", type_="alerts", payload={"bad": 1},
                            due_at="2026-11-30T07:00:00+00:00")
    notifier.tick()
    assert sender.sent == []
    with engine.connect() as c:
        assert notify_repo.queued(c) == []

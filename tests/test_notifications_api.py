from datetime import UTC, date, datetime

import pytest
from fastmcp import FastMCP
from sqlalchemy import select
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.notifications_api import register_notifications_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.config import load_settings
from mintage.notify.engine import Notifier
from mintage.notify.push import PushService
from mintage.store import notify_repo, repo
from mintage.store.schema import push_devices
from tests.factories import plaid_account, plaid_txn, seed_item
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
    notifier = Notifier(engine, push, clock) if push is not None else None
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=clock, push=push,
                     notifier=notifier)
    mcp = FastMCP("t")
    register_notifications_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, session = deps.sessions.create(device="iPhone · Safari")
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
    body = client.get("/admin/api/notifications", headers={"x-push-endpoint": FCM}).json()
    assert body["enabled"] is True and "this_session_remembered" not in body
    assert body["public_key"] == deps.settings.vapid_public_key
    assert body["devices"] == [{
        "id": device_id, "name": "iPhone · Safari",
        "types": ["alerts", "connection", "bills", "digest", "refunds"],
        "created_at": "2026-11-29T12:00:00+00:00", "last_success_at": None, "failures": 0,
        "disabled_reason": None, "current": True}]
    assert FCM not in client.get("/admin/api/notifications").text


def test_current_is_the_device_whose_endpoint_the_browser_sends(ctx):
    """Matched by push endpoint, so the phone is still "this device" after it signs in again."""
    client, deps, session_a, _ = ctx
    a = client.post("/admin/api/notifications/devices", json=subscription(),
                    headers=h(session_a)).json()["id"]
    other = "https://fcm.googleapis.com/fcm/send/device-2"
    b = client.post("/admin/api/notifications/devices", json=subscription(other),
                    headers=h(session_a)).json()["id"]

    def current(endpoint=None) -> dict:
        headers = {"x-push-endpoint": endpoint} if endpoint is not None else {}
        return {d["id"]: d["current"] for d in
                client.get("/admin/api/notifications", headers=headers).json()["devices"]}

    assert current() == {a: False, b: False}
    assert current("") == {a: False, b: False}
    assert current(other) == {a: False, b: True}
    raw_new, _ = deps.sessions.create(device="iPhone · Safari")  # signed in again later
    client.cookies.set(SESSION_COOKIE, raw_new)
    assert current(FCM) == {a: True, b: False}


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
            id_hash=hash_session_id("old"), csrf_token="tok", role="owner",
            created_at="2026-11-29T12:00:00+00:00",
            last_seen_at="2026-11-29T12:00:00+00:00", expires_at="2026-11-29T20:00:00+00:00"))
    client.cookies.set(SESSION_COOKIE, "old")
    old = AdminSession(hash_session_id("old"), "tok")
    r = client.post("/admin/api/notifications/devices", json=subscription(), headers=h(old))
    assert r.status_code == 400 and "Sign in again" in r.json()["error"]
    assert client.get("/admin/api/notifications").json()["enabled"] is True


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


def test_first_enable_saves_the_zone_before_the_baseline(ctx, engine, cipher):
    """At 12:00 UTC on 29 Nov it is already 30 Nov in Auckland: a charge dated 30 Nov is in
    the local 3-day window but not in the UTC one, so a UTC baseline would miss it."""
    client, deps, session, sender = ctx
    item = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item, accounts=[plaid_account()], modified=[], removed=[],
                        cursor="c", now="2026-11-29T01:00:00+00:00",
                        added=[plaid_txn(transaction_id="tv", merchant_name="TV Store",
                                         amount=900.0, date=date(2026, 11, 30))])
    r = client.post("/admin/api/notifications/devices",
                    json=subscription(timezone="Pacific/Auckland"), headers=h(session))
    assert r.status_code == 201
    assert client.get("/admin/api/notifications/settings").json()["timezone"] == (
        "Pacific/Auckland")
    with engine.connect() as c:
        assert notify_repo.existing_keys(c, ["alert:new_merchant:tv"]) == {
            "alert:new_merchant:tv"}
    deps.notifier.evaluate()
    assert sender.sent == []


def test_subscribe_keeps_a_stored_zone_and_rejects_unknown_ones(ctx):
    client, _, session, _ = ctx
    settings = client.get("/admin/api/notifications/settings").json()
    client.put("/admin/api/notifications/settings",
               json={**settings, "timezone": "America/New_York"}, headers=h(session))
    bad = client.post("/admin/api/notifications/devices",
                      json=subscription(timezone="Nowhere/City"), headers=h(session))
    assert bad.status_code == 400 and "time zone" in bad.json()["error"]
    r = client.post("/admin/api/notifications/devices",
                    json=subscription(timezone="America/Los_Angeles"), headers=h(session))
    assert r.status_code == 201
    assert client.get("/admin/api/notifications/settings").json()["timezone"] == (
        "America/New_York")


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

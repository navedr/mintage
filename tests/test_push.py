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


def test_send_errors_are_logged_by_type_only(monkeypatch, caplog):
    def failing(**kwargs):
        raise requests.ConnectionError(f"Max retries exceeded with url: {FCM} (Best Buy)")

    monkeypatch.setattr(push, "webpush", failing)
    sender = push.WebPushSender("private-key", "mailto:owner@example.com")
    with caplog.at_level(logging.INFO, logger="mintage.push"):
        assert sender.send(push.Subscription(FCM, P256DH, AUTH), b"{}", ttl=1,
                           urgency="high") == 0
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    line = JsonFormatter().format(record)
    assert json.loads(line)["error_code"] == "ConnectionError"
    assert "fcm" not in line and "Best Buy" not in line and "Max retries" not in line


def test_push_sessions_never_follow_redirects(monkeypatch):
    seen = {}

    def fake_request(self, method, url, *args, **kwargs):
        seen.update(kwargs)
        return "response"

    monkeypatch.setattr(requests.Session, "request", fake_request)
    assert push._NoRedirects().post(FCM, data=b"") == "response"
    assert seen["allow_redirects"] is False

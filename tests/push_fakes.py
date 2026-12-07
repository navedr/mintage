"""A fake push service and helpers for notification tests. Nothing here touches the network."""

import json
from datetime import date

from sqlalchemy import select

from mintage.notify.engine import Notifier
from mintage.notify.push import PushService, Subscription
from mintage.notify.settings import NotifySettings, save_notify_settings
from mintage.notify.vapid import b64url, generate_keys
from mintage.store import notify_repo, repo
from mintage.store.schema import notifications_sent
from tests.factories import plaid_account, plaid_txn
from tests.fakes import InlineExecutor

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

"""The only code that talks to push services (Web Push with VAPID, via pywebpush).

Every send re-checks the endpoint against the allowlist. Sends run on one dedicated thread
(`PushService.executor`), never on a request handler or the sync executor. Logs carry
push_device_id, the notification type (`reason`) and the HTTP outcome (`status`) only: never
the title, body, endpoint or keys.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

import requests
from cryptography.fernet import InvalidToken
from pywebpush import WebPushException, webpush
from sqlalchemy import Engine

from mintage.clock import iso, utcnow
from mintage.crypto import TokenCipher
from mintage.store import notify_repo

log = logging.getLogger("mintage.push")

EXACT_HOSTS = frozenset({"fcm.googleapis.com", "updates.push.services.mozilla.com"})
HOST_SUFFIXES = (".push.apple.com", ".notify.windows.com")
MAX_ENDPOINT = 2048
TTL_SECONDS = 24 * 3600
TIMEOUT_SECONDS = 10
MAX_FAILURES = 5
URGENCY = {"alerts": "high", "connection": "high", "bills": "normal", "digest": "normal",
           "test": "normal"}
OK_STATUSES = frozenset(range(200, 300))  # services answer 201 or 202; any 2xx is a delivery
GONE_STATUSES = frozenset({404, 410})
_B64URL = re.compile(r"^[A-Za-z0-9_-]{1,200}={0,2}$")
_HOSTNAME = re.compile(r"^[a-z0-9.-]+$")


class PushError(ValueError):
    """A subscription the server won't store; the message says why."""


@dataclass(frozen=True)
class Subscription:
    endpoint: str
    p256dh: str
    auth: str


@dataclass(frozen=True)
class Message:
    type: str  # alerts | connection | bills | digest | test
    title: str
    body: str
    url: str
    tag: str


TEST_MESSAGE = Message("test", "Mintage test notification", "Notifications work on this device.",
                       "/admin/settings/notifications", "test")


def endpoint_allowed(endpoint: object) -> bool:
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > MAX_ENDPOINT:
        return False
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    if not _HOSTNAME.fullmatch(host):  # e.g. "x\\.push.apple.com" would pass the suffix test
        return False
    return host in EXACT_HOSTS or any(host.endswith(suffix) for suffix in HOST_SUFFIXES)


def _decoded_length(value: object) -> int:
    if not isinstance(value, str) or not _B64URL.fullmatch(value):
        return -1
    bare = value.rstrip("=")
    try:
        return len(base64.urlsafe_b64decode(bare + "=" * (-len(bare) % 4)))
    except (binascii.Error, ValueError):
        return -1


def parse_subscription(body: object) -> Subscription:
    """Validates what the browser's PushManager returned before anything is stored."""
    if not isinstance(body, dict):
        raise PushError("Send the subscription as a JSON object.")
    endpoint = body.get("endpoint")
    if not endpoint_allowed(endpoint):
        raise PushError("That push service isn't one Mintage sends to.")
    keys = body.get("keys")
    if (not isinstance(keys, dict) or _decoded_length(keys.get("p256dh")) != 65
            or _decoded_length(keys.get("auth")) != 16):
        raise PushError("The subscription's keys aren't valid.")
    return Subscription(endpoint, keys["p256dh"].rstrip("="), keys["auth"].rstrip("="))


def payload(msg: Message) -> bytes:
    return json.dumps({"title": msg.title, "body": msg.body, "url": msg.url, "tag": msg.tag},
                      ensure_ascii=False).encode()


class _NoRedirects(requests.Session):
    """A push service that redirects is answered with its redirect status, not followed."""

    def request(self, method, url, *args, **kwargs):
        kwargs["allow_redirects"] = False
        return super().request(method, url, *args, **kwargs)


class WebPushSender:
    """Encrypts and posts one message. Returns the HTTP status, or 0 when there was none."""

    def __init__(self, private_key: str, subject: str) -> None:
        self._key = private_key
        self._subject = subject
        self._session = _NoRedirects()

    def send(self, sub: Subscription, data: bytes, *, ttl: int, urgency: str) -> int:
        if not endpoint_allowed(sub.endpoint):
            return 0
        try:
            resp = webpush(
                subscription_info={"endpoint": sub.endpoint,
                                   "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=data, vapid_private_key=self._key,
                vapid_claims={"sub": self._subject},  # pywebpush adds aud and exp to this dict
                ttl=ttl, headers={"Urgency": urgency}, timeout=TIMEOUT_SECONDS,
                requests_session=self._session)
        except WebPushException as exc:
            resp = exc.response
        except Exception as exc:  # noqa: BLE001 - py_vapid/http_ece/requests errors: one device, not the batch
            # Only the error's type: its message can carry the push address.
            log.warning("push send error", extra={"event": "push",
                                                  "error_code": type(exc).__name__})
            return 0
        return int(resp.status_code) if resp is not None else 0


def _failure_reason(status: int) -> str:
    answer = "no response" if status == 0 else f"HTTP {status}"
    return (f"Stopped after {MAX_FAILURES} failed sends in a row (last answer: {answer})."
            " Remove this device and enable notifications on it again.")


class PushService:
    def __init__(self, engine: Engine, cipher: TokenCipher, sender,
                 clock: Callable[[], datetime] = utcnow, executor=None) -> None:
        self._engine = engine
        self._cipher = cipher
        self._sender = sender
        self._clock = clock
        # The one thread for all notification work: sends, evaluations and clock ticks.
        self.executor = executor or ThreadPoolExecutor(max_workers=1,
                                                       thread_name_prefix="mintage-push")

    def submit(self, fn, *args):
        return self.executor.submit(fn, *args)

    def close(self) -> None:
        if isinstance(self.executor, ThreadPoolExecutor):
            self.executor.shutdown(wait=False, cancel_futures=True)

    def encrypt_keys(self, sub: Subscription) -> str:
        return self._cipher.encrypt(json.dumps({"p256dh": sub.p256dh, "auth": sub.auth}))

    def deliver(self, msg: Message, *, types: frozenset[str] | None = None) -> int:
        """Sends to every active device that takes this type (or, when `types` is given, any of
        those types: a mixed summary). Returns how many accepted it. One device failing never
        stops the rest."""
        wanted = types or frozenset({msg.type})
        with self._engine.connect() as conn:
            devices = notify_repo.active_devices(conn)
        return sum(1 for row in devices
                   if wanted & set(notify_repo.device_types(row))
                   and self._send_one(row, msg) in OK_STATUSES)

    def deliver_to(self, device_id: int, msg: Message) -> int:
        """One device, whatever its types (the test button). Returns the HTTP status."""
        with self._engine.connect() as conn:
            row = notify_repo.get_device(conn, device_id)
        if row is None or row["disabled_reason"] is not None:
            return 0
        return self._send_one(row, msg)

    def _disable(self, device_id: int, reason: str, code: str) -> None:
        with self._engine.begin() as conn:
            notify_repo.disable(conn, device_id, reason)
        log.warning("push device disabled", extra={"event": "push", "push_device_id": device_id,
                                                   "error_code": code})

    def _send_one(self, row, msg: Message) -> int:
        device_id = row["id"]
        try:
            keys = json.loads(self._cipher.decrypt(row["keys_enc"]))
            sub = Subscription(row["endpoint"], keys["p256dh"], keys["auth"])
        except (InvalidToken, ValueError, KeyError, TypeError):
            self._disable(device_id, "Mintage can't read this device's keys. Remove it and"
                                     " enable notifications on it again.", "keys_unreadable")
            return 0
        if not endpoint_allowed(sub.endpoint):
            self._disable(device_id, "This device's push service isn't allowed. Remove it and"
                                     " enable notifications on it again.", "endpoint_not_allowed")
            return 0
        status = self._sender.send(sub, payload(msg), ttl=TTL_SECONDS,
                                   urgency=URGENCY.get(msg.type, "normal"))
        now = iso(self._clock())
        with self._engine.begin() as conn:
            if status in OK_STATUSES:
                notify_repo.record_success(conn, device_id, now)
                outcome, level = "push sent", logging.INFO
            elif status in GONE_STATUSES:
                notify_repo.delete_device(conn, device_id)
                outcome, level = "push subscription gone", logging.INFO
            else:
                failures = notify_repo.record_failure(conn, device_id,
                                                      reason=_failure_reason(status),
                                                      limit=MAX_FAILURES)
                outcome = "push device disabled" if failures >= MAX_FAILURES else "push failed"
                level = logging.WARNING
        log.log(level, outcome, extra={"event": "push", "push_device_id": device_id,
                                       "reason": msg.type, "status": status})
        return status

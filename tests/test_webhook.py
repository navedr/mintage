import hashlib
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastmcp import FastMCP
from jwt.algorithms import ECAlgorithm
from starlette.testclient import TestClient

from mintage.store import repo
from mintage.webhook import WebhookVerifier, handle_event, register_webhook_route
from tests.factories import seed_item
from tests.fakes import FakeGateway, InlineExecutor, RecordingSync

KID = "kid-1"


@pytest.fixture
def keypair():
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(ECAlgorithm.to_jwk(private.public_key()))
    jwk.update({"kid": KID, "alg": "ES256", "use": "sig", "created_at": 1, "expired_at": None})
    return private, jwk


@pytest.fixture
def gateway(keypair):
    g = FakeGateway()
    g.webhook_keys[KID] = keypair[1]
    return g


def sign(private, body: bytes, *, iat=None, kid=KID, alg="ES256", digest=None):
    claims = {"iat": int(iat if iat is not None else time.time()),
              "request_body_sha256": digest or hashlib.sha256(body).hexdigest()}
    return jwt.encode(claims, private, algorithm=alg, headers={"kid": kid})


BODY = json.dumps({"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE",
                   "item_id": "item-1"}).encode()


def test_valid_signature(gateway, keypair):
    assert WebhookVerifier(gateway).verify(BODY, sign(keypair[0], BODY)) is True


@pytest.mark.parametrize(
    "case", ["missing", "stale", "digest", "other_key", "expired_key", "hs256"]
)
def test_rejects(gateway, keypair, case):
    v = WebhookVerifier(gateway)
    if case == "missing":
        token = None
    elif case == "stale":
        token = sign(keypair[0], BODY, iat=time.time() - 301)
    elif case == "digest":
        token = sign(keypair[0], BODY, digest="0" * 64)
    elif case == "other_key":
        token = sign(ec.generate_private_key(ec.SECP256R1()), BODY)
    elif case == "expired_key":
        gateway.webhook_keys[KID]["expired_at"] = 1700000000
        token = sign(keypair[0], BODY)
    else:
        token = jwt.encode({"iat": int(time.time())}, "secret" * 8, algorithm="HS256",
                           headers={"kid": KID})
    assert v.verify(BODY, token) is False


def test_key_is_cached(gateway, keypair):
    v = WebhookVerifier(gateway)
    v.verify(BODY, sign(keypair[0], BODY))
    del gateway.webhook_keys[KID]
    assert v.verify(BODY, sign(keypair[0], BODY)) is True


@pytest.mark.parametrize(
    ("payload", "action", "status"),
    [
        ({"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE"}, "sync", "ok"),
        ({"webhook_type": "ITEM", "webhook_code": "ERROR",
          "error": {"error_code": "ITEM_LOGIN_REQUIRED"}}, "status", "login_required"),
        ({"webhook_type": "ITEM", "webhook_code": "PENDING_EXPIRATION"}, "status",
         "pending_expiration"),
        ({"webhook_type": "ITEM", "webhook_code": "PENDING_DISCONNECT"}, "status",
         "pending_expiration"),
        ({"webhook_type": "ITEM", "webhook_code": "LOGIN_REPAIRED"}, "status", "ok"),
        ({"webhook_type": "HOLDINGS", "webhook_code": "DEFAULT_UPDATE"}, "sync", "ok"),
        ({"webhook_type": "INVESTMENTS_TRANSACTIONS", "webhook_code": "DEFAULT_UPDATE"}, "sync",
         "ok"),
        ({"webhook_type": "AUTH", "webhook_code": "DEFAULT_UPDATE"}, "ignored", "ok"),
    ],
)
def test_handle_event(engine, cipher, payload, action, status):
    item_id = seed_item(engine, cipher)
    sync, executor = RecordingSync(), InlineExecutor()
    result = handle_event({**payload, "item_id": "item-1"}, engine=engine, sync=sync,
                          executor=executor)
    assert result == action
    with engine.connect() as c:
        assert repo.get_item(c, item_id).status == status
    if action == "sync" or payload["webhook_code"] == "LOGIN_REPAIRED":
        assert sync.calls == [("sync_item", item_id, "webhook")]


def test_pending_expiration_survives_successful_sync_until_repaired(engine, cipher):
    item_id = seed_item(engine, cipher)
    handle_event({"webhook_type": "ITEM", "webhook_code": "PENDING_EXPIRATION",
                  "item_id": "item-1"}, engine=engine, sync=RecordingSync(),
                 executor=InlineExecutor())
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[], added=[], modified=[], removed=[],
                        cursor="c", now="2026-11-29T01:00:00+00:00")
    with engine.connect() as c:
        assert repo.get_item(c, item_id).status == "pending_expiration"
    handle_event({"webhook_type": "ITEM", "webhook_code": "LOGIN_REPAIRED", "item_id": "item-1"},
                 engine=engine, sync=RecordingSync(), executor=InlineExecutor())
    with engine.connect() as c:
        assert repo.get_item(c, item_id).status == "ok"


def test_unknown_item(engine):
    assert handle_event({"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE",
                         "item_id": "nope"}, engine=engine, sync=RecordingSync(),
                        executor=InlineExecutor()) == "unknown_item"


def test_route(engine, cipher, gateway, keypair):
    seed_item(engine, cipher)
    sync = RecordingSync()
    mcp = FastMCP("t")
    register_webhook_route(mcp, verifier=WebhookVerifier(gateway), engine=engine, sync=sync,
                           executor=InlineExecutor())
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    ok = client.post("/plaid/webhook", content=BODY,
                     headers={"Plaid-Verification": sign(keypair[0], BODY),
                              "content-type": "application/json"})
    assert ok.status_code == 200 and sync.calls
    bad = client.post("/plaid/webhook", content=BODY, headers={"Plaid-Verification": "junk"})
    assert bad.status_code == 401


class CountingGateway(FakeGateway):
    def get_webhook_key(self, kid):
        self.calls.append(("get_webhook_key", kid))
        return super().get_webhook_key(kid)


def _fetches(g):
    return [c for c in g.calls if c[0] == "get_webhook_key"]


def test_unknown_kid_is_negative_cached(keypair):
    g = CountingGateway()
    now = [1000.0]
    v = WebhookVerifier(g, clock=lambda: now[0])
    token = sign(keypair[0], BODY, iat=now[0], kid="nope")
    assert v.verify(BODY, token) is False
    assert v.verify(BODY, token) is False
    assert len(_fetches(g)) == 1
    now[0] += 301
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0], kid="nope")) is False
    assert len(_fetches(g)) == 2


def test_cached_key_refetched_after_ttl(keypair):
    g = CountingGateway()
    g.webhook_keys[KID] = dict(keypair[1])
    now = [1000.0]
    v = WebhookVerifier(g, clock=lambda: now[0])
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0])) is True
    now[0] += 3601
    g.webhook_keys[KID]["expired_at"] = 1700000000
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0])) is False
    assert len(_fetches(g)) == 2


def _route_client(engine, cipher, gateway):
    seed_item(engine, cipher)
    verifier = WebhookVerifier(gateway)
    calls = []
    real = verifier.verify
    verifier.verify = lambda *a: calls.append(a) or real(*a)
    mcp = FastMCP("t")
    register_webhook_route(mcp, verifier=verifier, engine=engine, sync=RecordingSync(),
                           executor=InlineExecutor())
    return TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver"), calls


def test_content_length_over_cap_rejected_without_verification(engine, cipher, gateway):
    client, calls = _route_client(engine, cipher, gateway)
    r = client.post("/plaid/webhook", content=b"x" * (64 * 1024 + 1),
                    headers={"Plaid-Verification": "junk"})
    assert r.status_code == 413 and calls == []


def test_streamed_oversize_body_rejected(engine, cipher, gateway):
    client, calls = _route_client(engine, cipher, gateway)

    def gen():
        for _ in range(65):
            yield b"x" * 1024

    r = client.post("/plaid/webhook", content=gen(), headers={"Plaid-Verification": "junk"})
    assert r.status_code == 413 and calls == []


def test_negative_cache_is_bounded(keypair):
    from mintage.webhook import MAX_NEGATIVE_ENTRIES

    v = WebhookVerifier(FakeGateway(), clock=lambda: 1000.0)
    for i in range(MAX_NEGATIVE_ENTRIES + 50):
        assert v.verify(BODY, sign(keypair[0], BODY, iat=1000, kid=f"k{i}")) is False
    assert len(v._failed) <= MAX_NEGATIVE_ENTRIES


def test_concurrent_unknown_kids(keypair):
    import threading
    import uuid

    from mintage import webhook

    old = webhook.MAX_NEGATIVE_ENTRIES
    webhook.MAX_NEGATIVE_ENTRIES = 64
    try:
        v = WebhookVerifier(FakeGateway())
        errors = []

        def work():
            try:
                for _ in range(50):
                    token = sign(keypair[0], BODY, kid=uuid.uuid4().hex)
                    assert v.verify(BODY, token) is False
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        assert len(v._failed) <= 64
    finally:
        webhook.MAX_NEGATIVE_ENTRIES = old


def test_unknown_kid_lookups_share_one_budget(keypair):
    from mintage.webhook import LOOKUP_WINDOW_SECONDS, MAX_LOOKUPS_PER_WINDOW

    g = CountingGateway()
    now = [1000.0]
    v = WebhookVerifier(g, clock=lambda: now[0])
    for i in range(MAX_LOOKUPS_PER_WINDOW * 5):  # every forged kid is a different one
        assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0], kid=f"forged-{i}")) is False
    assert len(_fetches(g)) == MAX_LOOKUPS_PER_WINDOW
    now[0] += LOOKUP_WINDOW_SECONDS
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0], kid="later")) is False
    assert len(_fetches(g)) == MAX_LOOKUPS_PER_WINDOW + 1


def test_known_key_still_works_while_budget_is_exhausted(keypair):
    from mintage.webhook import KEY_TTL_SECONDS, MAX_LOOKUPS_PER_WINDOW

    g = CountingGateway()
    g.webhook_keys[KID] = dict(keypair[1])
    now = [1000.0]
    v = WebhookVerifier(g, clock=lambda: now[0])
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0])) is True
    now[0] += KEY_TTL_SECONDS + 1  # cached key is due for a refresh...
    for i in range(MAX_LOOKUPS_PER_WINDOW):  # ...but forged kids used up the budget
        v.verify(BODY, sign(keypair[0], BODY, iat=now[0], kid=f"forged-{i}"))
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0])) is True


def test_stale_key_is_not_trusted_forever(keypair):
    from mintage.webhook import MAX_LOOKUPS_PER_WINDOW, MAX_STALE_KEY_SECONDS

    g = CountingGateway()
    g.webhook_keys[KID] = dict(keypair[1])
    now = [1000.0]
    v = WebhookVerifier(g, clock=lambda: now[0])
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0])) is True
    now[0] += MAX_STALE_KEY_SECONDS  # a day without a successful refresh
    for i in range(MAX_LOOKUPS_PER_WINDOW):  # and the budget is spent by forged kids
        v.verify(BODY, sign(keypair[0], BODY, iat=now[0], kid=f"forged-{i}"))
    assert v.verify(BODY, sign(keypair[0], BODY, iat=now[0])) is False


def test_status_changes_request_a_notification_check(engine, cipher):
    seed_item(engine, cipher)
    calls = []

    def send(payload):
        return handle_event({**payload, "item_id": "item-1"}, engine=engine,
                            sync=RecordingSync(), executor=InlineExecutor(),
                            on_status=lambda: calls.append(payload["webhook_code"]))

    send({"webhook_type": "ITEM", "webhook_code": "PENDING_EXPIRATION"})
    send({"webhook_type": "ITEM", "webhook_code": "ERROR",
          "error": {"error_code": "ITEM_LOGIN_REQUIRED"}})
    send({"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE"})
    assert calls == ["PENDING_EXPIRATION", "ERROR"]

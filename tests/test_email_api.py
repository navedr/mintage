import base64
import hashlib
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.email_api import register_email_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.config import load_settings
from mintage.gmail.gateway import GoogleError
from mintage.store import email_repo
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync
from tests.gmail_fakes import FakeGoogle


def build(settings, engine, cipher, google):
    clock = lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # noqa: E731
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=clock, google=google)
    mcp = FastMCP("t")
    register_email_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver",
                        follow_redirects=False)
    raw, session = deps.sessions.create()
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, session


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def ctx(env, engine, cipher, google):
    settings = load_settings({**env, "GOOGLE_CLIENT_ID": "g", "GOOGLE_CLIENT_SECRET": "s"})
    return build(settings, engine, cipher, google)


def h(session):
    return {"origin": "https://testserver", "x-csrf-token": session.csrf_token}


def connect(client, session):
    url = client.post("/admin/api/email/connect", headers=h(session)).json()["url"]
    return parse_qs(urlparse(url).query)["state"][0]


def test_disabled_reports_enabled_false(settings, engine, cipher):
    client, _, _ = build(settings, engine, cipher, None)
    assert client.get("/admin/api/email").json() == {"enabled": False, "accounts": []}
    assert client.get("/admin/google/callback").status_code == 404


def test_requires_session_and_csrf(ctx):
    client, _, session = ctx
    assert client.post("/admin/api/email/connect").status_code == 403
    client.cookies.clear()
    assert client.get("/admin/api/email").status_code == 401
    r = client.get("/admin/google/callback?state=x&code=y")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_connect_flow_stores_encrypted_token(ctx, google, cipher):
    client, deps, session = ctx
    state = connect(client, session)
    r = client.get(f"/admin/google/callback?state={state}&code=c1")
    assert r.status_code == 303
    assert r.headers["location"] == "/admin/settings/email?connected=1"
    assert google.exchanged[0]["redirect_uri"] == "https://testserver/admin/google/callback"
    assert len(google.exchanged[0]["verifier"]) >= 43  # PKCE verifier was kept server-side
    accounts = client.get("/admin/api/email").json()["accounts"]
    assert [(a["address"], a["status"], a["hidden"]) for a in accounts] == [
        ("me@example.com", "ok", False)]
    with deps.engine.connect() as c:
        row = email_repo.get_active(c, accounts[0]["id"])
    assert row["refresh_token_enc"] != "rt-new"
    assert cipher.decrypt(row["refresh_token_enc"]) == "rt-new"


def test_state_is_single_use_and_session_bound(ctx, engine, cipher, google, env):
    client, deps, session = ctx
    state = connect(client, session)
    assert client.get(f"/admin/google/callback?state={state}&code=c").headers[
        "location"].endswith("connected=1")
    again = client.get(f"/admin/google/callback?state={state}&code=c")
    assert again.headers["location"].endswith("error=failed")
    # a state started in another admin session is refused
    other_state = connect(client, session)
    raw2, _ = deps.sessions.create()
    client.cookies.set(SESSION_COOKIE, raw2)
    r = client.get(f"/admin/google/callback?state={other_state}&code=c")
    assert r.headers["location"].endswith("error=failed")
    assert len(google.exchanged) == 1


def test_cancel_and_exchange_failure(ctx, google):
    client, _, session = ctx
    state = connect(client, session)
    assert client.get(f"/admin/google/callback?state={state}&error=access_denied").headers[
        "location"].endswith("error=cancelled")
    state = connect(client, session)
    assert client.get(f"/admin/google/callback?state={state}&code=bad").headers[
        "location"].endswith("error=failed")


@pytest.mark.parametrize("scope", [
    "openid email",  # read-only box unticked
    "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.modify",
])
def test_wrong_scopes_are_refused_and_revoked(ctx, google, scope):
    client, _, session = ctx
    google.grant["scope"] = scope
    state = connect(client, session)
    r = client.get(f"/admin/google/callback?state={state}&code=c")
    assert r.headers["location"].endswith("error=scope")
    assert google.revoked_tokens == ["rt-new"]
    assert client.get("/admin/api/email").json()["accounts"] == []


def test_hide_and_remove(ctx, google, engine, cipher):
    client, _, session = ctx
    with engine.begin() as c:
        aid = email_repo.upsert_account(c, address="a@example.com",
                                        refresh_token_enc=cipher.encrypt("rt-a"), now="x")
    assert client.post(f"/admin/api/email/{aid}/hidden", json={"hidden": True},
                       headers=h(session)).json() == {"ok": True}
    assert client.get("/admin/api/email").json()["accounts"][0]["hidden"] is True
    assert client.post(f"/admin/api/email/{aid}/hidden", json={"hidden": "yes"},
                       headers=h(session)).status_code == 400
    assert client.post(f"/admin/api/email/{aid}/remove", headers=h(session)).json() == {
        "ok": True}
    assert google.revoked_tokens == ["rt-a"]
    assert client.get("/admin/api/email").json()["accounts"] == []
    assert client.post(f"/admin/api/email/{aid}/remove", headers=h(session)).status_code == 404


def test_pending_connects_are_capped(ctx):
    client, _, session = ctx
    for _ in range(20):
        connect(client, session)
    r = client.post("/admin/api/email/connect", headers=h(session))
    assert r.status_code == 429 and r.json() == {"error": "too_many_pending"}


def test_remove_survives_unreadable_token(ctx, google, engine):
    client, _, session = ctx
    with engine.begin() as c:
        aid = email_repo.upsert_account(c, address="a@example.com",
                                        refresh_token_enc="garbage", now="x")
    assert client.post(f"/admin/api/email/{aid}/remove", headers=h(session)).json() == {
        "ok": True}
    assert google.revoked_tokens == []
    assert client.get("/admin/api/email").json()["accounts"] == []


# ---- hardening -------------------------------------------------------------------------------

@pytest.fixture
def account(engine, cipher):
    with engine.begin() as c:
        return email_repo.upsert_account(c, address="a@example.com",
                                         refresh_token_enc=cipher.encrypt("rt-a"), now="x")


@pytest.mark.parametrize("action", ["hidden", "remove"])
@pytest.mark.parametrize("headers", [
    lambda s: {"origin": "https://evil.example", "x-csrf-token": s.csrf_token},
    lambda s: {"origin": "https://testserver", "x-csrf-token": "wrong"},
    lambda s: {"origin": "https://testserver"},
])
def test_mutations_need_same_origin_and_csrf_token(ctx, google, account, action, headers):
    client, _, session = ctx
    r = client.post(f"/admin/api/email/{account}/{action}", json={"hidden": True},
                    headers=headers(session))
    assert r.status_code == 403
    assert google.revoked_tokens == []
    assert client.get("/admin/api/email").json()["accounts"][0]["hidden"] is False


def test_state_expires_after_ten_minutes(ctx, google, monkeypatch):
    client, _, session = ctx
    now = [1000.0]
    monkeypatch.setattr("mintage.admin.email_api.time.monotonic", lambda: now[0])
    state = connect(client, session)
    now[0] += 601
    r = client.get(f"/admin/google/callback?state={state}&code=c")
    assert r.headers["location"].endswith("error=failed")
    assert google.exchanged == []


def test_pkce_challenge_is_s256_of_the_verifier(ctx, google):
    client, _, session = ctx
    url = client.post("/admin/api/email/connect", headers=h(session)).json()["url"]
    q = parse_qs(urlparse(url).query)
    client.get(f"/admin/google/callback?state={q['state'][0]}&code=c")
    verifier = google.exchanged[0]["verifier"]
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(
        b"=").decode()
    assert q["cc"][0] == expected


def test_userinfo_failure_revokes_the_grant(ctx, google):
    client, _, session = ctx

    def fail(token):
        raise GoogleError("userinfo_failed", 401)

    google.userinfo_email = fail
    state = connect(client, session)
    r = client.get(f"/admin/google/callback?state={state}&code=c")
    assert r.headers["location"].endswith("error=failed")
    assert google.revoked_tokens == ["rt-new"]
    assert client.get("/admin/api/email").json()["accounts"] == []


def test_reconnect_replaces_token_without_revoking_the_old_one(ctx, google, engine, cipher,
                                                               account):
    client, _, session = ctx
    with engine.begin() as c:
        email_repo.set_status(c, account, "needs_reconnect", "invalid_grant")
    google.email = "A@Example.com"
    state = connect(client, session)
    assert client.get(f"/admin/google/callback?state={state}&code=c").headers[
        "location"].endswith("connected=1")
    accounts = client.get("/admin/api/email").json()["accounts"]
    assert [(a["id"], a["status"]) for a in accounts] == [(account, "ok")]
    with engine.connect() as c:
        assert cipher.decrypt(email_repo.get_active(c, account)["refresh_token_enc"]) == "rt-new"
    assert google.revoked_tokens == []  # revoking rt-a would also kill rt-new (same grant)


def test_failed_revoke_of_a_refused_grant_is_logged(ctx, google, caplog):
    client, _, session = ctx
    google.grant["scope"] = "openid email"
    google.revoke = lambda token: False
    state = connect(client, session)
    with caplog.at_level("WARNING", logger="mintage.admin"):
        client.get(f"/admin/google/callback?state={state}&code=c")
    assert any(getattr(r, "reason", None) == "revoke_failed" for r in caplog.records)

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastmcp import FastMCP
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from mintage.admin import deps as deps_mod
from mintage.admin.auth_routes import register_auth_routes
from mintage.admin.deps import AdminDeps, make_templates
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from tests.fakes import FakeGateway, FakeGitHub


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def build(settings, engine, cipher, clock, github):
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=github, gateway=FakeGateway(), sync=None, cipher=cipher,
                     executor=None, templates=make_templates(), clock=clock)
    mcp = FastMCP("t")
    register_auth_routes(mcp, deps)

    @mcp.custom_route("/admin", methods=["GET"])
    async def probe(request):
        s = deps_mod.current_session(deps, request)
        return PlainTextResponse("in" if s else "out")

    return TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver"), deps


def login(client):
    r = client.get("/admin/login/github", follow_redirects=False)
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    return client.get("/admin/callback", params={"code": "abc", "state": state},
                      follow_redirects=False)


def test_login_redirects_to_github_with_pkce(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    r = client.get("/admin/login/github", follow_redirects=False)
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"][0] and q["code_challenge"][0]
    assert q["redirect_uri"][0] == "https://testserver/admin/callback"
    assert "__Host-mintage_login" in r.headers["set-cookie"]


def test_allowed_user_gets_session(settings, engine, cipher, clock):
    gh = FakeGitHub()
    client, _ = build(settings, engine, cipher, clock, gh)
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE))
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    assert gh.exchanges[0]["verifier"]
    assert client.get("/admin").text == "in"


def test_other_github_user_is_forbidden(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub(user_id=1))
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?error=not_allowed"
    assert SESSION_COOKIE not in r.headers.get("set-cookie", "")
    assert client.get("/admin").text == "out"


def test_state_mismatch_rejected(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    client.get("/admin/login/github", follow_redirects=False)
    r = client.get("/admin/callback", params={"code": "abc", "state": "forged"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?error=failed"


def test_callback_without_login_cookie_rejected(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    r = client.get("/admin/callback", params={"code": "abc", "state": "x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?error=failed"


def test_cancel_on_github_says_cancelled(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    client.get("/admin/login/github", follow_redirects=False)
    r = client.get("/admin/callback", params={"error": "access_denied", "state": "x"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?error=cancelled"


def test_idle_and_absolute_expiry(settings, engine, cipher, clock):
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    login(client)
    clock.now += timedelta(minutes=29)
    assert client.get("/admin").text == "in"
    clock.now += timedelta(minutes=31)
    assert client.get("/admin").text == "out"
    login(client)
    for _ in range(17):  # keep active every 29 min past the 8h absolute limit
        clock.now += timedelta(minutes=29)
        client.get("/admin")
    assert client.get("/admin").text == "out"


def test_logout_requires_csrf_and_origin(settings, engine, cipher, clock):
    client, deps = build(settings, engine, cipher, clock, FakeGitHub())
    login(client)
    assert client.post("/admin/logout", data={"csrf": "wrong"},
                       headers={"origin": "https://testserver"}).status_code == 403
    session = deps.sessions.lookup(client.cookies.get(SESSION_COOKIE))
    assert client.post("/admin/logout", data={"csrf": session.csrf_token},
                       headers={"origin": "https://evil.example"}).status_code == 403
    r = client.post("/admin/logout", data={"csrf": session.csrf_token},
                    headers={"origin": "https://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?signed_out=1"
    assert client.get("/admin").text == "out"


def test_session_ids_stored_hashed(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    raw, session = store.create()
    assert session.id_hash != raw and len(session.id_hash) == 64
    assert store.lookup(raw) == session
    assert store.lookup("nope") is None and store.lookup(None) is None

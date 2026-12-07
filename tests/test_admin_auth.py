from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastmcp import FastMCP
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from mintage.admin import deps as deps_mod
from mintage.admin.auth_routes import register_auth_routes
from mintage.admin.deps import AdminDeps
from mintage.admin.sessions import SESSION_COOKIE, SessionStore, device_name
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
                     executor=None, clock=clock)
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


def test_form_logout_route_is_gone(settings, engine, cipher, clock):
    """Sign-out is /admin/api/logout (JSON). No route parses multipart bodies, so an
    unauthenticated upload can't spool files into /tmp."""
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    r = client.post("/admin/logout", files={"f": ("x.bin", b"\0" * 4096)},
                    headers={"origin": "https://testserver"})
    assert r.status_code in (404, 405)


IPHONE_APP = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15"
              " (KHTML, like Gecko) Mobile/15E148")


def login_from_app(client, query=""):
    r = client.get(f"/admin/login/github{query}", follow_redirects=False)
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    return client.get("/admin/callback", params={"code": "abc", "state": state},
                      headers={"user-agent": IPHONE_APP}, follow_redirects=False)


def session_cookie(r):
    return next(h for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE))


def test_installed_app_gets_the_same_short_session(settings, engine, cipher, clock):
    """No "Remember this device": the old ?remember=1 is ignored, and the app times out too."""
    client, _ = build(settings, engine, cipher, clock, FakeGitHub())
    cookie = session_cookie(login_from_app(client, "?remember=1"))
    assert "Max-Age=28800" in cookie  # 8 hours
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    clock.now += timedelta(minutes=31)
    assert client.get("/admin").text == "out"


def test_sessions_from_the_remember_era_end_like_any_other(settings, engine, cipher, clock):
    """A session stored as remembered, with a 90-day expires_at, still ends 8 h after sign-in."""
    from sqlalchemy import update

    from mintage.store.schema import admin_sessions
    store = SessionStore(engine, clock)
    raw, _ = store.create()
    with engine.begin() as c:
        c.execute(update(admin_sessions).values(
            remembered=True, expires_at=(clock.now + timedelta(days=90)).isoformat()))
    for _ in range(16):  # used every 29 minutes, so never idle
        clock.now += timedelta(minutes=29)
        assert store.lookup(raw) is not None
    clock.now += timedelta(minutes=29)  # 8 h 13 min after sign-in
    assert store.lookup(raw) is None


@pytest.mark.parametrize("ua,name", [
    (IPHONE_APP, "iPhone · Safari"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like"
     " Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "iPhone · Safari"),
    ("Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko)"
     " Chrome/131.0 Mobile Safari/537.36", "Android · Chrome"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"
     " Version/18.1 Safari/605.1.15", "Mac · Safari"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
     " Chrome/131.0 Safari/537.36 Edg/131.0", "Windows · Edge"),
    ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "Linux · Firefox"),
    ("", "Device · Browser"),
    (None, "Device · Browser"),
    ("<script>" + "x" * 5000, "Device · Browser"),
])
def test_device_name_never_keeps_the_raw_user_agent(ua, name):
    assert device_name(ua) == name


def test_session_ids_stored_hashed(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    raw, session = store.create()
    assert session.id_hash != raw and len(session.id_hash) == 64
    assert session.id == 1
    assert store.lookup(raw) == session
    assert store.lookup("nope") is None and store.lookup(None) is None
    _, second = store.create(device="Mac · Safari")
    assert second.id == 2


def test_session_ids_are_never_reused(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    store.create()
    raw_top, top = store.create()
    store.destroy(raw_top)  # delete the highest id
    _, again = store.create()
    assert again.id == 3


PUSH_ROW = {"name": "x", "keys_enc": "k", "types": "[]", "failures": 0,
            "created_at": "2026-11-29T00:00:00+00:00"}


def add_push(engine, session_id, n=1):
    from mintage.store.schema import push_devices
    with engine.begin() as c:
        c.execute(push_devices.insert().values(
            session_id=session_id, endpoint=f"https://fcm.googleapis.com/fcm/send/{session_id}-{n}",
            **PUSH_ROW))


def push_sessions(engine):
    from sqlalchemy import select

    from mintage.store.schema import push_devices
    with engine.connect() as c:
        return sorted(c.execute(select(push_devices.c.session_id)).scalars(),
                      key=lambda v: (v is None, v))


def test_push_devices_outlive_logout_and_expiry(settings, engine, cipher, clock):
    """Notifications keep coming after signing out or timing out; only Settings turns them off."""
    store = SessionStore(engine, clock)
    raw_a, a = store.create()
    raw_b, b = store.create()
    for sid in (a.id, b.id):
        add_push(engine, sid)
    add_push(engine, None)
    store.destroy(raw_a)  # what /admin/api/logout calls
    clock.now += timedelta(minutes=31)  # b is idle-expired; lookup notices and deletes it
    assert store.lookup(raw_b) is None
    clock.now += timedelta(hours=9)
    assert store.sweep_expired() == 0
    assert push_sessions(engine) == [a.id, b.id, None]


def test_sweep_removes_expired_sessions_nobody_looked_up(settings, engine, cipher, clock):
    store = SessionStore(engine, clock)
    _, tab = store.create()
    clock.now += timedelta(hours=8, minutes=30)  # past the tab's 8 h limit, never looked up again
    raw_fresh, _ = store.create()
    add_push(engine, tab.id)
    clock.now += timedelta(minutes=1)
    assert store.sweep_expired() == 1
    assert store.lookup(raw_fresh) is not None
    assert push_sessions(engine) == [tab.id]

"""A viewer signs in with Google and can only look at the finance pages."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import update
from starlette.testclient import TestClient

from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.app import create_app
from mintage.config import load_settings
from mintage.store import repo
from mintage.store.db import make_engine
from mintage.store.schema import admin_sessions
from tests.factories import plaid_account, seed_item
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor
from tests.gmail_fakes import FakeGoogle

VIEWER = "pat@example.com"
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
PERIOD = "?start=2026-12-01&end=2026-12-17"

# Everything a viewer may call. A new route is owner-only until it is added here on purpose.
VIEWER_ROUTES = {
    ("GET", "/admin/api/session"), ("GET", "/admin/api/overview"),
    ("GET", "/admin/api/dashboard"), ("GET", "/admin/api/transactions"),
    ("GET", "/admin/api/net-worth"), ("GET", "/admin/api/recurring"),
    ("GET", "/admin/api/alerts"), ("GET", "/admin/api/spending"),
    ("GET", "/admin/api/spending/{category}"), ("GET", "/admin/api/merchants/{key:path}"),
    ("GET", "/admin/api/investments"), ("POST", "/admin/api/logout"),
}
PUBLIC_ROUTES = {("GET", "/admin/api/sign-in")}


@pytest.fixture
def google():
    g = FakeGoogle()
    g.email = VIEWER
    return g


@pytest.fixture
def viewer_env(env):
    from mintage.notify.vapid import generate_keys
    private, public = generate_keys()
    return {**env, "GOOGLE_CLIENT_ID": "g", "GOOGLE_CLIENT_SECRET": "s",
            "VIEWER_GOOGLE_EMAILS": VIEWER, "VAPID_PUBLIC_KEY": public,
            "VAPID_PRIVATE_KEY": private, "VAPID_SUBJECT": "mailto:owner@example.com"}


@pytest.fixture
def app(viewer_env, google):
    return create_app(load_settings(viewer_env), gateway=FakeGateway(), github=FakeGitHub(),
                      google=google, push_sender=object(), push_executor=InlineExecutor(),
                      executor=InlineExecutor(), clock=lambda: NOW)


@pytest.fixture
def client(app):
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


@pytest.fixture
def db(client, viewer_env):  # after the app has created its tables
    return make_engine(load_settings(viewer_env).database_url)


def start(client, provider="google"):
    r = client.get(f"/admin/login/{provider}")
    return parse_qs(urlparse(r.headers["location"]).query)["state"][0]


def sign_in(client, code="abc"):
    return client.get("/admin/login/google/callback",
                      params={"code": code, "state": start(client)})


def headers(client):
    return {"origin": "https://testserver",
            "x-csrf-token": client.get("/admin/api/session").json()["csrf"]}


def test_viewer_signs_in_with_google(client, google):
    assert client.get("/admin/api/sign-in").json() == {"github": True, "google": True}
    r = sign_in(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE))
    assert "HttpOnly" in cookie and "Secure" in cookie and "Max-Age=28800" in cookie
    assert google.exchanged[0]["redirect_uri"] == (
        "https://testserver/admin/login/google/callback")
    assert client.get("/admin/api/session").json()["role"] == "viewer"


def test_other_google_accounts_and_failures_get_no_session(client, google):
    google.email = "someone@example.com"
    r = sign_in(client)
    assert r.headers["location"] == "/admin/login?error=not_allowed"
    google.email = VIEWER
    assert sign_in(client, "bad").headers["location"] == "/admin/login?error=failed"
    start(client)
    r = client.get("/admin/login/google/callback", params={"code": "abc", "state": "forgé"})
    assert r.headers["location"] == "/admin/login?error=failed"
    assert client.get("/admin/api/session").status_code == 401


def test_one_providers_sign_in_cannot_finish_at_the_other(client):
    for begun, callback in (("google", "/admin/callback"),
                            ("github", "/admin/login/google/callback")):
        r = client.get(callback, params={"code": "abc", "state": start(client, begun)})
        assert r.headers["location"] == "/admin/login?error=failed"
    assert client.get("/admin/api/session").status_code == 401


def test_every_route_is_owner_only_unless_listed(app, client):
    """Walks the real app's routes, so a new one can't be opened to viewers by accident."""
    sign_in(client)
    auth = headers(client)
    seen = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/admin/api/"):
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            seen.add((method, path))
            if (method, path) in VIEWER_ROUTES | PUBLIC_ROUTES:
                continue
            url = (path.replace("{item_id:int}", "1").replace("{account_id:int}", "1")
                   .replace("{device_id:int}", "1").replace("{account_id}", "acc-1")
                   .replace("{key}", "large:x"))
            assert "{" not in url, url
            r = client.request(method, url, headers=auth)
            assert (r.status_code, r.json()) == (403, {"error": "owner_only"}), (method, path)
    assert VIEWER_ROUTES | PUBLIC_ROUTES <= seen
    assert len(seen - VIEWER_ROUTES - PUBLIC_ROUTES) >= 20  # the owner's routes were walked
    assert client.get("/admin/google/callback").headers["location"] == "/admin/login"


def test_viewer_reads_finances_without_hidden_accounts(client, db, cipher):
    item = seed_item(db, cipher)
    secret = seed_item(db, cipher, plaid_item_id="item-2", institution_name="Secret Bank")
    with db.begin() as c:
        for item_id, accts in ((item, [plaid_account(),
                                       plaid_account(account_id="acc-h", name="Hidden one")]),
                               (secret, [plaid_account(account_id="acc-s", name="Secret one")])):
            repo.apply_sync(c, item_id=item_id, accounts=accts, added=[], modified=[],
                            removed=[], cursor="c", now=NOW.isoformat())
        repo.set_account_hidden(c, "acc-h", True)
        repo.set_account_hidden(c, "acc-s", True)
    sign_in(client)
    body = client.get("/admin/api/overview").json()
    assert set(body) == {"items", "accounts", "runs"}  # no Plaid counts
    assert [a["id"] for a in body["accounts"]] == ["acc-1"]
    assert [i["id"] for i in body["items"]] == [item]
    assert body["items"][0]["account_count"] == 1 and body["runs"] == []
    for path in ("dashboard" + PERIOD, "transactions" + PERIOD, "net-worth", "recurring",
                 "alerts", "spending" + PERIOD, "spending/TRAVEL" + PERIOD,
                 "investments" + PERIOD):
        r = client.get(f"/admin/api/{path}")
        assert r.status_code == 200, path
        assert "acc-h" not in r.text and "acc-s" not in r.text and "Secret" not in r.text


def test_viewer_can_log_out(client):
    sign_in(client)
    assert client.post("/admin/api/logout").status_code == 403  # still needs CSRF
    assert client.post("/admin/api/logout", headers=headers(client)).status_code == 200
    assert client.get("/admin/api/session").status_code == 401


def test_removing_the_address_ends_open_sessions(engine):
    raw, _ = SessionStore(engine, lambda: NOW, frozenset({VIEWER})).create(
        google_email=VIEWER)
    assert SessionStore(engine, lambda: NOW, frozenset({VIEWER})).lookup(raw).role == "viewer"
    assert SessionStore(engine, lambda: NOW).lookup(raw) is None
    with pytest.raises(ValueError):
        SessionStore(engine, lambda: NOW).create(google_email=VIEWER)


@pytest.mark.parametrize("role", [None, "", "admin"])
def test_sessions_without_a_known_role_are_refused(engine, role):
    store = SessionStore(engine, lambda: NOW)
    raw, _ = store.create()
    with engine.begin() as c:
        c.execute(update(admin_sessions).values(role=role))
    assert store.lookup(raw) is None


def test_google_sign_in_is_off_without_viewers(viewer_env, google):
    s = load_settings({**viewer_env, "VIEWER_GOOGLE_EMAILS": ""})
    app = create_app(s, gateway=FakeGateway(), github=FakeGitHub(), google=google,
                     push_sender=object(), push_executor=InlineExecutor(),
                     executor=InlineExecutor())
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    assert client.get("/admin/api/sign-in").json() == {"github": True, "google": False}
    assert "accounts.google.com" not in client.get("/admin/login/google").headers.get(
        "location", "")


OWNER = "owner@example.com"


@pytest.fixture
def google_owner(viewer_env, google):
    """The app with the owner on Google as well."""
    s = load_settings({**viewer_env, "OWNER_GOOGLE_EMAIL": " Owner@Example.com "})
    app = create_app(s, gateway=FakeGateway(), github=FakeGitHub(), google=google,
                     push_sender=object(), push_executor=InlineExecutor(),
                     executor=InlineExecutor(), clock=lambda: NOW)
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


def test_owner_signs_in_with_google_with_full_access(google_owner, google):
    client = google_owner
    assert client.get("/admin/api/sign-in").json() == {"github": False, "google": True}
    google.email = OWNER
    assert sign_in(client).headers["location"] == "/admin"
    assert client.get("/admin/api/session").json()["role"] == "owner"
    assert client.get("/admin/api/settings").status_code == 200


def test_viewers_stay_viewers_and_strangers_stay_out(google_owner, google):
    client = google_owner
    google.email = "someone@example.com"
    assert sign_in(client).headers["location"] == "/admin/login?error=not_allowed"
    google.email = VIEWER
    sign_in(client)
    assert client.get("/admin/api/session").json()["role"] == "viewer"
    assert client.get("/admin/api/settings").json() == {"error": "owner_only"}


def test_github_web_sign_in_is_off_once_the_owner_uses_google(google_owner):
    client = google_owner
    assert client.get("/admin/login/github").headers["location"] == "/admin/login"
    r = client.get("/admin/callback", params={"code": "abc", "state": start(client)})
    assert r.headers["location"] == "/admin/login?error=failed"
    assert client.get("/admin/api/session").status_code == 401


def test_changing_the_owner_account_ends_its_sessions(engine):
    def store(owner_email="", viewers=()):
        return SessionStore(engine, lambda: NOW, frozenset(viewers), owner_email)
    github, _ = store().create()
    by_google, session = store(OWNER).create(google_email=OWNER)
    assert session.is_owner and store(OWNER).lookup(by_google).is_owner
    assert store(OWNER).lookup(github) is None  # GitHub sign-ins end when Google takes over
    # Demoting the owner's address to viewer must not leave a full-access session behind.
    assert store("new@example.com", [OWNER]).lookup(by_google) is None
    raw, _ = store(OWNER).create(google_email=OWNER)
    assert store().lookup(raw) is None
    with pytest.raises(ValueError):
        store(OWNER).create()


@pytest.mark.parametrize("owner_email", ["", OWNER])
def test_a_blank_google_address_is_nobody(engine, owner_email):
    assert SessionStore(engine, lambda: NOW, frozenset({VIEWER}), owner_email).role_for("") is None

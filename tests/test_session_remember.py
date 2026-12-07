import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastmcp import FastMCP
from sqlalchemy import select
from starlette.testclient import TestClient

from mintage.admin.api import register_admin_api
from mintage.admin.deps import AdminDeps
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.clock import iso
from mintage.store.schema import admin_sessions
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

ORIGIN = "https://testserver"
URL = "/admin/api/session/remember"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

    def __call__(self):
        return self.now


@pytest.fixture
def ctx(settings, engine, cipher):
    clock = Clock()
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=clock)
    mcp = FastMCP("t")
    register_admin_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, session = deps.sessions.create()
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, session, clock, raw


def h(session):
    return {"origin": ORIGIN, "x-csrf-token": session.csrf_token}


def test_upgrade_makes_the_session_remembered(ctx, caplog):
    client, deps, session, clock, raw = ctx
    assert client.get("/admin/api/session").json()["remembered"] is False
    with caplog.at_level(logging.INFO, logger="mintage.admin"):
        r = client.post(URL, headers=h(session))
    assert r.status_code == 200 and r.json() == {"remembered": True}
    assert f"{SESSION_COOKIE}={raw}" in r.headers["set-cookie"]
    assert "Max-Age=7776000" in r.headers["set-cookie"]  # 90 days
    assert "Secure" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    assert "samesite=lax" in r.headers["set-cookie"].lower()
    assert [x.reason for x in caplog.records if getattr(x, "event", "") == "admin_login"] \
        == ["remembered_upgrade"]
    assert client.get("/admin/api/session").json()["remembered"] is True
    clock.now += timedelta(hours=2)  # would have ended an ordinary session
    assert deps.sessions.lookup(raw) is not None
    for _ in range(3):  # kept in use: day 87
        clock.now += timedelta(days=29)
        assert deps.sessions.lookup(raw) is not None
    clock.now += timedelta(days=3, hours=-2)  # just past 90 days after creation
    assert deps.sessions.lookup(raw) is None


def test_expires_ninety_days_after_creation_not_after_upgrade(ctx, engine):
    client, deps, session, clock, raw = ctx
    created = clock.now
    clock.now += timedelta(minutes=20)
    assert client.post(URL, headers=h(session)).status_code == 200
    with engine.connect() as conn:
        row = conn.execute(select(admin_sessions)).one()
    assert row.expires_at == iso(created + timedelta(days=90))
    for _ in range(3):  # kept in use: day 87
        clock.now += timedelta(days=29)
        assert deps.sessions.lookup(raw) is not None
    clock.now = created + timedelta(days=90, minutes=10)  # before upgrade + 90 days
    assert deps.sessions.lookup(raw) is None


def test_remember_twice_keeps_expiry(ctx, engine):
    _, deps, _, clock, raw = ctx
    assert deps.sessions.remember(raw) == "upgraded"
    with engine.connect() as conn:
        first = conn.execute(select(admin_sessions.c.expires_at)).scalar_one()
    clock.now += timedelta(days=5)
    assert deps.sessions.remember(raw) == "already"
    with engine.connect() as conn:
        assert conn.execute(select(admin_sessions.c.expires_at)).scalar_one() == first


def test_idle_ordinary_session_is_not_revived(ctx):
    _, deps, _, clock, raw = ctx
    clock.now += timedelta(minutes=31)
    assert deps.sessions.remember(raw) is False
    assert deps.sessions.lookup(raw) is None


def test_requires_csrf(ctx):
    client, deps, session, _, raw = ctx
    assert client.post(URL, headers={"origin": ORIGIN}).status_code == 403
    assert client.post(URL, headers=h(session) | {"x-csrf-token": "nope"}).status_code == 403
    assert client.get("/admin/api/session").json()["remembered"] is False


def test_is_idempotent_and_logs_once(ctx, caplog):
    client, _, session, _, _ = ctx
    with caplog.at_level(logging.INFO, logger="mintage.admin"):
        first = client.post(URL, headers=h(session))
        second = client.post(URL, headers=h(session))
    assert first.json() == second.json() == {"remembered": True}
    assert "Max-Age=7776000" in second.headers["set-cookie"]
    assert len([x for x in caplog.records if getattr(x, "reason", "") == "remembered_upgrade"]) == 1


def test_never_revives_an_expired_session(ctx):
    _, deps, _, clock, raw = ctx
    clock.now += timedelta(hours=9)
    assert deps.sessions.remember(raw) is False
    assert deps.sessions.lookup(raw) is None
    assert deps.sessions.remember(None) is False
    assert deps.sessions.remember("unknown") is False

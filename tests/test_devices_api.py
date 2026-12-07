from datetime import UTC, datetime

import pytest
from fastmcp import FastMCP
from sqlalchemy import select
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.devices_api import register_devices_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.store.schema import push_devices
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
def ctx(settings, engine, cipher):
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, lambda: NOW),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), clock=lambda: NOW)
    mcp = FastMCP("t")
    register_devices_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, me = deps.sessions.create(remember=True, device="iPhone · Safari")
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, me


def h(session):
    return {"origin": "https://testserver", "x-csrf-token": session.csrf_token}


def add_push_row(engine, session_id):
    with engine.begin() as c:
        c.execute(push_devices.insert().values(
            session_id=session_id, name="x", keys_enc="k", types="[]", failures=0,
            endpoint=f"https://fcm.googleapis.com/fcm/send/{session_id}",
            created_at="2026-12-06T00:00:00+00:00"))


def test_lists_remembered_devices_and_marks_this_one(ctx):
    client, deps, _ = ctx
    deps.sessions.create(remember=True, device="Mac · Safari")
    deps.sessions.create()  # a browser-tab session is not a remembered device
    devices = client.get("/admin/api/devices").json()["devices"]
    assert {(d["name"], d["current"]) for d in devices} == {
        ("iPhone · Safari", True), ("Mac · Safari", False)}
    assert set(devices[0]) == {"id", "name", "created_at", "last_used_at", "current"}


def test_sign_out_removes_the_session_and_its_push_device(ctx, engine):
    client, deps, me = ctx
    raw_other, other = deps.sessions.create(remember=True, device="Mac · Safari")
    add_push_row(engine, other.id)
    add_push_row(engine, me.id)
    r = client.post(f"/admin/api/devices/{other.id}/sign-out", headers=h(me))
    assert r.status_code == 200 and r.json() == {"ok": True, "signed_out_current": False}
    assert deps.sessions.lookup(raw_other) is None
    with engine.connect() as c:
        assert list(c.execute(select(push_devices.c.session_id)).scalars()) == [me.id]
    assert client.post("/admin/api/devices/999/sign-out", headers=h(me)).status_code == 404


def test_sign_out_needs_csrf_and_a_session(ctx):
    client, _, me = ctx
    assert client.post(f"/admin/api/devices/{me.id}/sign-out").status_code == 403
    client.cookies.clear()
    assert client.get("/admin/api/devices").status_code == 401


def test_signing_out_this_device_clears_the_cookie(ctx):
    client, _, me = ctx
    r = client.post(f"/admin/api/devices/{me.id}/sign-out", headers=h(me))
    assert r.json() == {"ok": True, "signed_out_current": True}
    assert "Max-Age=0" in r.headers["set-cookie"]
    assert client.get("/admin/api/devices").status_code == 401

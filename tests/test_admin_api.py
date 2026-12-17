from datetime import UTC, datetime

import pytest
from fastmcp import FastMCP
from sqlalchemy import select
from starlette.testclient import TestClient

from mintage import branding
from mintage.admin.api import register_admin_api
from mintage.admin.deps import AdminDeps
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.store import repo
from mintage.store.schema import accounts, items
from tests.factories import plaid_account, seed_item
from tests.fakes import TINY_PNG_B64, FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

ORIGIN = "https://testserver"
NOW = "2026-11-29T01:00:00+00:00"


@pytest.fixture
def ctx(settings, engine, cipher):
    clock = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # noqa: E731
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(),
                     clock=clock)
    mcp = FastMCP("t")
    register_admin_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, session = deps.sessions.create()
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, session


def h(session):
    return {"origin": ORIGIN, "x-csrf-token": session.csrf_token}


def synced_item(engine, cipher, **kw):
    item_id = seed_item(engine, cipher, **kw)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()], added=[], modified=[],
                        removed=[], cursor="c", now=NOW)
    return item_id


def test_expired_session_is_reported_as_expired(ctx):
    client, _, _ = ctx
    client.cookies.set(SESSION_COOKIE, "no-longer-valid")
    r = client.get("/admin/api/session")
    assert r.status_code == 401 and r.json() == {"error": "session_expired"}


def test_session_returns_csrf(ctx):
    client, _, session = ctx
    assert client.get("/admin/api/session").json() == {"csrf": session.csrf_token,
                                                        "role": "owner"}
    assert client.post("/admin/api/session/remember", headers=h(session)).status_code == 404


def test_unauthenticated_gets_401_everywhere(ctx):
    client, _, session = ctx
    client.cookies.clear()
    assert client.get("/admin/api/session").status_code == 401
    assert client.get("/admin/api/overview").json() == {"error": "unauthenticated"}
    assert client.post("/admin/api/link-token", json={"mode": "add"},
                       headers=h(session)).status_code == 401


@pytest.mark.parametrize("headers", [
    {"origin": ORIGIN},
    {"origin": ORIGIN, "x-csrf-token": "wrong"},
    {"origin": "https://evil.example", "x-csrf-token": "SESSION"},
    {"x-csrf-token": "SESSION"},
])
def test_mutations_require_csrf_and_origin(ctx, headers):
    client, deps, session = ctx
    headers = {k: (session.csrf_token if v == "SESSION" else v) for k, v in headers.items()}
    r = client.post("/admin/api/link-token", json={"mode": "add"}, headers=headers)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    assert deps.gateway.calls == []


def test_overview(ctx, engine, cipher):
    client, deps, _ = ctx
    item_id = synced_item(engine, cipher, institution_name="Chase")
    with engine.begin() as c:
        repo.increment_trial_items(c)
        repo.record_sync_run(c, item_id=item_id, trigger="manual", started_at=NOW,
                             finished_at=NOW, added=2)
    branding.refresh_branding(engine, deps.gateway, item_id, datetime(2026, 11, 29, tzinfo=UTC))
    body = client.get("/admin/api/overview").json()
    assert body["plaid_env"] == "sandbox"
    assert (body["slots_used"], body["slots_cap"]) == (1, 10)
    assert body["items"] == [{"id": item_id, "institution": "Chase", "status": "ok",
                              "error_code": None, "last_success_at": NOW, "account_count": 1,
                              "logo": "data:image/png;base64," + TINY_PNG_B64,
                              "brand_color": "#117ACA", "investments": None}]
    assert body["accounts"][0] == {"id": "acc-1", "institution": "Chase", "name": "Checking",
                                   "mask": "0001", "type": "depository", "subtype": "checking",
                                   "hidden": False}
    assert body["runs"][0]["added"] == 2 and body["runs"][0]["institution"] == "Chase"
    assert "access" not in str(body)  # no tokens leak


def test_overview_item_without_branding(ctx, engine, cipher):
    client, _, _ = ctx
    synced_item(engine, cipher)
    item = client.get("/admin/api/overview").json()["items"][0]
    assert item["logo"] is None and item["brand_color"] is None


def test_link_token_add_update_and_cap(ctx, engine, cipher):
    client, deps, session = ctx
    item_id = seed_item(engine, cipher)
    assert client.post("/admin/api/link-token", json={"mode": "add"},
                       headers=h(session)).json() == {"link_token": "link-sandbox-token"}
    client.post("/admin/api/link-token", json={"mode": "update", "item_id": item_id},
                headers=h(session))
    assert deps.gateway.calls == [("create_link_token", None),
                                  ("create_link_token", "access-sandbox-1")]
    assert client.post("/admin/api/link-token", json={"mode": "update", "item_id": 999},
                       headers=h(session)).status_code == 404
    assert client.post("/admin/api/link-token", json={"mode": "bogus"},
                       headers=h(session)).status_code == 400
    with engine.begin() as c:
        for _ in range(10):
            repo.increment_trial_items(c)
    r = client.post("/admin/api/link-token", json={"mode": "add"}, headers=h(session))
    assert r.status_code == 409 and r.json() == {"error": "item_cap_reached"}


def test_exchange_creates_encrypted_item_counts_slot_and_syncs(ctx, engine, cipher):
    client, deps, session = ctx
    r = client.post("/admin/api/exchange", headers=h(session), json={
        "public_token": "public-sandbox-1", "institution_id": "ins_3",
        "institution_name": "Chase"})
    item_id = r.json()["item_id"]
    with engine.connect() as c:
        row = repo.get_item(c, item_id)
        assert (row.plaid_item_id, row.institution_name) == ("item-new", "Chase")
        assert cipher.decrypt(row.access_token_enc) == "access-sandbox-new"
        assert repo.get_trial_items(c) == 1
    assert deps.sync.calls == [("sync_item", item_id, "link")]
    assert client.post("/admin/api/exchange", json={},
                       headers=h(session)).json() == {"error": "missing_public_token"}


def test_repaired_and_sync(ctx, engine, cipher):
    client, deps, session = ctx
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.set_item_status(c, item_id, "login_required", "ITEM_LOGIN_REQUIRED")
    assert client.post(f"/admin/api/items/{item_id}/repaired",
                       headers=h(session)).json() == {"ok": True}
    with engine.connect() as c:
        assert repo.get_item(c, item_id).status == "ok"
    client.post(f"/admin/api/items/{item_id}/sync", headers=h(session))
    assert deps.sync.calls == [("sync_item", item_id, "manual"), ("sync_item", item_id, "manual")]
    assert client.post("/admin/api/items/999/sync", headers=h(session)).status_code == 404


def test_remove_requires_exact_name(ctx, engine, cipher):
    client, deps, session = ctx
    item_id = seed_item(engine, cipher, institution_name="Chase")
    bad = client.post(f"/admin/api/items/{item_id}/remove", json={"confirm_name": "chase"},
                      headers=h(session))
    assert bad.status_code == 400 and bad.json() == {"error": "name_mismatch"}
    assert deps.gateway.removed == []
    ok = client.post(f"/admin/api/items/{item_id}/remove", json={"confirm_name": "Chase"},
                     headers=h(session))
    assert ok.json() == {"ok": True} and deps.gateway.removed == ["access-sandbox-1"]
    with engine.connect() as c:
        assert c.execute(select(items.c.removed_at)).scalar_one() is not None


def test_toggle_hidden(ctx, engine, cipher):
    client, _, session = ctx
    synced_item(engine, cipher)
    assert client.post("/admin/api/accounts/acc-1/hidden", json={"hidden": True},
                       headers=h(session)).json() == {"ok": True}
    with engine.connect() as c:
        assert c.execute(select(accounts.c.hidden)).scalar_one() is True
    assert client.post("/admin/api/accounts/acc-1/hidden", json={"hidden": "yes"},
                       headers=h(session)).status_code == 400
    assert client.post("/admin/api/accounts/nope/hidden", json={"hidden": True},
                       headers=h(session)).status_code == 404


def test_logout(ctx):
    client, deps, session = ctx
    raw = client.cookies.get(SESSION_COOKIE)
    r = client.post("/admin/api/logout", headers=h(session))
    assert r.json() == {"ok": True}
    assert deps.sessions.lookup(raw) is None


def test_repaired_resets_investments_flag(ctx, engine, cipher):
    client, deps, session = ctx
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        c.execute(items.update().where(items.c.id == item_id).values(investments="no"))
    client.post(f"/admin/api/items/{item_id}/repaired", headers=h(session))
    with engine.connect() as c:
        assert repo.get_item(c, item_id).investments is None


def test_repaired_clears_pending_expiration(ctx, engine, cipher):
    client, deps, session = ctx
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.set_item_status(c, item_id, "pending_expiration", None)
    client.post(f"/admin/api/items/{item_id}/repaired", headers=h(session))
    with engine.connect() as c:
        assert repo.get_item(c, item_id).status == "ok"

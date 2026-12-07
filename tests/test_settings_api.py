from datetime import UTC, date, datetime

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.admin.settings_api import register_settings_api
from mintage.insights.alerts import DEFAULT_THRESHOLDS
from mintage.spending import SpendingRules, build_rules
from mintage.store import dialect, repo
from mintage.store import settings as store_settings
from mintage.store.schema import settings as settings_table
from tests.factories import plaid_account, plaid_txn, seed_item
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

NOW = "2026-11-29T00:00:00+00:00"


def cat(primary, detailed):
    return {"personal_finance_category": {"primary": primary, "detailed": detailed}}


@pytest.fixture
def ctx(settings, engine, cipher):
    clock = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # noqa: E731
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(),
                     clock=clock)
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()], modified=[], removed=[],
                        cursor="c", now=NOW, added=[
                            plaid_txn(transaction_id="g", date=date(2026, 11, 20)),
                            plaid_txn(transaction_id="z", name="ZELLE TO JOHN", merchant_name=None,
                                      **cat("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")),
                            plaid_txn(transaction_id="p", amount=-2500, name="PAYROLL",
                                      merchant_name=None, **cat("INCOME", "INCOME_WAGES")),
                        ])
    mcp = FastMCP("t")
    register_settings_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, session = deps.sessions.create()
    client.cookies.set(SESSION_COOKIE, raw)
    return client, deps, session


def h(session):
    return {"origin": "https://testserver", "x-csrf-token": session.csrf_token}


def rules(deps):
    with deps.engine.connect() as c:
        return store_settings.load_rules(c)


def defaults_payload():
    return {
        "categories": [
            {"primary": "FOOD_AND_DRINK", "detailed": "FOOD_AND_DRINK_GROCERIES",
             "spending": True, "income": False},
            {"primary": "INCOME", "detailed": "INCOME_WAGES", "spending": False, "income": True},
            {"primary": "TRANSFER_OUT", "detailed": "TRANSFER_OUT_ACCOUNT_TRANSFER",
             "spending": False, "income": False},
        ],
        "net_refunds": False, "never_count": [], "always_count": [],
    }


def test_get_requires_session(ctx):
    client, _, _ = ctx
    client.cookies.clear()
    assert client.get("/admin/api/settings").status_code == 401


def test_get_returns_catalog_with_effective_and_default_states(ctx):
    client, _, _ = ctx
    body = client.get("/admin/api/settings").json()
    by = {c["detailed"]: c for c in body["categories"]}
    assert by["TRANSFER_OUT_ACCOUNT_TRANSFER"] == {
        "primary": "TRANSFER_OUT", "detailed": "TRANSFER_OUT_ACCOUNT_TRANSFER", "count": 1,
        "example": "ZELLE TO JOHN", "spending": False, "income": False,
        "default_spending": False, "default_income": False}
    assert by["FOOD_AND_DRINK_GROCERIES"]["spending"] is True
    assert by["INCOME_WAGES"]["income"] is True
    assert body["net_refunds"] is False and body["never_count"] == []


def test_put_saves_only_differences(ctx):
    client, deps, session = ctx
    payload = defaults_payload()
    payload["categories"][2]["spending"] = True
    payload["categories"][1]["income"] = False
    payload.update(net_refunds=True, never_count=["ZELLE TO NAVED", " ", "savings"])
    r = client.put("/admin/api/settings", json=payload, headers=h(session))
    assert r.status_code == 200
    assert rules(deps) == SpendingRules(
        spending={"TRANSFER_OUT_ACCOUNT_TRANSFER": True}, income={"INCOME_WAGES": False},
        net_refunds=True, never_count=("ZELLE TO NAVED", "savings"))
    by = {c["detailed"]: c for c in r.json()["categories"]}
    assert by["TRANSFER_OUT_ACCOUNT_TRANSFER"]["spending"] is True


def test_put_preserves_overrides_for_unseen_categories(ctx):
    client, deps, session = ctx
    with deps.engine.begin() as c:
        store_settings.save_rules(c, build_rules(spending={"TRAVEL_FLIGHTS": False}, income={},
                                                 net_refunds=False, never_count=[],
                                                 always_count=[]), NOW)
    client.put("/admin/api/settings", json=defaults_payload(), headers=h(session))
    assert rules(deps).spending == {"TRAVEL_FLIGHTS": False}


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(never_count=["x" * 101]),
    lambda p: p["categories"].append({"primary": None, "detailed": "FOO\n",
                                      "spending": True, "income": False}),
    lambda p: p["categories"].append({"primary": None, "detailed": "lower_case",
                                      "spending": True, "income": False}),
    lambda p: p["categories"][0].update(spending="yes"),
    lambda p: p.update(net_refunds="true"),
    lambda p: p.update(always_count="VENMO"),
    lambda p: p.update(categories="nope"),
])
def test_put_rejects_invalid_and_saves_nothing(ctx, mutate):
    client, deps, session = ctx
    payload = defaults_payload()
    mutate(payload)
    r = client.put("/admin/api/settings", json=payload, headers=h(session))
    assert r.status_code == 400 and "error" in r.json()
    assert rules(deps) == SpendingRules()


def test_put_and_reset_require_csrf(ctx):
    client, deps, session = ctx
    assert client.put("/admin/api/settings", json=defaults_payload(),
                      headers={"origin": "https://testserver"}).status_code == 403
    assert client.post("/admin/api/settings/reset",
                       headers={"origin": "https://evil.example",
                                "x-csrf-token": session.csrf_token}).status_code == 403


def test_reset(ctx):
    client, deps, session = ctx
    payload = defaults_payload()
    payload["net_refunds"] = True
    client.put("/admin/api/settings", json=payload, headers=h(session))
    r = client.post("/admin/api/settings/reset", headers=h(session))
    assert r.status_code == 200 and r.json()["net_refunds"] is False
    assert rules(deps) == SpendingRules()


def test_alert_thresholds_api(ctx):
    client, deps, session = ctx
    defaults = {"large_factor": 3.0, "new_merchant_min_cents": 5000, "duplicate_min_cents": 1000}
    assert client.get("/admin/api/alert-thresholds").json() == {**defaults, "defaults": defaults}
    hdrs = {"origin": "https://testserver", "x-csrf-token": session.csrf_token}
    r = client.put("/admin/api/alert-thresholds", headers=hdrs, json={
        "large_factor": 2.5, "new_merchant_min_cents": 10_000, "duplicate_min_cents": 1000})
    assert r.status_code == 200 and r.json()["large_factor"] == 2.5
    with deps.engine.connect() as c:
        assert store_settings.load_thresholds(c).new_merchant_min_cents == 10_000
    bad = client.put("/admin/api/alert-thresholds", headers=hdrs, json={"large_factor": 50})
    assert bad.status_code == 400 and "between 1.5 and 20" in bad.json()["error"]
    assert client.put("/admin/api/alert-thresholds", json={}).status_code == 403


def test_corrupt_stored_thresholds_fall_back_to_defaults(engine):
    with engine.begin() as c:
        dialect.upsert(c, settings_table, key=["key"], rows=[
            {"key": "alert_thresholds", "value": "{not json", "updated_at": NOW}])
    with engine.connect() as c:
        assert store_settings.load_thresholds(c) == DEFAULT_THRESHOLDS

from datetime import UTC, date, datetime

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps
from mintage.admin.insights_api import register_insights_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.insights.alerts import AlertThresholds
from mintage.store import repo
from mintage.store import settings as store_settings
from tests.factories import (
    inv_account,
    plaid_account,
    plaid_holding,
    plaid_inv_txn,
    plaid_security,
    plaid_txn,
    seed_item,
)
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

NOW = "2026-11-29T01:00:00+00:00"


@pytest.fixture
def ctx(settings, engine, cipher):
    clock = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # noqa: E731
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(),
                     clock=clock)
    mcp = FastMCP("t")
    register_insights_api(mcp, deps)
    client = TestClient(mcp.http_app(path="/mcp"), base_url="https://testserver")
    raw, _ = deps.sessions.create()
    client.cookies.set(SESSION_COOKIE, raw)
    item_id = seed_item(engine, cipher, institution_name="Chase")
    txns = [plaid_txn(transaction_id=f"t{n:03d}", date=date(2026, 11, 1 + n % 28),
                      amount=float(n + 1), merchant_name="Cafe" if n % 2 else "Whole Foods")
            for n in range(60)]
    txns.append(plaid_txn(transaction_id="pend", date=date(2026, 11, 28), amount=5.0,
                          pending=True))
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id,
                        accounts=[plaid_account(), plaid_account(account_id="acc-2", name="Card",
                                                                 type="credit")],
                        added=txns, modified=[], removed=[], cursor="c", now=NOW)
    return client, deps


def test_requires_session(ctx):
    client, _ = ctx
    client.cookies.clear()
    assert client.get("/admin/api/dashboard?start=2026-11-01&end=2026-11-30").status_code == 401
    assert client.get("/admin/api/transactions?start=2026-11-01&end=2026-11-30").status_code == 401


@pytest.mark.parametrize("query", [
    "", "start=2026-11-01", "start=2026-11-30&end=2026-11-01", "start=nope&end=2026-11-30",
    "start=2015-01-01&end=2026-11-30",
])
def test_bad_periods_are_rejected(ctx, query):
    client, deps = ctx
    for path in ("dashboard", "transactions"):
        r = client.get(f"/admin/api/{path}?{query}")
        assert r.status_code == 400 and " " in r.json()["error"]
    assert deps.gateway.calls == []


def test_dashboard(ctx):
    client, deps = ctx
    r = client.get("/admin/api/dashboard?start=2026-11-01&end=2026-11-30")
    assert r.status_code == 200
    body = r.json()
    assert body["currencies"][0]["cash_flow"]["out_cents"] == sum(range(1, 61)) * 100
    assert deps.gateway.calls == []


def test_transactions_paging_and_pending(ctx):
    client, _ = ctx
    first = client.get("/admin/api/transactions?start=2026-11-01&end=2026-11-30").json()
    assert first["total"] == 61 and len(first["rows"]) == 50
    assert first["rows"][0]["pending"] is True  # newest first; the pending row is on 11-28
    row = first["rows"][0]
    assert set(row) >= {"id", "date", "amount_cents", "currency", "name", "merchant_name",
                        "category_primary", "category_detailed", "pending", "account_id",
                        "account_name", "account_mask", "institution"}
    second = client.get(
        "/admin/api/transactions?start=2026-11-01&end=2026-11-30&offset=50").json()
    assert len(second["rows"]) == 11


def test_transactions_filters(ctx, engine):
    client, _ = ctx
    q = "/admin/api/transactions?start=2026-11-01&end=2026-11-30"
    assert client.get(q + "&q=cafe").json()["total"] == 30
    assert client.get(q + "&account_id=acc-2").json() == {"total": 0, "rows": []}
    assert client.get(q + "&account_id=does-not-exist").json() == {"total": 0, "rows": []}
    with engine.begin() as c:
        repo.set_account_hidden(c, "acc-1", True)
    assert client.get(q + "&account_id=acc-1").json()["total"] == 0
    assert client.get(q + "&offset=-1").status_code == 400


def test_insights_endpoints_require_session(ctx):
    client, _ = ctx
    client.cookies.clear()
    for path in ("net-worth", "recurring", "alerts", "spending?start=2026-11-01&end=2026-11-30",
                 "spending/TRAVEL?start=2026-11-01&end=2026-11-30", "merchants/Cafe",
                 "investments?start=2026-11-01&end=2026-11-30"):
        assert client.get(f"/admin/api/{path}").status_code == 401


def test_net_worth(ctx):
    client, deps = ctx
    body = client.get("/admin/api/net-worth").json()
    assert set(body) == {"currency", "other_currencies", "first_snapshot", "points"}
    assert body["currency"] == "USD" and body["first_snapshot"] == "2026-11-29"
    last = body["points"][-1]
    # Checking 1200.50 minus the card's 1200.50 owed.
    assert last == {"date": "2026-11-29", "cash_minus_debts_cents": 0,
                    "net_worth_cents": 0, "estimated": False}
    assert all(p["estimated"] for p in body["points"][:-1])
    assert len(body["points"]) <= 54  # weekly beyond 6 months
    short = client.get("/admin/api/net-worth?range=3m").json()
    assert short["points"][0]["date"] == "2026-11-01"  # the oldest transaction
    assert deps.gateway.calls == []


@pytest.mark.parametrize("value", ["5y", "1Y", "all", "365"])
def test_net_worth_rejects_bad_range(ctx, value):
    client, _ = ctx
    r = client.get(f"/admin/api/net-worth?range={value}")
    assert r.status_code == 400 and " " in r.json()["error"]


def add_txns(engine, txns, accounts=None):
    with engine.begin() as c:
        item_id = repo.list_items(c)[0].id
        repo.apply_sync(c, item_id=item_id, accounts=accounts or [plaid_account()], added=txns,
                        modified=[], removed=[], cursor="c", now=NOW)


def netflix(month, amount=15.99, **kw):
    return plaid_txn(**{"transaction_id": f"nf-{month}", "date": date(2026, month, 5),
                        "amount": amount, "merchant_name": "Netflix", **kw})


def test_recurring(ctx, engine):
    client, deps = ctx
    add_txns(engine, [netflix(m) for m in range(1, 12)]
             + [plaid_txn(transaction_id=f"pay-{m}", date=date(2026, m, 1), amount=-2500.0,
                          merchant_name=None, name="ACME PAYROLL",
                          personal_finance_category={"primary": "INCOME",
                                                     "detailed": "INCOME_WAGES"})
                for m in range(1, 12)]
             + [plaid_txn(transaction_id=f"card-{m}", date=date(2026, m, 8), amount=900.0,
                          merchant_name=None, name="CARD AUTOPAY",
                          personal_finance_category={
                              "primary": "LOAN_PAYMENTS",
                              "detailed": "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"})
                for m in range(1, 12)]
             + [netflix(m, transaction_id=f"hidden-{m}", account_id="acc-2",
                        merchant_name="Hulu") for m in range(1, 12)])
    with engine.begin() as c:
        repo.set_account_hidden(c, "acc-2", True)
    body = client.get("/admin/api/recurring").json()
    assert set(body) == {"currency", "other_currencies", "monthly_out_cents", "out", "income",
                         "stopped"}
    assert [i["merchant"] for i in body["out"]] == ["Netflix"]
    assert body["monthly_out_cents"] == 1599
    assert body["out"][0]["next_date"] == "2026-12-05"
    assert [i["merchant"] for i in body["income"]] == ["ACME PAYROLL"]
    assert body["stopped"] == []
    assert deps.gateway.calls == []


def csrf_headers(client, deps):
    session = deps.sessions.lookup(client.cookies.get(SESSION_COOKIE))
    return {"origin": "https://testserver", "x-csrf-token": session.csrf_token}


def test_alerts_and_dismissal(ctx, engine):
    client, deps = ctx
    add_txns(engine, [plaid_txn(transaction_id="tools-1", date=date(2026, 11, 20), amount=75.0,
                                merchant_name="Acme Tools")])
    body = client.get("/admin/api/alerts").json()
    assert set(body) == {"items", "dismissed_count"} and body["dismissed_count"] == 0
    item = next(i for i in body["items"] if i["key"] == "new_merchant:tools-1")
    assert item["reason"] == "First charge from this merchant" and item["amount_cents"] == 7500
    assert item["dismissed"] is False

    r = client.post("/admin/api/alerts/new_merchant:tools-1/dismiss",
                    headers=csrf_headers(client, deps))
    assert r.status_code == 200 and r.json() == {"ok": True}
    body = client.get("/admin/api/alerts").json()
    assert "new_merchant:tools-1" not in {i["key"] for i in body["items"]}
    assert body["dismissed_count"] == 1
    shown = client.get("/admin/api/alerts?include_dismissed=1").json()
    again = next(i for i in shown["items"] if i["key"] == "new_merchant:tools-1")
    assert again["dismissed"] is True
    assert deps.gateway.calls == []


def test_dismiss_requires_csrf_and_origin(ctx):
    client, deps = ctx
    url = "/admin/api/alerts/large:t001/dismiss"
    assert client.post(url).status_code == 403
    assert client.post(url, headers={"origin": "https://evil.example",
                                     "x-csrf-token": csrf_headers(client, deps)["x-csrf-token"]}
                       ).status_code == 403
    client.cookies.clear()
    assert client.post(url).status_code == 401


@pytest.mark.parametrize("key", ["weird:t1", "large:", "large:a b", "large:" + "x" * 129,
                                 "large:t1:extra"])
def test_dismiss_validates_the_key(ctx, key):
    client, deps = ctx
    r = client.post(f"/admin/api/alerts/{key}/dismiss", headers=csrf_headers(client, deps))
    assert r.status_code == 400 and " " in r.json()["error"]


def test_dismiss_stores_unknown_but_valid_keys(ctx, engine):
    client, deps = ctx
    r = client.post("/admin/api/alerts/duplicate:not-a-txn_1/dismiss",
                    headers=csrf_headers(client, deps))
    assert r.status_code == 200
    with engine.connect() as c:
        assert repo.dismissed_keys(c) == {"duplicate:not-a-txn_1"}


def test_alerts_rejects_bad_flag(ctx):
    client, _ = ctx
    assert client.get("/admin/api/alerts?include_dismissed=maybe").status_code == 400


def cat(primary, detailed=None):
    return {"personal_finance_category": {"primary": primary,
                                          "detailed": detailed or f"{primary}_OTHER"}}


def test_spending(ctx, engine):
    client, deps = ctx
    # Usual for FOOD_AND_DRINK (May-Oct): 600.00 over 6 months = 100.00/month.
    add_txns(engine, [plaid_txn(transaction_id=f"u{m}", date=date(2026, m, 10), amount=100.0,
                                merchant_name="Cafe") for m in range(5, 11)]
             + [plaid_txn(transaction_id="ly", date=date(2025, 11, 3), amount=50.0),
                plaid_txn(transaction_id="travel", date=date(2026, 11, 3), amount=200.0,
                          merchant_name="Airline", **cat("TRAVEL", "TRAVEL_FLIGHTS")),
                plaid_txn(transaction_id="xfer", date=date(2026, 11, 4), amount=999.0,
                          merchant_name=None, name="TRANSFER",
                          **cat("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER"))])
    body = client.get("/admin/api/spending?start=2026-11-01&end=2026-11-30").json()
    assert set(body) == {"currency", "other_currencies", "total_cents", "categories", "trend",
                         "yoy"}
    food = sum(range(1, 61)) * 100
    assert body["total_cents"] == food + 20_000  # the transfer is not spending
    first = body["categories"][0]
    assert first["key"] == "FOOD_AND_DRINK" and first["total_cents"] == food
    assert first["usual_monthly_cents"] == 10_000
    assert first["vs_usual"] == round((food - 10_000) / 10_000, 4)
    travel = body["categories"][1]
    assert travel["usual_monthly_cents"] is None and travel["vs_usual"] is None
    assert body["trend"]["months"][0] == "2025-12" and body["trend"]["months"][-1] == "2026-11"
    assert [s["key"] for s in body["trend"]["series"]] == ["FOOD_AND_DRINK", "TRAVEL"]
    assert body["trend"]["series"][0]["cents"][-2:] == [10_000, food]
    assert body["yoy"]["month"] == {"current_cents": food + 20_000, "last_year_cents": 5_000}
    assert body["yoy"]["ytd"]["current_cents"] == food + 20_000 + 60_000
    assert deps.gateway.calls == []


def test_spending_category_detail(ctx, engine):
    client, _ = ctx
    add_txns(engine, [plaid_txn(transaction_id="coffee", date=date(2026, 11, 5), amount=500.0,
                                merchant_name="Roastery",
                                **cat("FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE"))])
    body = client.get(
        "/admin/api/spending/FOOD_AND_DRINK?start=2026-11-01&end=2026-11-30").json()
    assert body["category"] == "FOOD_AND_DRINK" and body["currency"] == "USD"
    assert len(body["months"]) == 24 and body["months"][-1]["month"] == "2026-11"
    food = sum(range(1, 61)) * 100
    assert body["months"][-1]["cents"] == food + 50_000
    assert body["subcategories"] == [
        {"key": "FOOD_AND_DRINK_GROCERIES", "total_cents": food, "count": 60},
        {"key": "FOOD_AND_DRINK_COFFEE", "total_cents": 50_000, "count": 1}]
    assert [m["key"] for m in body["merchants"]] == ["Cafe", "Whole Foods", "Roastery"]


@pytest.mark.parametrize("path", ["spending/food", "spending/FOOD-1", "spending/" + "A" * 65])
def test_spending_category_is_validated(ctx, path):
    client, _ = ctx
    r = client.get(f"/admin/api/{path}?start=2026-11-01&end=2026-11-30")
    assert r.status_code == 400 and " " in r.json()["error"]


def test_spending_validates_period(ctx):
    client, _ = ctx
    for path in ("spending", "spending/FOOD_AND_DRINK"):
        assert client.get(f"/admin/api/{path}?start=2026-11-30&end=2026-11-01"
                          ).status_code == 400


def test_merchant(ctx, engine):
    client, deps = ctx
    add_txns(engine, [plaid_txn(transaction_id="slash", date=date(2026, 10, 1), amount=10.0,
                                merchant_name="AT&T / Wireless")])
    body = client.get("/admin/api/merchants/Cafe").json()
    assert body["merchant"] == "Cafe" and body["count"] == 30
    assert body["total_cents"] == sum(n + 1 for n in range(60) if n % 2) * 100
    assert body["accounts"] == [{"account_id": "acc-1", "name": "Checking", "mask": "0001"}]
    assert len(body["months"]) == 24 and body["category"] == "FOOD_AND_DRINK"
    slash = client.get("/admin/api/merchants/AT%26T%20%2F%20Wireless").json()
    assert slash["merchant"] == "AT&T / Wireless" and slash["count"] == 1
    missing = client.get("/admin/api/merchants/Nobody")
    assert missing.status_code == 404 and missing.json() == {"error": "unknown_merchant"}
    assert client.get("/admin/api/merchants/" + "x" * 201).status_code == 400
    assert deps.gateway.calls == []


def test_transactions_exact_filters(ctx):
    client, _ = ctx
    q = "/admin/api/transactions?start=2026-11-01&end=2026-11-30"
    assert client.get(q + "&merchant=Cafe").json()["total"] == 30
    assert client.get(q + "&merchant=cafe").json()["total"] == 0
    assert client.get(q + "&merchant=Caf").json()["total"] == 0
    assert client.get(q + "&category=FOOD_AND_DRINK").json()["total"] == 61
    assert client.get(q + "&category=TRAVEL").json()["total"] == 0
    assert client.get(q + "&category=food").status_code == 400
    assert client.get(q + "&merchant=" + "x" * 201).status_code == 400


def test_investments(ctx, engine):
    client, deps = ctx
    with engine.begin() as c:
        item_id = repo.list_items(c)[0].id
        repo.apply_investments(
            c, item_id=item_id, now=NOW, window_start=date(2024, 11, 29),
            window_end=date(2026, 11, 29), accounts=[inv_account()],
            securities=[plaid_security()],
            holdings=[plaid_holding()],  # VTI 3589.00, cost 3000.00
            transactions=[
                plaid_inv_txn(investment_transaction_id="div", type="cash", subtype="dividend",
                              amount=-12.34, date=date(2026, 11, 20)),
                plaid_inv_txn(investment_transaction_id="dep", type="cash", subtype="deposit",
                              amount=-500.0, date=date(2026, 10, 2)),
            ])
    body = client.get("/admin/api/investments?start=2026-10-01&end=2026-11-30").json()
    assert set(body) == {"currency", "other_currencies", "as_of", "value_cents",
                         "cost_basis_cents", "gain_cents", "holdings", "by_account", "by_type",
                         "months", "totals"}
    assert (body["value_cents"], body["cost_basis_cents"], body["gain_cents"]) == (
        358_900, 300_000, 58_900)
    assert body["holdings"][0]["ticker"] == "VTI" and body["holdings"][0]["share"] == 1.0
    assert [m["month"] for m in body["months"]] == ["2026-10", "2026-11"]
    assert body["totals"]["dividends_cents"] == 1_234
    assert body["totals"]["deposits_cents"] == 50_000
    assert client.get("/admin/api/investments?start=x&end=2026-11-30").status_code == 400
    assert deps.gateway.calls == []


def test_spending_vs_usual_uses_whole_months_only(ctx, engine):
    client, _ = ctx
    rent = cat("RENT_AND_UTILITIES", "RENT_AND_UTILITIES_RENT")
    add_txns(engine, [plaid_txn(transaction_id=f"rent-{y}-{m}", date=date(y, m, 1),
                                amount=2000.0, merchant_name="Landlord", **rent)
                      for y, m in [(2026, k) for k in range(1, 12)] + [(2025, 12)]])

    def rent_row(query):
        body = client.get(f"/admin/api/spending?{query}").json()
        return next(c for c in body["categories"] if c["key"] == "RENT_AND_UTILITIES")

    # Sep 1 - Nov 2: Nov's rent is paid but only 2 days of Nov have passed.
    row = rent_row("start=2026-09-01&end=2026-11-02")
    assert row["usual_monthly_cents"] == 200_000 and row["vs_usual"] == 0.0
    this_month = rent_row("start=2026-11-01&end=2026-11-29")
    assert this_month["usual_monthly_cents"] is None and this_month["vs_usual"] is None


def test_alerts_follow_stored_thresholds(ctx, engine):
    client, _ = ctx
    add_txns(engine, [plaid_txn(transaction_id="tools-1", date=date(2026, 11, 20), amount=75.0,
                                merchant_name="Acme Tools")])

    def keys():
        return {i["key"] for i in client.get("/admin/api/alerts").json()["items"]}

    assert "new_merchant:tools-1" in keys()
    with engine.begin() as c:
        store_settings.save_thresholds(c, AlertThresholds(new_merchant_min_cents=10_000), NOW)
    assert "new_merchant:tools-1" not in keys()


def test_transactions_filter_by_id(ctx):
    client, _ = ctx
    q = "/admin/api/transactions?start=2026-11-01&end=2026-11-30"
    body = client.get(q + "&txn=t001").json()
    assert body["total"] == 1 and [r["id"] for r in body["rows"]] == ["t001"]
    assert client.get(q + "&txn=nope").json()["total"] == 0
    bad = client.get(q + "&txn=" + "x" * 200)
    assert bad.status_code == 400

# Dashboards v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an Overview dashboard and a bank-style Transactions page to the Mintage admin UI, and start recording daily balance snapshots.

**Architecture:** Two new read-only admin JSON endpoints (`/admin/api/dashboard`, `/admin/api/transactions`) built on the existing `store.queries` helpers and spending rules, served by a new `admin/insights_api.py`. Aggregation lives in a new pure module `src/mintage/dashboard.py`. The React app gets two pages (`OverviewPage`, `TransactionsPage`), a shared period helper, and Recharts for charts. Snapshots are written inside `repo.apply_sync`.

**Tech Stack:** Python 3.12, FastMCP custom routes, SQLAlchemy Core (SQLite; Postgres-ready via `store/dialect.py`), pytest; React 19 + TS + Vite + Tailwind 4 + shadcn + TanStack Query + react-router 7, Recharts 3, vitest + Testing Library.

**Spec:** `docs/superpowers/specs/2026-11-30-dashboards-design.md`

## Global Constraints

- Read-only: the new endpoints call **no Plaid endpoint** and change no data.
- Every admin API route starts with `guard = api_guard(deps, request, mutate=False)` and returns `guard` if it is a `JSONResponse` (owner session required).
- `store/dialect.py` stays the only module importing `sqlalchemy.dialects.*` (a test enforces it); upserts go through `dialect.upsert`.
- Money crosses the API as integer cents. Plaid sign in the DB: positive = money out.
- Pending transactions: excluded on the dashboard; included (tagged) on the Transactions page.
- Hidden accounts and removed banks never appear anywhere.
- UI copy: sentence case, plain words, no raw Plaid codes; built with the `frontend-design:frontend-design` skill in the existing banknote palette (`--treasury`, `--indigo`, `--copper`, `--seal`, `--plum`, `--slate`, `--chart-1..5` in `web/src/globals.css`), Schibsted Grotesk body, Gloock (`font-display`) for big figures. Must work at 390px wide.
- Public repo: no owner-specific values (hostnames, IPs, emails, GitHub IDs) in code, tests or docs.
- Commands: Python tests `.venv/bin/pytest -q`, lint `.venv/bin/ruff check src tests`; web `cd web && npm test && npm run build` (also runs `tsc -b`).
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

---

### Task 1: Balance snapshots (recording only)

**Files:**
- Modify: `src/mintage/store/schema.py` (add table after `accounts`)
- Modify: `src/mintage/store/repo.py` (`apply_sync`, new `_snapshot_row`)
- Test: `tests/test_repo.py` (append)

**Interfaces:**
- Produces: table `balance_snapshots` with PK `(account_id, date)`. No reader yet.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_repo.py`; reuse its existing imports, add any missing ones):

```python
from sqlalchemy import select

from mintage.store.schema import balance_snapshots
from tests.factories import plaid_account, seed_item


def _snapshots(engine):
    with engine.connect() as c:
        return c.execute(select(balance_snapshots).order_by(
            balance_snapshots.c.account_id, balance_snapshots.c.date)).mappings().all()


def test_apply_sync_records_one_snapshot_per_account_per_day(engine, cipher):
    item_id = seed_item(engine, cipher)
    acct2 = plaid_account(account_id="acc-2", type="credit", subtype="credit card",
                          balances={"current": 50.25, "available": None, "limit": 1000,
                                    "iso_currency_code": "USD", "unofficial_currency_code": None})
    for now, current in [("2026-11-29T01:00:00+00:00", 1200.50),
                         ("2026-11-29T09:00:00+00:00", 1300.00),   # same day: overwrite
                         ("2026-11-30T01:00:00+00:00", 1400.00)]:  # next day: new row
        acct1 = plaid_account(balances={"current": current, "available": 1.0, "limit": None,
                                        "iso_currency_code": "USD",
                                        "unofficial_currency_code": None})
        with engine.begin() as c:
            repo.apply_sync(c, item_id=item_id, accounts=[acct1, acct2], added=[], modified=[],
                            removed=[], cursor="c", now=now)
    rows = _snapshots(engine)
    assert [(r["account_id"], r["date"], r["current_cents"]) for r in rows] == [
        ("acc-1", "2026-11-29", 130000), ("acc-1", "2026-11-30", 140000),
        ("acc-2", "2026-11-29", 5025), ("acc-2", "2026-11-30", 5025)]
    assert rows[0]["available_cents"] == 100 and rows[2]["limit_cents"] == 100000
    assert rows[0]["currency"] == "USD"
    assert rows[1]["captured_at"] == "2026-11-30T01:00:00+00:00"


def test_apply_sync_without_accounts_records_nothing(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[], added=[], modified=[], removed=[],
                        cursor="c", now="2026-11-29T01:00:00+00:00")
    assert _snapshots(engine) == []
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/test_repo.py -q`
Expected: FAIL with `ImportError: cannot import name 'balance_snapshots'`.

- [ ] **Step 3: Add the table** in `src/mintage/store/schema.py` directly after the `accounts` table:

```python
balance_snapshots = Table(
    "balance_snapshots", metadata,
    Column("account_id", String, ForeignKey("accounts.plaid_account_id"), primary_key=True),
    Column("date", String(10), primary_key=True),      # UTC day of the sync, YYYY-MM-DD
    Column("current_cents", Integer),
    Column("available_cents", Integer),
    Column("limit_cents", Integer),
    Column("currency", String),
    Column("captured_at", String, nullable=False),     # ISO timestamp of the sync that wrote it
)
```

(`init_db` runs `metadata.create_all`, which creates the new table on existing databases.)

- [ ] **Step 4: Record snapshots in `apply_sync`** (`src/mintage/store/repo.py`). Import the table (`from mintage.store.schema import balance_snapshots`), add the helper next to `_account_row`, and add the upsert right after the accounts upsert inside `apply_sync`:

```python
def _snapshot_row(account_row: dict, now: str) -> dict:
    return {
        "account_id": account_row["plaid_account_id"],
        "date": now[:10],
        "current_cents": account_row["balance_current_cents"],
        "available_cents": account_row["balance_available_cents"],
        "limit_cents": account_row["balance_limit_cents"],
        "currency": account_row["currency"],
        "captured_at": now,
    }
```

```python
    account_rows = [_account_row(item_id, a, now) for a in accounts]
    # `hidden` is not in the row dicts, so the upsert preserves it.
    _upsert(conn, accounts_t, "plaid_account_id", account_rows)
    # One balance snapshot per account per UTC day; a later sync the same day overwrites it.
    dialect.upsert(conn, balance_snapshots, key=["account_id", "date"],
                   rows=[_snapshot_row(r, now) for r in account_rows])
```

- [ ] **Step 5: Run tests**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check src tests`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add src/mintage/store/schema.py src/mintage/store/repo.py tests/test_repo.py
git commit -m "feat: record a daily balance snapshot per account on every sync"
```

---

### Task 2: Dashboard and transactions API

**Files:**
- Create: `src/mintage/dashboard.py`
- Create: `src/mintage/admin/insights_api.py`
- Modify: `src/mintage/store/queries.py` (`search_transactions` select list; new `account_flows`)
- Modify: `src/mintage/app.py` (register the new routes after `register_settings_api`)
- Test: `tests/test_dashboard.py`, `tests/test_insights_api.py`

**Interfaces:**
- Consumes: `queries.summarize(conn, SummaryFilter, rules)`, `queries.search_transactions(conn, TxnFilter)`, `queries.visible_accounts(conn)`, `queries.holding_rows(conn)`, `store.settings.load_rules(conn)`.
- Produces:
  - `dashboard.build_dashboard(conn, start: date, end: date, rules: SpendingRules) -> dict` (JSON shape below).
  - `dashboard.month_window_start(end: date) -> date` — first day of the month 11 months before `end`'s month.
  - `queries.account_flows(conn, start: date, end: date) -> list[dict]`.
  - `search_transactions` rows gain `account_id` and `institution` keys (MCP tools read keys explicitly, so they are unaffected).
  - `GET /admin/api/dashboard?start=YYYY-MM-DD&end=YYYY-MM-DD`
  - `GET /admin/api/transactions?start&end&account_id=&q=&offset=` → `{"total": int, "rows": [...]}`; page size 50.
  - Validation errors: 400 with `{"error": "<readable sentence>"}` (the web client shows 400 sentences containing a space verbatim).

**Dashboard JSON (exact keys):**

```json
{
  "period": {"start": "2026-09-01", "end": "2026-11-30"},
  "currencies": [{
    "currency": "USD", "count": 120,
    "cash_flow": {"out_cents": 0, "in_cents": 0, "net_cents": 0,
                  "months": [{"month": "2025-12", "out_cents": 0, "in_cents": 0}]},
    "categories": {"groups": [{"key": "FOOD_AND_DRINK", "total_cents": 0, "count": 0}],
                   "other_cents": 0},
    "merchants": [{"key": "Starbucks", "total_cents": 0, "count": 0}],
    "accounts": [{"account_id": "acc-1", "name": "Checking", "mask": "0001",
                  "institution": "Chase", "out_cents": 0, "in_cents": 0, "count": 0}]
  }],
  "balances": {"currency": "USD", "other_currencies": [], "as_of": "...",
               "assets_cents": 0, "liabilities_cents": 0, "net_worth_cents": 0,
               "groups": [{"type": "depository", "kind": "asset", "total_cents": 0,
                           "accounts": [{"account_id": "acc-1", "name": "Checking",
                                         "mask": "0001", "institution": "Chase",
                                         "balance_cents": 0}]}]},
  "portfolio": {"currency": "USD", "other_currencies": [], "as_of": "2026-11-27",
                "value_cents": 0,
                "holdings": [{"security_id": "sec-vti", "name": "Vanguard ...",
                              "ticker": "VTI", "value_cents": 0}],
                "other_cents": 0,
                "by_type": [{"type": "etf", "value_cents": 0}]}
}
```

Rules for the shape:
- `currencies` is ordered by `count` (number of non-pending transactions in the period, per currency) descending; a currency appears if it has any non-pending transaction in the period or in the 12-month window.
- `cash_flow.out_cents` / `in_cents`: `summarize(... direction="out"/"in", apply_rules=True)` totals for `[start, end]`; `net_cents = in_cents - out_cents`.
- `cash_flow.months`: exactly 12 entries, oldest first, from `month_window_start(end)` through `end`'s month, zero-filled; values from `summarize(group_by="month")` over `[month_window_start(end), end]`.
- `categories`: `summarize(group_by="category", direction="out", top_n=8)`; `other_cents = total_cents - sum(groups)`.
- `merchants`: `summarize(group_by="merchant", direction="out", top_n=10)` groups.
- `accounts`: `queries.account_flows` (raw amounts, **no** spending rules), ordered by `out_cents + in_cents` descending.
- `balances`: from `visible_accounts`. Kinds: `depository`, `investment`, any other/None type → `asset`; `credit`, `loan` → `liability`. Group order: depository, investment, credit, loan, other (type `None` reported as `"other"`). Accounts with `balance_current_cents is None` are skipped. Main currency = most common `currency` among the remaining accounts (ties: alphabetical; `None` counts as `"USD"`); only main-currency accounts are summed, other currencies listed in `other_currencies` (sorted). `as_of` = max `balances_as_of` of included accounts (null if none). Empty groups are omitted.
- `portfolio`: from `holding_rows`. Skip rows with `value_cents is None`. Main currency chosen the same way (None → "USD"). Aggregate value by `security_id` across accounts; `holdings` = top 10 by value (ties by name), `other_cents` = rest; `by_type` grouped by `security_type` (None → `"other"`) ordered by value desc. `as_of` = max `price_as_of` (null if none).

- [ ] **Step 1: Write the failing tests** — `tests/test_dashboard.py`:

```python
from datetime import date

from mintage.dashboard import build_dashboard, month_window_start
from mintage.spending import default_rules
from mintage.store import queries, repo
from tests.factories import plaid_account, plaid_holding, plaid_security, plaid_txn, seed_item

NOW = "2026-11-29T01:00:00+00:00"


def cat(primary, detailed):
    return {"personal_finance_category": {"primary": primary, "detailed": detailed}}


def seed(engine, cipher, txns, accounts=None):
    item_id = seed_item(engine, cipher, institution_name="Chase")
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=accounts or [plaid_account()],
                        added=txns, modified=[], removed=[], cursor="c", now=NOW)
    return item_id


def test_month_window_start():
    assert month_window_start(date(2026, 11, 30)) == date(2025, 12, 1)
    assert month_window_start(date(2026, 1, 15)) == date(2025, 2, 1)


def test_cash_flow_categories_merchants_and_accounts(engine, cipher):
    seed(engine, cipher, [
        plaid_txn(transaction_id="a", date=date(2026, 11, 3), amount=40.0),         # groceries
        plaid_txn(transaction_id="b", date=date(2026, 10, 5), amount=10.0, merchant_name="Cafe",
                  **cat("FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE")),
        plaid_txn(transaction_id="c", date=date(2026, 11, 1), amount=-1000.0, merchant_name=None,
                  name="PAYROLL", **cat("INCOME", "INCOME_WAGES")),
        plaid_txn(transaction_id="d", date=date(2026, 11, 2), amount=500.0, merchant_name=None,
                  name="TRANSFER", **cat("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")),
        plaid_txn(transaction_id="e", date=date(2026, 11, 4), amount=99.0, pending=True),
        plaid_txn(transaction_id="f", date=date(2026, 3, 4), amount=7.0),            # before period
    ])
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 10, 1), date(2026, 11, 30), default_rules())
    assert d["period"] == {"start": "2026-10-01", "end": "2026-11-30"}
    [usd] = d["currencies"]
    assert usd["currency"] == "USD"
    cf = usd["cash_flow"]
    # transfer excluded by rules, pending excluded
    assert (cf["out_cents"], cf["in_cents"], cf["net_cents"]) == (5000, 100000, 95000)
    months = {m["month"]: m for m in cf["months"]}
    assert len(cf["months"]) == 12 and cf["months"][0]["month"] == "2025-12"
    assert months["2026-11"] == {"month": "2026-11", "out_cents": 4000, "in_cents": 100000}
    assert months["2026-03"]["out_cents"] == 700
    assert months["2026-01"] == {"month": "2026-01", "out_cents": 0, "in_cents": 0}
    assert usd["categories"]["groups"][0] == {"key": "FOOD_AND_DRINK", "total_cents": 5000,
                                              "count": 2}
    assert usd["categories"]["other_cents"] == 0
    assert [m["key"] for m in usd["merchants"]] == ["Whole Foods", "Cafe"]
    # raw per-account totals include the transfer, still exclude pending
    [acct] = usd["accounts"]
    assert (acct["account_id"], acct["institution"], acct["out_cents"], acct["in_cents"],
            acct["count"]) == ("acc-1", "Chase", 55000, 100000, 4)


def test_balances_and_portfolio(engine, cipher):
    accts = [
        plaid_account(),  # depository 1200.50
        plaid_account(account_id="acc-cc", name="Card", type="credit", subtype="credit card",
                      balances={"current": 200.0, "available": None, "limit": 5000,
                                "iso_currency_code": "USD", "unofficial_currency_code": None}),
        plaid_account(account_id="acc-inv", name="Brokerage", type="investment",
                      subtype="brokerage",
                      balances={"current": 3589.0, "available": None, "limit": None,
                                "iso_currency_code": "USD", "unofficial_currency_code": None}),
        plaid_account(account_id="acc-cad", name="CAD", balances={
            "current": 10.0, "available": None, "limit": None, "iso_currency_code": "CAD",
            "unofficial_currency_code": None}),
    ]
    item_id = seed(engine, cipher, [], accounts=accts)
    with engine.begin() as c:
        repo.apply_investments(c, item_id=item_id, accounts=accts,
                               securities=[plaid_security(),
                                           plaid_security(security_id="sec-cash", name="Cash",
                                                          ticker_symbol=None, type="cash")],
                               holdings=[plaid_holding(),
                                         plaid_holding(security_id="sec-cash",
                                                       institution_value=100.0)],
                               transactions=[], start=date(2026, 1, 1), end=date(2026, 11, 29),
                               now=NOW)
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), default_rules())
    b = d["balances"]
    assert (b["currency"], b["other_currencies"]) == ("USD", ["CAD"])
    assert (b["assets_cents"], b["liabilities_cents"], b["net_worth_cents"]) == (
        120050 + 358900, 20000, 120050 + 358900 - 20000)
    assert [(g["type"], g["kind"], g["total_cents"]) for g in b["groups"]] == [
        ("depository", "asset", 120050), ("investment", "asset", 358900),
        ("credit", "liability", 20000)]
    assert b["as_of"] == NOW
    p = d["portfolio"]
    assert (p["currency"], p["value_cents"], p["other_cents"]) == ("USD", 368900, 0)
    assert [(h["ticker"], h["value_cents"]) for h in p["holdings"]] == [("VTI", 358900),
                                                                         (None, 10000)]
    assert p["by_type"] == [{"type": "etf", "value_cents": 358900},
                            {"type": "cash", "value_cents": 10000}]
    assert p["as_of"] == "2026-11-27"


def test_empty_database(engine):
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), default_rules())
    assert d["currencies"] == []
    assert d["balances"]["groups"] == [] and d["balances"]["net_worth_cents"] == 0
    assert d["portfolio"]["holdings"] == [] and d["portfolio"]["value_cents"] == 0


def test_hidden_accounts_are_left_out(engine, cipher):
    seed(engine, cipher, [plaid_txn(date=date(2026, 11, 3))])
    with engine.begin() as c:
        repo.set_account_hidden(c, "acc-1", True)
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), default_rules())
        assert queries.account_flows(c, date(2026, 11, 1), date(2026, 11, 30)) == []
    assert d["currencies"] == [] and d["balances"]["groups"] == []
```

Before running, confirm the helper names these tests import actually exist with these signatures: `mintage.spending.default_rules` (if the module names it differently, e.g. `DEFAULT_RULES` or `SpendingRules.default()`, use the real one), and `repo.apply_investments(...)` keyword arguments (read its definition in `src/mintage/store/repo.py` and adapt the call — keep the asserted values). Do not change any asserted number.

`tests/test_insights_api.py` — reuse the `ctx` fixture pattern from `tests/test_admin_api.py` (copy it, registering `register_insights_api` instead of `register_admin_api`):

```python
from datetime import UTC, date, datetime

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from mintage.admin.deps import AdminDeps, make_templates
from mintage.admin.insights_api import register_insights_api
from mintage.admin.sessions import SESSION_COOKIE, SessionStore
from mintage.store import repo
from tests.factories import plaid_account, plaid_txn, seed_item
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor, RecordingSync

NOW = "2026-11-29T01:00:00+00:00"


@pytest.fixture
def ctx(settings, engine, cipher):
    clock = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # noqa: E731
    deps = AdminDeps(settings=settings, engine=engine, sessions=SessionStore(engine, clock),
                     github=FakeGitHub(), gateway=FakeGateway(), sync=RecordingSync(),
                     cipher=cipher, executor=InlineExecutor(), templates=make_templates(),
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
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/test_dashboard.py tests/test_insights_api.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'mintage.dashboard'`.

- [ ] **Step 3: `queries.py` changes.** In `search_transactions`'s select list add `t.c.account_id` and `i.c.institution_name.label("institution")`. Add:

```python
def account_flows(conn: Connection, start: date, end: date) -> list[dict]:
    """Raw money out / in per visible account (no spending rules), non-pending only."""
    out_ = func.sum(case((t.c.amount_cents > 0, t.c.amount_cents), else_=0))
    in_ = func.sum(case((t.c.amount_cents < 0, -t.c.amount_cents), else_=0))
    rows = conn.execute(
        select(t.c.currency, a.c.plaid_account_id, a.c.name, a.c.mask,
               i.c.institution_name, out_.label("out_cents"), in_.label("in_cents"),
               func.count().label("n"))
        .select_from(_JOINED).where(*_base(start, end, (), include_pending=False))
        .group_by(t.c.currency, a.c.plaid_account_id, a.c.name, a.c.mask, i.c.institution_name)
    ).all()
    result = [{"currency": r.currency, "account_id": r.plaid_account_id, "name": r.name,
               "mask": r.mask, "institution": r.institution_name,
               "out_cents": int(r.out_cents), "in_cents": int(r.in_cents), "count": int(r.n)}
              for r in rows]
    result.sort(key=lambda x: (-(x["out_cents"] + x["in_cents"]), x["name"]))
    return result
```

(import `case` from sqlalchemy if not already imported).

- [ ] **Step 4: Create `src/mintage/dashboard.py`:**

```python
"""Aggregates for the admin Overview page. Read-only; no Plaid calls."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import Connection

from mintage.spending import SpendingRules
from mintage.store import queries
from mintage.store.queries import SummaryFilter

ALL = 100_000  # top_n large enough to return every group
ASSET_ORDER = ["depository", "investment", "credit", "loan", "other"]
LIABILITY_TYPES = {"credit", "loan"}


def month_window_start(end: date) -> date:
    months = end.year * 12 + end.month - 1 - 11
    return date(months // 12, months % 12 + 1, 1)


def _months(start: date, end: date) -> list[str]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _by_currency(rows: list[dict]) -> dict:
    return {r["currency"]: r for r in rows}


def _main_currency(currencies: list[str | None]) -> tuple[str, list[str]]:
    counts = Counter(c or "USD" for c in currencies)
    if not counts:
        return "USD", []
    main = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return main, sorted(c for c in counts if c != main)


def _summ(conn, rules, start, end, *, group_by, direction, top_n=ALL):
    return _by_currency(queries.summarize(conn, SummaryFilter(
        start=start, end=end, group_by=group_by, direction=direction, top_n=top_n), rules))


def _currency_sections(conn: Connection, start: date, end: date,
                       rules: SpendingRules) -> list[dict]:
    window = month_window_start(end)
    out_cat = _summ(conn, rules, start, end, group_by="category", direction="out", top_n=8)
    in_cat = _summ(conn, rules, start, end, group_by="category", direction="in", top_n=1)
    merchants = _summ(conn, rules, start, end, group_by="merchant", direction="out", top_n=10)
    out_m = _summ(conn, rules, window, end, group_by="month", direction="out")
    in_m = _summ(conn, rules, window, end, group_by="month", direction="in")
    flows: dict = defaultdict(list)
    for f in queries.account_flows(conn, start, end):
        flows[f.pop("currency")].append(f)
    counts = Counter()
    for cur, fs in flows.items():
        counts[cur] += sum(f["count"] for f in fs)
    currencies = set(out_cat) | set(in_cat) | set(out_m) | set(in_m) | set(flows)

    sections = []
    for cur in currencies:
        oc, ic = out_cat.get(cur), in_cat.get(cur)
        out_cents = oc["total_cents"] if oc else 0
        in_cents = ic["total_cents"] if ic else 0
        om = {g["key"]: g["total_cents"] for g in (out_m.get(cur) or {}).get("groups", [])}
        im = {g["key"]: g["total_cents"] for g in (in_m.get(cur) or {}).get("groups", [])}
        groups = oc["groups"] if oc else []
        sections.append({
            "currency": cur,
            "count": counts.get(cur, 0),
            "cash_flow": {
                "out_cents": out_cents, "in_cents": in_cents, "net_cents": in_cents - out_cents,
                "months": [{"month": m, "out_cents": om.get(m, 0), "in_cents": im.get(m, 0)}
                           for m in _months(window, end)],
            },
            "categories": {"groups": groups,
                           "other_cents": out_cents - sum(g["total_cents"] for g in groups)},
            "merchants": (merchants.get(cur) or {}).get("groups", []),
            "accounts": flows.get(cur, []),
        })
    sections.sort(key=lambda s: (-s["count"], s["currency"] or ""))
    return sections


def _balances(conn: Connection) -> dict:
    accts = [r for r in queries.visible_accounts(conn) if r["balance_current_cents"] is not None]
    main, others = _main_currency([r["currency"] for r in accts])
    accts = [r for r in accts if (r["currency"] or "USD") == main]
    groups: dict[str, list] = defaultdict(list)
    for r in accts:
        t = r["type"] if r["type"] in ASSET_ORDER else "other"
        groups[t].append({"account_id": r["plaid_account_id"], "name": r["name"],
                          "mask": r["mask"], "institution": r["institution_name"],
                          "balance_cents": int(r["balance_current_cents"])})
    out_groups, assets, liabilities = [], 0, 0
    for t in ASSET_ORDER:
        if not groups.get(t):
            continue
        total = sum(x["balance_cents"] for x in groups[t])
        kind = "liability" if t in LIABILITY_TYPES else "asset"
        if kind == "liability":
            liabilities += total
        else:
            assets += total
        out_groups.append({"type": t, "kind": kind, "total_cents": total, "accounts": groups[t]})
    as_of = max((r["balances_as_of"] for r in accts if r["balances_as_of"]), default=None)
    return {"currency": main, "other_currencies": others, "as_of": as_of,
            "assets_cents": assets, "liabilities_cents": liabilities,
            "net_worth_cents": assets - liabilities, "groups": out_groups}


def _portfolio(conn: Connection) -> dict:
    rows = [r for r in queries.holding_rows(conn) if r["value_cents"] is not None]
    main, others = _main_currency([r["currency"] for r in rows])
    rows = [r for r in rows if (r["currency"] or "USD") == main]
    by_sec: dict[str, dict] = {}
    by_type: Counter = Counter()
    for r in rows:
        s = by_sec.setdefault(r["security_id"], {
            "security_id": r["security_id"], "name": r["security_name"] or r["ticker"] or "",
            "ticker": r["ticker"], "value_cents": 0})
        s["value_cents"] += int(r["value_cents"])
        by_type[r["security_type"] or "other"] += int(r["value_cents"])
    ranked = sorted(by_sec.values(), key=lambda s: (-s["value_cents"], s["name"]))
    total = sum(s["value_cents"] for s in ranked)
    top = ranked[:10]
    as_of = max((r["price_as_of"] for r in rows if r["price_as_of"]), default=None)
    return {"currency": main, "other_currencies": others, "as_of": as_of, "value_cents": total,
            "holdings": top, "other_cents": total - sum(s["value_cents"] for s in top),
            "by_type": [{"type": t, "value_cents": v}
                        for t, v in sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0]))]}


def build_dashboard(conn: Connection, start: date, end: date, rules: SpendingRules) -> dict:
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "currencies": _currency_sections(conn, start, end, rules),
        "balances": _balances(conn),
        "portfolio": _portfolio(conn),
    }
```

Notes: `in_cat` is only used for its `total_cents` (top_n=1 keeps the payload small; `total_cents` is computed over all groups). Check `summarize`'s total really sums every group, not only the top_n (it does: `sum(g.total for g in groups)` before slicing). If `price_as_of` comes back as a `date` object rather than a string, convert with `.isoformat()`. If `default_rules` has another name, fix the test import only.

- [ ] **Step 5: Create `src/mintage/admin/insights_api.py`:**

```python
"""Read-only admin JSON for the Overview and Transactions pages. No Plaid calls."""

from __future__ import annotations

from datetime import date, timedelta

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.dashboard import build_dashboard
from mintage.store import queries
from mintage.store import settings as store_settings
from mintage.store.queries import TxnFilter

PAGE_SIZE = 50
MAX_RANGE = timedelta(days=366 * 5)
MAX_OFFSET = 100_000


def parse_period(request: Request) -> tuple[date, date] | JSONResponse:
    try:
        start = date.fromisoformat(request.query_params.get("start", ""))
        end = date.fromisoformat(request.query_params.get("end", ""))
    except ValueError:
        return json_error(400, "Choose a start and end date (YYYY-MM-DD).")
    if start > end:
        return json_error(400, "The start date must be on or before the end date.")
    if end - start > MAX_RANGE:
        return json_error(400, "Choose a period of at most 5 years.")
    return start, end


def register_insights_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/dashboard", methods=["GET"])
    async def dashboard(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        with deps.engine.connect() as conn:
            rules = store_settings.load_rules(conn)
            return JSONResponse(build_dashboard(conn, *period, rules))

    @mcp.custom_route("/admin/api/transactions", methods=["GET"])
    async def transactions(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        qp = request.query_params
        try:
            offset = int(qp.get("offset", "0"))
        except ValueError:
            offset = -1
        if not 0 <= offset <= MAX_OFFSET:
            return json_error(400, "That page of transactions doesn't exist.")
        account_id = qp.get("account_id") or None
        text = (qp.get("q") or "").strip()[:100] or None
        f = TxnFilter(start=period[0], end=period[1],
                      account_ids=(account_id,) if account_id else (),
                      text=text, include_pending=True, limit=PAGE_SIZE, offset=offset)
        with deps.engine.connect() as conn:
            rows, total = queries.search_transactions(conn, f)
        return JSONResponse({"total": total, "rows": [{
            "id": r["plaid_transaction_id"], "date": r["date"],
            "amount_cents": r["amount_cents"], "currency": r["currency"], "name": r["name"],
            "merchant_name": r["merchant_name"], "category_primary": r["category_primary"],
            "category_detailed": r["category_detailed"], "pending": bool(r["pending"]),
            "account_id": r["account_id"], "account_name": r["account_name"],
            "account_mask": r["account_mask"], "institution": r["institution"],
        } for r in rows]})
```

Check `json_error`'s signature in `src/mintage/admin/deps.py` (it is `json_error(status, code)` returning `{"error": code}`); and that the `TxnFilter` text search (`_keyword`) matches name or merchant case-insensitively.

- [ ] **Step 6: Register in `src/mintage/app.py`:** import `register_insights_api` and call `register_insights_api(mcp, deps)` right after `register_settings_api(mcp, deps)` (it must stay before `register_spa`).

- [ ] **Step 7: Run tests**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check src tests`
Expected: all PASS (including `test_only_dialect_module_imports_sqlalchemy_dialects`).

- [ ] **Step 8: Commit**

```bash
git add src/mintage/dashboard.py src/mintage/admin/insights_api.py src/mintage/store/queries.py src/mintage/app.py tests/test_dashboard.py tests/test_insights_api.py
git commit -m "feat: read-only dashboard and transactions admin API"
```

---

### Task 3: Web plumbing and the Transactions page

**Files:**
- Create: `web/src/lib/period.ts`, `web/src/lib/period.test.ts`
- Modify: `web/src/lib/types.ts`, `web/src/lib/api.ts`, `web/src/lib/format.ts`, `web/src/lib/format.test.ts`
- Create: `web/src/pages/TransactionsPage.tsx`, `web/src/pages/TransactionsPage.test.tsx`
- Modify: `web/src/App.tsx` (route `transactions`), `web/src/components/Layout.tsx` (nav link)

**Interfaces:**
- Consumes: `GET /admin/api/transactions` (Task 2), `useOverview()` for the account list (`Overview.accounts`, `hidden` ones excluded).
- Produces (used by Task 4):
  - `period.ts`: `export type PeriodKey = "month" | "3m" | "12m" | "ytd"`; `export const PERIODS: { key: PeriodKey; label: string }[]` with labels `This month`, `Last 3 months`, `Last 12 months`, `Year to date` in that order; `export const DEFAULT_PERIOD: PeriodKey = "3m"`; `export function periodRange(key: PeriodKey, today?: Date): { start: string; end: string }` (local dates, `YYYY-MM-DD`; `month` = 1st of this month; `3m` = 1st of the month 2 months back; `12m` = 1st of the month 11 months back; `ytd` = Jan 1; `end` = today); `export function isPeriodKey(v: string | null): v is PeriodKey`.
  - `format.ts`: `export function money(cents: number, currency?: string | null): string` — `Intl.NumberFormat("en-US", {style: "currency", currency: currency ?? "USD"})` of `cents / 100`, falling back to `USD` formatting with the code appended if the currency code is invalid; `export function signedMoney(cents: number, currency?: string | null): string` — `+$1.00` / `−$1.00` (U+2212 minus) / `$0.00`.
  - `types.ts`: `TxnRow`, `TxnPage`, `Dashboard` (+ nested) interfaces matching the Task 2 JSON exactly.
  - `api.ts`: `api.transactions(p: { start: string; end: string; account_id?: string; q?: string; offset?: number }): Promise<TxnPage>` and `api.dashboard(p: { start: string; end: string }): Promise<Dashboard>`, building the query string with `URLSearchParams` (omit empty values).
  - `web/src/components/PeriodPicker.tsx`: `PeriodPicker({ value, onChange }: { value: PeriodKey; onChange: (k: PeriodKey) => void })` — a segmented control (radiogroup semantics, keyboard accessible, fits 390px; may wrap to 2×2).

Page requirements (from the spec, binding):
- Route `/admin/transactions`; sidebar link "Transactions" (icon `Receipt` from lucide-react), placed after the inert Dashboards slot for now (Task 4 rebuilds the navigation).
- Filters live in the URL query: `account` (account id, empty = all), `period` (`PeriodKey`, default `3m`), `q` (search). Use `useSearchParams` from `react-router`. Search input is debounced ~300ms before it updates the URL.
- Account picker: native `<select>` styled like the existing inputs, with "All accounts" first, then `<optgroup label={institution}>` per bank containing `{name} ••{mask}`; hidden accounts are not offered.
- Data: `useInfiniteQuery` keyed by `["transactions", start, end, account, q]`, page size 50, next offset = loaded rows count while `< total`. "Load more" button shows the remaining count ("Load 50 more" / "Load 11 more").
- Row, newest first: date (short, e.g. "Nov 28"); description = `merchant_name ?? name`, with `name` shown underneath in muted text when both exist and differ; category = `humanize(category_primary)` (blank when null); account (`account_name ••mask`) only when "All accounts" is selected; amount right-aligned in tabular figures: money in (negative `amount_cents`) shown with `signedMoney(-amount_cents)` in `--treasury`, money out as `signedMoney(-amount_cents)` in ink. Pending rows: a "Pending" badge and muted amount. Phone layout: each row stacks (description + amount on line 1, date · category · account on line 2).
- A one-line summary above the list: "{total} transactions" for the period/filters.
- Empty states: no banks linked → text + link to Banks; no transactions in period → "No transactions in this period."; search with no matches → "Nothing matches “{q}”." plus a "Clear search" button.
- Loading and error states via the existing `LoadState` component.

- [ ] **Step 1: Write failing unit tests** — `web/src/lib/period.test.ts`:

```ts
import { describe, expect, it } from "vitest";
import { isPeriodKey, periodRange } from "./period";

const today = new Date(2026, 10, 30); // Nov 30 2026, local

describe("periodRange", () => {
  it("aligns every period to the first of a month", () => {
    expect(periodRange("month", today)).toEqual({ start: "2026-11-01", end: "2026-11-30" });
    expect(periodRange("3m", today)).toEqual({ start: "2026-09-01", end: "2026-11-30" });
    expect(periodRange("12m", today)).toEqual({ start: "2025-12-01", end: "2026-11-30" });
    expect(periodRange("ytd", today)).toEqual({ start: "2026-01-01", end: "2026-11-30" });
  });
  it("crosses year boundaries", () => {
    expect(periodRange("3m", new Date(2026, 0, 5))).toEqual({ start: "2025-11-01", end: "2026-01-05" });
  });
  it("validates keys", () => {
    expect(isPeriodKey("12m")).toBe(true);
    expect(isPeriodKey("week")).toBe(false);
    expect(isPeriodKey(null)).toBe(false);
  });
});
```

Append to `web/src/lib/format.test.ts`:

```ts
import { money, signedMoney } from "./format";

describe("money", () => {
  it("formats cents", () => {
    expect(money(123456)).toBe("$1,234.56");
    expect(money(-500, "USD")).toBe("-$5.00");
    expect(money(1000, "CAD")).toBe("CA$10.00");
  });
  it("signs amounts", () => {
    expect(signedMoney(100)).toBe("+$1.00");
    expect(signedMoney(-100)).toBe("−$1.00");
    expect(signedMoney(0)).toBe("$0.00");
  });
});
```

(Merge imports with the file's existing ones.)

`web/src/pages/TransactionsPage.test.tsx` — render inside `QueryClientProvider` + `MemoryRouter` (`initialEntries={["/transactions"]}`), mock `api.overview` (one bank "Chase", accounts `acc-1` Checking ••0001 visible and `acc-h` hidden) and `api.transactions`. Cases:
1. Renders rows: a pending row shows "Pending"; a money-in row shows "+$1,000.00"; a money-out row shows "−$42.10"; the description shows merchant with the raw name underneath.
2. The account picker lists "Checking ••0001" and not the hidden account.
3. With `total: 61` and 50 rows, "Load 11 more" appears; clicking it calls `api.transactions` with `offset: 50`.
4. With `total: 0` and `q` in the URL (`/transactions?q=zzz`), shows `Nothing matches “zzz”.`

- [ ] **Step 2: Run** `cd web && npm test` — Expected: FAIL (modules missing).

- [ ] **Step 3: Implement** `period.ts`, `format.ts` additions, `types.ts`, `api.ts`, `PeriodPicker.tsx`, `TransactionsPage.tsx`; add the route `<Route path="transactions" element={<TransactionsPage />} />` in `App.tsx`; add a plain nav link in `Layout.tsx` (keep everything else as is — Task 4 rebuilds the navigation). The phone tab strip is `grid-cols-5`; make it `grid-cols-6` for now. Use the `frontend-design:frontend-design` skill for the page's visual design within the Global Constraints.

- [ ] **Step 4: Run** `cd web && npm test && npm run build` — Expected: PASS, build succeeds.

- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(web): bank-style Transactions page with account, period and search filters"
```

---

### Task 4: Overview page, charts and navigation

**Files:**
- Modify: `web/package.json`, `web/package-lock.json` (add `recharts@^3`)
- Create: `web/src/pages/OverviewPage.tsx`, `web/src/pages/OverviewPage.test.tsx`, `web/src/components/SettingsLayout.tsx`, `web/src/components/Layout.test.tsx`
- Create (optional, if it keeps the page file focused): `web/src/components/overview/*.tsx` — one component per panel
- Modify: `web/src/App.tsx`, `web/src/components/Layout.tsx`

**Interfaces:**
- Consumes: `api.dashboard`, `Dashboard` types, `PeriodPicker`, `periodRange`, `DEFAULT_PERIOD`, `money`, `signedMoney`, `humanize`, `useOverview` (Task 3).
- Produces: routes (owner's direction — the Overview is the landing page and the admin pages move under Settings):
  - `/admin/` (index) → `<Navigate replace to="/dashboard">`; Overview at `/admin/dashboard`.
  - `/admin/transactions` (from Task 3).
  - Settings: `/admin/settings/banks` (BanksPage), `/admin/settings/accounts` (AccountsPage), `/admin/settings/history` (HistoryPage), `/admin/settings/rules` (SettingsPage, the spending rules); `/admin/settings` → redirect to `/admin/settings/banks`.

Requirements (binding, from the spec):
- Install: `cd web && npm install recharts@^3` (registry.npmjs.org; confirm `package-lock.json` resolved URLs stay on `registry.npmjs.org`). Use Recharts components directly, or add shadcn's `chart.tsx` wrapper by hand under `web/src/components/ui/` if it simplifies theming; colours come from the CSS variables, never hard-coded hex.
- Navigation (`Layout.tsx`, rebuilt): remove the inert "Dashboards / Coming later" item.
  - Desktop sidebar: **Overview** (icon `ChartArea`), **Transactions** (`Receipt`), then a small "Settings" heading (not a link, sentence case) with **Banks**, **Accounts**, **Sync history**, **Spending rules** under it (existing icons). Log out stays pinned at the bottom.
  - Phone (< md): a three-tab strip — Overview, Transactions, Settings (icon `Settings` from lucide); the Settings tab is active on any `/settings/*` route. Settings pages render a compact sub-menu of the four pages (horizontal, scrollable if needed) above their content, visible on phones only (desktop already shows them in the sidebar). Put the sub-menu in a `SettingsLayout` route element wrapping the four settings routes.
- Update every internal link and `navigate()` that pointed at the old routes (`/`, `/accounts`, `/history`, `/settings`) — grep `to="/`, `to={"/`, `navigate(` and `href="/admin` across `web/src` and `src/mintage/admin/templates` (server-rendered login/message pages may link to `/admin`; `/admin` itself stays valid).
- Old bookmarks: add redirects `/accounts` → `/settings/accounts`, `/history` → `/settings/history`; `/settings` already redirects to Banks.
- Existing page tests must keep passing (update their router setup only if a test depends on a route path).
- Page header "Overview" with the `PeriodPicker` (period kept in the URL as `?period=`, default `3m`); one `useQuery` keyed `["dashboard", start, end]`.
- Currency: show `currencies[0]`; if `currencies.length > 1`, one muted line: "Amounts in {others joined with ", "} aren't included." Same note for `balances.other_currencies` / `portfolio.other_currencies` inside their panels.
- Panels, in this order, each with its own empty state and none blocking the others:
  1. **Cash flow** — three figures (Money out, Money in, Net; net uses `signedMoney`) in `font-display`; below, a grouped bar chart of the 12 `months` (in = `--chart-1`/treasury, out = `--chart-3`/copper), month labels like "Dec", tooltip with both values formatted by `money`. Caption: "Last 12 months".
  2. **Spending breakdown** — horizontal bars of `categories.groups` + an "Everything else" bar when `other_cents > 0` (labels via `humanize`); next to it (stacked on phones) the top merchants list: name, count ("3 transactions"), amount.
  3. **Transactions by account** — one row per account: "{name} ••{mask}" linking to `/transactions?account={id}&period={period}`, institution in muted text, money out, money in, count. Caption: "Everything in and out, including transfers".
  4. **Balances now** — "What you have", "What you owe", "Net worth" figures; groups by type (labels: Cash = depository, Investments, Credit cards = credit, Loans, Other) with their accounts (name links to Transactions filtered to that account, institution, balance). "As of {relativeTime(as_of)}".
  5. **Portfolio** — total value; top holdings as horizontal bars (label `ticker ?? name`) + "Everything else"; split by type (labels via `humanize`, e.g. "Mutual fund") as a single stacked bar or small list with percentages. "Prices as of {date}". Empty: "No investment accounts linked."
- Empty dashboard (no banks, i.e. `useOverview().items.length === 0`): a single message linking to `/settings/banks` instead of five empty panels.
- Charts: no animation on first render when `prefers-reduced-motion: reduce`; accessible names (`role="img"` + `aria-label` summarising the chart, e.g. "Money in and out for the last 12 months").
- `OverviewPage.test.tsx`: mock `api.dashboard`/`api.overview` with a fixture covering all panels; assert the three cash-flow figures, a category label ("Food and drink"), a merchant, an account link with `href` containing `account=acc-1`, the net-worth figure, a holding ticker, and the other-currency note. Recharts needs a measured container: in tests mock `ResizeObserver` (add to the vitest setup file if not present) or render charts only when the container has width — assertions must not depend on SVG internals. Second case: empty dashboard shows the link to Banks (`href` ends with `/settings/banks`). Add a `Layout` test (new `web/src/components/Layout.test.tsx`): the sidebar shows Overview, Transactions, a "Settings" heading and the four settings links with the new hrefs, and no "Coming later" text.
- Use the `frontend-design:frontend-design` skill: the Overview is the most visible page; spend the design effort on the cash-flow figures and chart; keep the other panels quiet and consistent with Banks/Accounts.

- [ ] **Step 1: Write the failing test** `web/src/pages/OverviewPage.test.tsx` per the bullet above.
- [ ] **Step 2: Run** `cd web && npm test` — Expected: FAIL.
- [ ] **Step 3: Implement** the page, panels, routes and navigation.
- [ ] **Step 4: Run** `cd web && npm test && npm run build && cd .. && .venv/bin/pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** (the controller checks the visual result on the deployed page)

```bash
git add web
git commit -m "feat(web): Overview dashboard with cash flow, spending, accounts, balances and portfolio"
```

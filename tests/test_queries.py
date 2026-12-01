from datetime import date

import pytest

from mintage.spending import SpendingRules
from mintage.store import queries, repo
from mintage.store.queries import SummaryFilter, TxnFilter
from tests.factories import plaid_account, plaid_txn, seed_item

NOW = "2026-11-29T01:00:00+00:00"
NOV = (date(2026, 11, 1), date(2026, 11, 30))
ACCOUNTS = [plaid_account(),
            plaid_account(account_id="acc-cad", name="CAD Card", mask="0002"),
            plaid_account(account_id="acc-hidden", name="Hidden", mask="0003")]


def cat(primary, detailed):
    return {"personal_finance_category": {"primary": primary, "detailed": detailed}}


def add(engine, item_id, txns, cursor):
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, cursor=cursor, now=NOW, modified=[], removed=[],
                        added=txns, accounts=ACCOUNTS)


@pytest.fixture
def seeded(engine, cipher):
    item_id = seed_item(engine, cipher)
    add(engine, item_id, [
        plaid_txn(transaction_id="g1", amount=42.10, date=date(2026, 11, 20)),
        plaid_txn(transaction_id="g2", amount=10.00, date=date(2026, 11, 21), name="WFM 2"),
        plaid_txn(transaction_id="pay", amount=-2500.00, merchant_name=None, name="ACME PAYROLL",
                  **cat("INCOME", "INCOME_WAGES")),
        plaid_txn(transaction_id="cc", amount=300.00, merchant_name=None, name="CARD PAYMENT",
                  **cat("LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")),
        plaid_txn(transaction_id="pend", amount=5.00, pending=True, merchant_name="Cafe",
                  **cat("FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE")),
        plaid_txn(transaction_id="oct", amount=99.00, date=date(2026, 10, 15)),
        plaid_txn(transaction_id="cad", account_id="acc-cad", amount=20.00,
                  iso_currency_code="CAD"),
        plaid_txn(transaction_id="hid", account_id="acc-hidden", amount=1000.00),
    ], "c1")
    with engine.begin() as c:
        repo.set_account_hidden(c, "acc-hidden", True)
    return item_id


@pytest.fixture
def rich(engine, seeded):
    """Adds the cases the spending rules exist for."""
    add(engine, seeded, [
        plaid_txn(transaction_id="mort", amount=1500.00, merchant_name=None,
                  name="ROCKET MORTGAGE PMT",
                  **cat("LOAN_PAYMENTS", "LOAN_PAYMENTS_MORTGAGE_PAYMENT")),
        plaid_txn(transaction_id="refund", amount=-10.00, name="WFM REFUND"),
        plaid_txn(transaction_id="zfriend", amount=60.00, merchant_name=None,
                  name="ZELLE TO JOHN FRIEND",
                  **cat("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")),
        plaid_txn(transaction_id="zself", amount=500.00, merchant_name=None,
                  name="ZELLE TO NAVED SELF",
                  **cat("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")),
    ], "c2")
    return seeded


def ids(rows):
    return [r["plaid_transaction_id"] for r in rows]


def usd(result):
    return next(r for r in result if r["currency"] == "USD")


def summary(engine, rules=None, **kw):
    with engine.connect() as c:
        return queries.summarize(c, SummaryFilter(*NOV, **kw), rules or SpendingRules())


# ---- search ---------------------------------------------------------------

def test_search_defaults_exclude_hidden_and_order_desc(engine, seeded):
    with engine.connect() as c:
        rows, total = queries.search_transactions(c, TxnFilter(*NOV))
    assert "hid" not in ids(rows) and "oct" not in ids(rows)
    assert total == len(rows) == 6
    assert rows[0]["date"] >= rows[-1]["date"]
    assert rows[0]["account_name"] in {"Checking", "CAD Card"}


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"text": "payroll"}, {"pay"}),
        ({"merchant": "whole"}, {"g1", "g2", "cad"}),
        ({"category": "food_and_drink"}, {"g1", "g2", "pend", "cad"}),
        ({"category": "COFFEE"}, {"pend"}),
        ({"direction": "in"}, {"pay"}),
        ({"min_cents": 4000, "max_cents": 50000}, {"g1", "cc"}),
        ({"include_pending": False, "merchant": "cafe"}, set()),
        ({"account_ids": ("acc-cad",)}, {"cad"}),
    ],
)
def test_search_filters(engine, seeded, kwargs, expected):
    with engine.connect() as c:
        rows, total = queries.search_transactions(c, TxnFilter(*NOV, **kwargs))
    assert set(ids(rows)) == expected
    assert total == len(expected)


def test_search_like_wildcards_are_escaped(engine, seeded):
    with engine.connect() as c:
        rows, _ = queries.search_transactions(c, TxnFilter(*NOV, text="%"))
    assert rows == []


def test_search_pagination(engine, seeded):
    with engine.connect() as c:
        page1, total = queries.search_transactions(c, TxnFilter(*NOV, limit=4))
        page2, _ = queries.search_transactions(c, TxnFilter(*NOV, limit=4, offset=4))
    assert total == 6 and len(page1) == 4 and len(page2) == 2
    assert not set(ids(page1)) & set(ids(page2))


# ---- summary: default rules ------------------------------------------------

def test_default_rules_count_mortgage_but_not_transfers_or_card_payments(engine, rich):
    r = usd(summary(engine))
    # g1 + g2 + mortgage; cc, zelles excluded; refund not netted; pending excluded
    assert r["total_cents"] == 155210 and r["count"] == 3
    assert r["groups"] == [{"key": "LOAN_PAYMENTS", "total_cents": 150000, "count": 1},
                           {"key": "FOOD_AND_DRINK", "total_cents": 5210, "count": 2}]
    assert usd(summary(engine))["truncated"] is False
    cad = next(x for x in summary(engine) if x["currency"] == "CAD")
    assert cad["total_cents"] == 2000


def test_net_refunds(engine, rich):
    r = usd(summary(engine, SpendingRules(net_refunds=True)))
    assert r["total_cents"] == 154210
    food = next(g for g in r["groups"] if g["key"] == "FOOD_AND_DRINK")
    assert food == {"key": "FOOD_AND_DRINK", "total_cents": 4210, "count": 3}


def test_category_overrides(engine, rich):
    rules = SpendingRules(spending={"LOAN_PAYMENTS_MORTGAGE_PAYMENT": False,
                                    "TRANSFER_OUT_ACCOUNT_TRANSFER": True})
    assert usd(summary(engine, rules))["total_cents"] == 5210 + 6000 + 50000


def test_never_count_keyword_handles_null_merchant(engine, rich):
    # "whole" matches merchant "Whole Foods"; mortgage has merchant NULL and must still count
    assert usd(summary(engine, SpendingRules(never_count=("whole",))))["total_cents"] == 150000


def test_always_count_and_never_wins(engine, rich):
    always = SpendingRules(always_count=("zelle to john",))
    assert usd(summary(engine, always))["total_cents"] == 155210 + 6000
    both = SpendingRules(always_count=("zelle",), never_count=("naved self",))
    assert usd(summary(engine, both))["total_cents"] == 155210 + 6000


def test_income_direction(engine, rich):
    r = usd(summary(engine, direction="in"))
    assert r["total_cents"] == 250000
    assert r["groups"] == [{"key": "INCOME", "total_cents": 250000, "count": 1}]


def test_apply_rules_false_counts_everything_out(engine, rich):
    r = usd(summary(engine, apply_rules=False))
    assert r["total_cents"] == 4210 + 1000 + 30000 + 150000 + 6000 + 50000


def test_group_by_merchant_month_and_top_n(engine, seeded):
    with engine.connect() as c:
        merch = queries.summarize(c, SummaryFilter(*NOV, group_by="merchant", apply_rules=False),
                                  SpendingRules())
        top = queries.summarize(c, SummaryFilter(date(2026, 10, 1), NOV[1], group_by="month",
                                                 top_n=1), SpendingRules())
    assert usd(merch)["groups"][0] == {"key": "CARD PAYMENT", "total_cents": 30000, "count": 1}
    t = usd(top)
    assert t["groups"] == [{"key": "2026-10", "total_cents": 9900, "count": 1}]
    assert t["truncated"] is True and t["total_cents"] == 9900 + 5210


# ---- catalog / accounts / health -------------------------------------------

def test_category_catalog(engine, rich):
    with engine.connect() as c:
        cats = {row["detailed"]: row for row in queries.category_catalog(c)}
    assert cats["TRANSFER_OUT_ACCOUNT_TRANSFER"]["count"] == 2
    assert cats["TRANSFER_OUT_ACCOUNT_TRANSFER"]["primary"] == "TRANSFER_OUT"
    assert cats["LOAN_PAYMENTS_MORTGAGE_PAYMENT"]["example"] == "ROCKET MORTGAGE PMT"
    assert "INCOME_WAGES" in cats


def test_visible_accounts_and_item_health(engine, seeded):
    with engine.connect() as c:
        accts = queries.visible_accounts(c)
        health = queries.item_health(c)
    assert {a["plaid_account_id"] for a in accts} == {"acc-1", "acc-cad"}
    assert accts[0]["institution_name"] == "Test Bank"
    assert health == [queries.ItemHealth(item_id=seeded, institution="Test Bank", status="ok",
                                         error_code=None, last_success_at=NOW, account_count=3)]


def test_item_health_for_tools_ignores_hidden_accounts(engine, cipher, seeded):
    fresh = seed_item(engine, cipher, plaid_item_id="item-2", institution_name="New Bank")
    with engine.connect() as c:
        visible = queries.item_health(c, visible_only=True)
    # acc-hidden isn't counted; a just-linked bank with no accounts yet is still reported
    assert [(h.item_id, h.account_count) for h in visible] == [(seeded, 2), (fresh, 0)]

    with engine.begin() as c:
        for acct in ("acc-1", "acc-cad"):
            repo.set_account_hidden(c, acct, True)
    with engine.connect() as c:
        assert [h.item_id for h in queries.item_health(c, visible_only=True)] == [fresh]
        # the admin view still shows every bank and every account
        assert [(h.item_id, h.account_count) for h in queries.item_health(c)] == [
            (seeded, 3), (fresh, 0)]


# ---- exact filters (insights) -------------------------------------------------

def test_exact_merchant_and_category_filters(engine, seeded):
    with engine.connect() as c:
        def search(**kw):
            return ids(queries.search_transactions(c, TxnFilter(*NOV, **kw))[0])
        assert search(merchant_exact="Whole Foods") == ["g2", "cad", "g1"]
        assert search(merchant_exact="whole foods") == []
        assert search(merchant_exact="Whole") == []
        assert search(merchant_exact="ACME PAYROLL") == ["pay"]  # falls back to the name
        assert search(category_exact="INCOME") == ["pay"]
        assert search(category_exact="income") == []
        assert search(category_exact="INCOME_WAGES") == []


def test_summary_category_filter_and_detailed_groups(engine, rich):
    out = usd(summary(engine, group_by="detailed", category_exact="FOOD_AND_DRINK",
                      apply_rules=False))
    assert [(g["key"], g["total_cents"]) for g in out["groups"]] == [
        ("FOOD_AND_DRINK_GROCERIES", 5210)]
    assert usd(summary(engine, group_by="month", category_exact="LOAN_PAYMENTS"))[
        "total_cents"] == 150_000  # the card payment is not spending by default

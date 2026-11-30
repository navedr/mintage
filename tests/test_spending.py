import pytest

from mintage.spending import (
    MAX_KEYWORD_LEN,
    MAX_KEYWORDS,
    RulesError,
    SpendingRules,
    build_rules,
    rules_from_json,
    rules_to_json,
)


@pytest.mark.parametrize(
    ("primary", "detailed", "spending", "income"),
    [
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", True, False),
        ("LOAN_PAYMENTS", "LOAN_PAYMENTS_MORTGAGE_PAYMENT", True, False),
        ("LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", False, False),
        ("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER", False, False),
        ("TRANSFER_OUT", "TRANSFER_OUT_WITHDRAWAL", False, False),
        ("TRANSFER_IN", "TRANSFER_IN_DEPOSIT", False, False),
        ("INCOME", "INCOME_WAGES", False, True),
        (None, None, True, False),
    ],
)
def test_defaults(primary, detailed, spending, income):
    r = SpendingRules()
    assert r.counts_as_spending(primary, detailed) is spending
    assert r.counts_as_income(primary, detailed) is income


def test_overrides_win_over_defaults():
    r = SpendingRules(spending={"TRANSFER_OUT_WITHDRAWAL": True,
                                "LOAN_PAYMENTS_MORTGAGE_PAYMENT": False},
                      income={"TRANSFER_IN_DEPOSIT": True})
    assert r.counts_as_spending("TRANSFER_OUT", "TRANSFER_OUT_WITHDRAWAL") is True
    assert r.counts_as_spending("LOAN_PAYMENTS", "LOAN_PAYMENTS_MORTGAGE_PAYMENT") is False
    assert r.counts_as_income("TRANSFER_IN", "TRANSFER_IN_DEPOSIT") is True


def test_build_rules_normalizes_keywords():
    r = build_rules(spending={}, income={}, net_refunds=True,
                    never_count=["  Zelle to Me ", "", "zelle TO me", "SAVINGS"],
                    always_count=("Venmo",))
    assert r.never_count == ("Zelle to Me", "SAVINGS")
    assert r.always_count == ("Venmo",)
    assert r.net_refunds is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"spending": {"food_and_drink": True}},
        {"spending": {"FOOD; DROP": True}},
        {"spending": {"FOO\n": True}},
        {"income": {"INCOME_WAGES": "yes"}},
        {"never_count": ["x" * (MAX_KEYWORD_LEN + 1)]},
        {"always_count": [f"k{i}" for i in range(MAX_KEYWORDS + 1)]},
    ],
)
def test_build_rules_rejects_invalid(kwargs):
    args = {"spending": {}, "income": {}, "net_refunds": False, "never_count": (),
            "always_count": ()}
    args.update(kwargs)
    with pytest.raises(RulesError):
        build_rules(**args)


def test_json_round_trip():
    r = build_rules(spending={"TRANSFER_OUT_WITHDRAWAL": True}, income={}, net_refunds=True,
                    never_count=["SAVINGS"], always_count=["VENMO"])
    assert rules_from_json(rules_to_json(r)) == r


@pytest.mark.parametrize("text", ["not json", "[]", '{"spending": {"bad": 1}}'])
def test_from_json_rejects_garbage(text):
    with pytest.raises(RulesError):
        rules_from_json(text)


def test_describe_is_plain_data():
    d = build_rules(spending={"TRANSFER_OUT_WITHDRAWAL": True}, income={}, net_refunds=True,
                    never_count=["SAVINGS"], always_count=[]).describe()
    assert d["net_refunds"] is True
    assert d["never_count"] == ["SAVINGS"]
    assert d["spending_overrides"] == {"TRANSFER_OUT_WITHDRAWAL": True}
    assert "TRANSFER_OUT" in d["defaults"]

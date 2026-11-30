"""Builders for Plaid-shaped dicts (what PlaidGateway returns via .to_dict())."""

from datetime import date

from mintage.store import repo


def plaid_account(**o) -> dict:
    base = {
        "account_id": "acc-1",
        "name": "Checking",
        "official_name": "Gold Checking",
        "mask": "0001",
        "type": "depository",
        "subtype": "checking",
        "balances": {
            "current": 1200.50,
            "available": 1100.00,
            "limit": None,
            "iso_currency_code": "USD",
            "unofficial_currency_code": None,
        },
    }
    base.update(o)
    return base


def plaid_txn(**o) -> dict:
    base = {
        "transaction_id": "txn-1",
        "account_id": "acc-1",
        "date": date(2026, 11, 20),
        "authorized_date": date(2026, 11, 19),
        "amount": 42.10,
        "iso_currency_code": "USD",
        "unofficial_currency_code": None,
        "name": "WHOLEFDS #123",
        "merchant_name": "Whole Foods",
        "personal_finance_category": {
            "primary": "FOOD_AND_DRINK",
            "detailed": "FOOD_AND_DRINK_GROCERIES",
        },
        "pending": False,
        "pending_transaction_id": None,
        "payment_channel": "in store",
    }
    base.update(o)
    return base


def seed_item(engine, cipher, *, plaid_item_id="item-1", institution_name="Test Bank",
              token="access-sandbox-1") -> int:  # noqa: S107 - test token, not a secret
    with engine.begin() as conn:
        return repo.create_item(
            conn,
            plaid_item_id=plaid_item_id,
            institution_id="ins_1",
            institution_name=institution_name,
            access_token_enc=cipher.encrypt(token),
            now="2026-11-29T00:00:00+00:00",
        )


def plaid_security(**o) -> dict:
    base = {"security_id": "sec-vti", "name": "Vanguard Total Stock Market ETF",
            "ticker_symbol": "VTI", "type": "etf", "subtype": "etf", "is_cash_equivalent": False,
            "close_price": 287.12, "close_price_as_of": date(2026, 11, 27),
            "iso_currency_code": "USD", "unofficial_currency_code": None}
    base.update(o)
    return base


def plaid_holding(**o) -> dict:
    base = {"account_id": "acc-inv", "security_id": "sec-vti", "quantity": 12.5,
            "institution_price": 287.12, "institution_price_as_of": date(2026, 11, 27),
            "institution_value": 3589.0, "cost_basis": 3000.0,
            "iso_currency_code": "USD", "unofficial_currency_code": None}
    base.update(o)
    return base


def plaid_inv_txn(**o) -> dict:
    base = {"investment_transaction_id": "inv-1", "account_id": "acc-inv",
            "security_id": "sec-vti", "date": date(2026, 11, 10), "name": "BUY VTI",
            "type": "buy", "subtype": "buy", "quantity": 2.0, "price": 280.5,
            "amount": 561.0, "fees": 0.0, "iso_currency_code": "USD",
            "unofficial_currency_code": None, "cancel_transaction_id": None}
    base.update(o)
    return base


def inv_account(**o) -> dict:
    return plaid_account(**{"account_id": "acc-inv", "name": "Brokerage", "mask": "7777",
                            "type": "investment", "subtype": "brokerage", **o})

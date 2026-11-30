import json
import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from mintage.clock import iso, parse_iso, utcnow
from mintage.crypto import TokenCipher
from mintage.logging_setup import JsonFormatter
from mintage.money import format_cents, format_signed, parse_amount, to_cents


@pytest.mark.parametrize(
    ("value", "cents"),
    [
        (12.34, 1234),
        (-0.5, -50),
        (0.005, 0),
        (0.015, 2),
        ("19.999", 2000),
        (Decimal("1"), 100),
        (None, None),
    ],
)
def test_to_cents(value, cents):
    assert to_cents(value) == cents


@pytest.mark.parametrize(
    ("cents", "text"), [(4210, "42.10"), (-4210, "-42.10"), (5, "0.05"), (0, "0.00")]
)
def test_format_cents(cents, text):
    assert format_cents(cents) == text


@pytest.mark.parametrize(("cents", "text"), [(250000, "+2500.00"), (-4210, "-42.10"), (0, "0.00")])
def test_format_signed(cents, text):
    assert format_signed(cents) == text


def test_parse_amount():
    assert parse_amount("42.1") == 4210
    assert parse_amount(7) == 700
    with pytest.raises(ValueError):
        parse_amount("-1")
    with pytest.raises(ValueError):
        parse_amount("abc")


def test_clock_round_trip():
    now = utcnow()
    assert now.tzinfo is not None
    text = iso(datetime(2026, 11, 29, 12, 0, 5, 999, tzinfo=UTC))
    assert text == "2026-11-29T12:00:05+00:00"
    assert parse_iso(text) == datetime(2026, 11, 29, 12, 0, 5, tzinfo=UTC)


def test_token_cipher_round_trip(settings):
    c = TokenCipher(settings.token_encryption_key)
    enc = c.encrypt("access-sandbox-123")
    assert "access-sandbox-123" not in enc
    assert c.decrypt(enc) == "access-sandbox-123"


def test_json_formatter_whitelists_extras():
    record = logging.LogRecord("mintage", logging.INFO, __file__, 1, "sync done", None, None)
    record.item_id = 3
    record.access_token = "secret"  # not whitelisted, must not appear
    out = json.loads(JsonFormatter().format(record))
    assert out["msg"] == "sync done"
    assert out["item_id"] == 3
    assert "access_token" not in out


@pytest.mark.parametrize(("value", "text"), [(1.50, "1.5"), (10, "10"), (0.00000001, "0.00000001"),
                                             ("12.500", "12.5"), (None, None), (-3.25, "-3.25")])
def test_to_decimal_str(value, text):
    from mintage.money import to_decimal_str
    assert to_decimal_str(value) == text

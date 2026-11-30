"""Money is integer cents internally; decimal strings at the edges."""

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

_CENT = Decimal("0.01")


def to_cents(value: float | int | str | Decimal | None) -> int | None:
    if value is None:
        return None
    quantized = Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_EVEN)
    return int(quantized * 100)


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole}.{frac:02d}"


def format_signed(cents: int) -> str:
    return ("+" if cents > 0 else "") + format_cents(cents)


def parse_amount(value: float | int | str) -> int:
    try:
        cents = to_cents(value)
    except InvalidOperation:
        raise ValueError(f"not a valid amount: {value!r}") from None
    if cents is None or cents < 0:
        raise ValueError("amount must be a non-negative number")
    return cents


def to_decimal_str(value) -> str | None:
    """Exact decimal text: no exponent, trailing zeros trimmed."""
    if value is None:
        return None
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text

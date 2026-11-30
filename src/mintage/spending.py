"""User-configurable rules for what counts as spending and income. Pure logic, no I/O."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

CATEGORY_RE = re.compile(r"^[A-Z0-9_]{1,100}$")
MAX_KEYWORDS = 50
MAX_KEYWORD_LEN = 100
NOT_SPENDING_PRIMARY = frozenset({"TRANSFER_IN", "TRANSFER_OUT", "INCOME"})
NOT_SPENDING_DETAILED = frozenset({"LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"})
INCOME_PRIMARY = frozenset({"INCOME"})
DEFAULTS_TEXT = (
    "Not spending by default: TRANSFER_IN_*, TRANSFER_OUT_*, INCOME_*, "
    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT. Income by default: INCOME_*."
)


class RulesError(ValueError):
    pass


@dataclass(frozen=True)
class SpendingRules:
    spending: dict[str, bool] = field(default_factory=dict)
    income: dict[str, bool] = field(default_factory=dict)
    net_refunds: bool = False
    never_count: tuple[str, ...] = ()
    always_count: tuple[str, ...] = ()

    @staticmethod
    def default_spending(primary: str | None, detailed: str | None) -> bool:
        return primary not in NOT_SPENDING_PRIMARY and detailed not in NOT_SPENDING_DETAILED

    @staticmethod
    def default_income(primary: str | None, detailed: str | None) -> bool:
        return primary in INCOME_PRIMARY

    def counts_as_spending(self, primary: str | None, detailed: str | None) -> bool:
        if detailed is not None and detailed in self.spending:
            return self.spending[detailed]
        return self.default_spending(primary, detailed)

    def counts_as_income(self, primary: str | None, detailed: str | None) -> bool:
        if detailed is not None and detailed in self.income:
            return self.income[detailed]
        return self.default_income(primary, detailed)

    def describe(self) -> dict:
        return {
            "net_refunds": self.net_refunds,
            "never_count": list(self.never_count),
            "always_count": list(self.always_count),
            "spending_overrides": dict(sorted(self.spending.items())),
            "income_overrides": dict(sorted(self.income.items())),
            "defaults": DEFAULTS_TEXT,
            "configure_at": "/admin/settings/rules",
        }


def _categories(value: Mapping, name: str) -> dict[str, bool]:
    if not isinstance(value, Mapping):
        raise RulesError(f"{name} must be a mapping")
    out = {}
    for key, flag in value.items():
        if not isinstance(key, str) or not CATEGORY_RE.fullmatch(key):
            raise RulesError(f"invalid category in {name}: {key!r}")
        if not isinstance(flag, bool):
            raise RulesError(f"{name}[{key}] must be true/false")
        out[key] = flag
    return out


def _keywords(values: Iterable, name: str) -> tuple[str, ...]:
    if isinstance(values, str) or not isinstance(values, Iterable):
        raise RulesError(f"{name} must be a list")
    seen, out = set(), []
    for raw in values:
        if not isinstance(raw, str):
            raise RulesError(f"{name} entries must be text")
        kw = raw.strip()
        if not kw or kw.lower() in seen:
            continue
        if len(kw) > MAX_KEYWORD_LEN:
            raise RulesError(f"{name} entries must be at most {MAX_KEYWORD_LEN} characters")
        seen.add(kw.lower())
        out.append(kw)
    if len(out) > MAX_KEYWORDS:
        raise RulesError(f"{name} can have at most {MAX_KEYWORDS} entries")
    return tuple(out)


def build_rules(*, spending: Mapping, income: Mapping, net_refunds: bool,
                never_count: Iterable, always_count: Iterable) -> SpendingRules:
    if not isinstance(net_refunds, bool):
        raise RulesError("net_refunds must be true/false")
    return SpendingRules(
        spending=_categories(spending, "spending"),
        income=_categories(income, "income"),
        net_refunds=net_refunds,
        never_count=_keywords(never_count, "never_count"),
        always_count=_keywords(always_count, "always_count"),
    )


def rules_to_json(rules: SpendingRules) -> str:
    return json.dumps({
        "version": 1,
        "spending": rules.spending,
        "income": rules.income,
        "net_refunds": rules.net_refunds,
        "never_count": list(rules.never_count),
        "always_count": list(rules.always_count),
    }, sort_keys=True)


def rules_from_json(text: str) -> SpendingRules:
    try:
        data = json.loads(text)
    except ValueError:
        raise RulesError("stored rules are not valid JSON") from None
    if not isinstance(data, dict):
        raise RulesError("stored rules must be an object")
    return build_rules(
        spending=data.get("spending", {}),
        income=data.get("income", {}),
        net_refunds=data.get("net_refunds", False),
        never_count=data.get("never_count", []),
        always_count=data.get("always_count", []),
    )

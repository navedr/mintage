"""Persists SpendingRules and AlertThresholds as validated JSON.
Corrupt data falls back to defaults."""

import json
import logging

from sqlalchemy import Connection, delete, select

from mintage.insights.alerts import (
    DEFAULT_THRESHOLDS,
    AlertThresholds,
    ThresholdsError,
    thresholds_from_dict,
    thresholds_to_dict,
)
from mintage.spending import RulesError, SpendingRules, rules_from_json, rules_to_json
from mintage.store import dialect
from mintage.store.schema import settings

log = logging.getLogger("mintage.settings")
RULES_KEY = "spending_rules"


def load_rules(conn: Connection) -> SpendingRules:
    raw = conn.execute(select(settings.c.value).where(settings.c.key == RULES_KEY)).scalar()
    if raw is None:
        return SpendingRules()
    try:
        return rules_from_json(raw)
    except RulesError:
        log.warning("stored spending rules invalid; using defaults",
                    extra={"event": "settings", "reason": "corrupt_rules"})
        return SpendingRules()


def save_rules(conn: Connection, rules: SpendingRules, now: str) -> None:
    value = rules_to_json(rules)
    dialect.upsert(conn, settings, key=["key"],
                   rows=[{"key": RULES_KEY, "value": value, "updated_at": now}])


def reset_rules(conn: Connection) -> None:
    conn.execute(delete(settings).where(settings.c.key == RULES_KEY))


THRESHOLDS_KEY = "alert_thresholds"


def load_thresholds(conn: Connection) -> AlertThresholds:
    raw = conn.execute(select(settings.c.value).where(settings.c.key == THRESHOLDS_KEY)).scalar()
    if raw is None:
        return DEFAULT_THRESHOLDS
    try:
        return thresholds_from_dict(json.loads(raw))
    except (ValueError, ThresholdsError):  # bad JSON is a ValueError too
        log.warning("stored alert thresholds invalid; using defaults",
                    extra={"event": "settings", "reason": "corrupt_thresholds"})
        return DEFAULT_THRESHOLDS


def save_thresholds(conn: Connection, t: AlertThresholds, now: str) -> None:
    dialect.upsert(conn, settings, key=["key"], rows=[
        {"key": THRESHOLDS_KEY, "value": json.dumps(thresholds_to_dict(t)), "updated_at": now}])

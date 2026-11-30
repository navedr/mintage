"""Persists SpendingRules as validated JSON. Corrupt data falls back to defaults."""

import logging

from sqlalchemy import Connection, delete, select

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

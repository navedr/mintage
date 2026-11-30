from sqlalchemy import update

from mintage.spending import SpendingRules, build_rules
from mintage.store import settings as store_settings
from mintage.store.schema import settings as settings_t

NOW = "2026-11-29T00:00:00+00:00"


def test_defaults_when_absent(engine):
    with engine.connect() as c:
        assert store_settings.load_rules(c) == SpendingRules()


def test_save_load_reset(engine):
    rules = build_rules(spending={"TRANSFER_OUT_WITHDRAWAL": True}, income={}, net_refunds=True,
                        never_count=["SAVINGS"], always_count=[])
    with engine.begin() as c:
        store_settings.save_rules(c, rules, NOW)
        store_settings.save_rules(c, rules, NOW)  # upsert, not duplicate
    with engine.connect() as c:
        assert store_settings.load_rules(c) == rules
    with engine.begin() as c:
        store_settings.reset_rules(c)
    with engine.connect() as c:
        assert store_settings.load_rules(c) == SpendingRules()


def test_corrupt_value_falls_back_to_defaults(engine):
    with engine.begin() as c:
        store_settings.save_rules(c, SpendingRules(net_refunds=True), NOW)
        c.execute(update(settings_t).values(value="{broken"))
    with engine.connect() as c:
        assert store_settings.load_rules(c) == SpendingRules()

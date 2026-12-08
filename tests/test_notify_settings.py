import pytest

from mintage.notify.settings import (
    DEFAULT_NOTIFY,
    NotifySettingsError,
    load_notify_settings,
    parse_settings,
    save_notify_settings,
    to_dict,
)
from mintage.store import dialect
from mintage.store.schema import settings as settings_table


def test_defaults_match_the_spec():
    assert parse_settings({}) == DEFAULT_NOTIFY
    assert to_dict(DEFAULT_NOTIFY) == {
        "types": ["alerts", "connection", "bills", "digest", "refunds"], "bill_lead_days": 1,
        "bill_time": "08:00", "digest_day": 6, "digest_time": "18:00",
        "quiet_hours": {"enabled": True, "start": "22:00", "end": "07:00"},
        "timezone": None, "over_limit_cents": None, "muted_accounts": [], "muted_merchants": []}


def test_round_trip_through_storage(engine):
    s = parse_settings({**to_dict(DEFAULT_NOTIFY), "timezone": "America/New_York",
                        "bill_lead_days": 3, "muted_merchants": ["Netflix"],
                        "over_limit_cents": 50_000})
    with engine.begin() as c:
        save_notify_settings(c, s, "2026-11-29T00:00:00+00:00")
    with engine.connect() as c:
        assert load_notify_settings(c) == s
    assert s.zone().key == "America/New_York"
    assert s.is_muted("acc-9", "Netflix") and not s.is_muted("acc-9", "Hulu")
    assert DEFAULT_NOTIFY.zone().key == "UTC"


@pytest.mark.parametrize("patch,message", [
    ({"types": ["alerts", "sms"]}, "Notification types"),
    ({"bill_lead_days": 2}, "same day, 1 day or 3 days"),
    ({"bill_lead_days": True}, "same day, 1 day or 3 days"),
    ({"bill_time": "8:00"}, "bill reminder time"),
    ({"digest_time": "24:00"}, "digest time"),
    ({"digest_day": 7}, "digest day"),
    ({"quiet_hours": {"enabled": "yes"}}, "Quiet hours"),
    ({"quiet_hours": {"enabled": True, "start": "22:60"}}, "quiet hours start"),
    ({"timezone": "Mars/Base"}, "time zone"),
    ({"timezone": "../../etc/passwd"}, "time zone"),
    ({"over_limit_cents": 0}, "charge limit"),
    ({"over_limit_cents": True}, "charge limit"),
    ({"muted_merchants": ["x" * 201]}, "Muted merchants"),
    ({"muted_accounts": "acc-1"}, "Muted accounts"),
])
def test_invalid_settings_are_refused(patch, message):
    with pytest.raises(NotifySettingsError, match=message):
        parse_settings(patch)


def test_mutes_must_exist_when_checked():
    with pytest.raises(NotifySettingsError, match="muted accounts"):
        parse_settings({"muted_accounts": ["nope"]}, account_exists=lambda a: False)
    with pytest.raises(NotifySettingsError, match="muted merchants"):
        parse_settings({"muted_merchants": ["Nobody"]}, merchant_exists=lambda m: False)
    s = parse_settings({"muted_merchants": ["Netflix"]}, merchant_exists=lambda m: True)
    assert s.muted_merchants == {"Netflix"}


def test_corrupt_stored_settings_fall_back_to_defaults(engine):
    with engine.begin() as c:
        dialect.upsert(c, settings_table, key=["key"], rows=[
            {"key": "notifications", "value": "[]", "updated_at": "t"}])
    with engine.connect() as c:
        assert load_notify_settings(c) == DEFAULT_NOTIFY

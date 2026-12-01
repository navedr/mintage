from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect, text

from mintage import branding
from mintage.plaid_gateway import PlaidError
from mintage.store import repo
from mintage.store.db import init_db
from mintage.sync import SyncEngine
from tests.factories import seed_item
from tests.fakes import TINY_PNG_B64, FakeGateway, InlineExecutor, sync_page

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("inst", "expected"),
    [
        ({"logo": TINY_PNG_B64, "primary_color": "#117aca", "url": "https://x.example"},
         (TINY_PNG_B64, "#117ACA", "https://x.example")),
        ({"logo": None, "primary_color": None, "url": None}, (None, None, None)),
        ({"logo": "not base64!!", "primary_color": "red", "url": "javascript:alert(1)"},
         (None, None, None)),
        ({"logo": "R0lGODlhAQABAAAAACw=", "primary_color": "#12345", "url": "ftp://x"},
         (None, None, None)),  # GIF bytes, not PNG
    ],
)
def test_clean_branding(inst, expected):
    assert branding.clean_branding(inst) == expected


def test_clean_branding_rejects_oversized_logo():
    big = "iVBORw0KGgo" + "A" * (branding.MAX_LOGO_BYTES * 2)
    assert branding.clean_branding({"logo": big})[0] is None


def test_refresh_fetches_once_then_waits(engine, cipher):
    gateway = FakeGateway()
    item_id = seed_item(engine, cipher)  # institution_id "ins_1"
    assert branding.refresh_branding(engine, gateway, item_id, NOW) is True
    assert branding.refresh_branding(engine, gateway, item_id, NOW + timedelta(days=1)) is False
    assert branding.refresh_branding(engine, gateway, item_id, NOW + timedelta(days=31)) is True
    with engine.connect() as c:
        b = repo.item_branding(c)[item_id]
    assert b == {"logo_png_b64": TINY_PNG_B64, "brand_color": "#117ACA"}


def test_refresh_swallows_plaid_errors_and_stamps(engine, cipher):
    gateway = FakeGateway()
    gateway.institution_error = PlaidError("INSTITUTION_NOT_FOUND")
    item_id = seed_item(engine, cipher)
    assert branding.refresh_branding(engine, gateway, item_id, NOW) is True
    assert branding.refresh_branding(engine, gateway, item_id, NOW) is False  # stamped
    with engine.connect() as c:
        assert repo.item_branding(c)[item_id] == {"logo_png_b64": None, "brand_color": None}


def test_successful_sync_refreshes_branding_and_never_fails_because_of_it(engine, cipher):
    gateway = FakeGateway()
    gateway.institution_error = RuntimeError("boom")
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page()]
    result = SyncEngine(engine, gateway, cipher, clock=lambda: NOW,
                        branding_executor=InlineExecutor()).sync_item(item_id, "manual")
    assert result.ok is True
    assert ("get_institution", "ins_1") in gateway.calls


def test_init_db_adds_missing_columns_to_existing_tables(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as c:  # an "old" items table without the branding columns
        c.execute(text(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, plaid_item_id VARCHAR NOT NULL UNIQUE,"
            " institution_id VARCHAR, institution_name VARCHAR NOT NULL,"
            " access_token_enc TEXT NOT NULL, cursor TEXT, status VARCHAR NOT NULL,"
            " error_code VARCHAR, last_sync_at VARCHAR, last_success_at VARCHAR,"
            " created_at VARCHAR NOT NULL, removed_at VARCHAR)"))
    init_db(eng)
    init_db(eng)  # idempotent
    cols = {c["name"] for c in inspect(eng).get_columns("items")}
    assert {"logo_png_b64", "brand_color", "institution_url", "branding_checked_at"} <= cols


@pytest.mark.parametrize("error", [RuntimeError("boom"), KeyError("institution")])
def test_unexpected_errors_still_stamp(engine, cipher, error):
    gateway = FakeGateway()
    gateway.institution_error = error
    item_id = seed_item(engine, cipher)
    assert branding.refresh_branding(engine, gateway, item_id, NOW) is True
    assert branding.refresh_branding(engine, gateway, item_id, NOW + timedelta(days=1)) is False
    assert gateway.calls.count(("get_institution", "ins_1")) == 1


def test_bad_url_keeps_valid_logo():
    assert branding.clean_branding({"logo": TINY_PNG_B64, "url": "http://[bad"}) == (
        TINY_PNG_B64, None, None)


def test_failed_recheck_preserves_good_branding(engine, cipher):
    gateway = FakeGateway()
    item_id = seed_item(engine, cipher)
    assert branding.refresh_branding(engine, gateway, item_id, NOW) is True
    gateway.institution_error = PlaidError("INTERNAL_SERVER_ERROR")
    later = NOW + timedelta(days=31)
    assert branding.refresh_branding(engine, gateway, item_id, later) is True
    with engine.connect() as c:
        assert repo.item_branding(c)[item_id] == {
            "logo_png_b64": TINY_PNG_B64, "brand_color": "#117ACA"}
    assert branding.refresh_branding(engine, gateway, item_id, later + timedelta(days=1)) is False


def test_no_plaid_logo_uses_the_bank_site_icon(engine, cipher, monkeypatch):
    gateway = FakeGateway()
    gateway.institution_logo = None
    asked = []
    monkeypatch.setattr("mintage.site_icon.fetch_site_icon",
                        lambda url, **kw: asked.append(url) or "SITEICON")
    item_id = seed_item(engine, cipher)
    assert branding.refresh_branding(engine, gateway, item_id, NOW) is True
    assert asked == ["https://bank.example"]
    with engine.connect() as c:
        assert repo.item_branding(c)[item_id]["logo_png_b64"] == "SITEICON"


def test_plaid_logo_wins_and_site_is_not_fetched(engine, cipher, monkeypatch):
    asked = []
    monkeypatch.setattr("mintage.site_icon.fetch_site_icon", lambda url, **kw: asked.append(url))
    item_id = seed_item(engine, cipher)
    branding.refresh_branding(engine, FakeGateway(), item_id, NOW)
    assert asked == []


def test_no_logo_anywhere_keeps_the_previous_one(engine, cipher, monkeypatch):
    gateway = FakeGateway()
    monkeypatch.setattr("mintage.site_icon.fetch_site_icon", lambda url, **kw: "OLDICON")
    gateway.institution_logo = None
    item_id = seed_item(engine, cipher)
    branding.refresh_branding(engine, gateway, item_id, NOW)
    monkeypatch.setattr("mintage.site_icon.fetch_site_icon", lambda url, **kw: None)
    branding.refresh_branding(engine, gateway, item_id, NOW + timedelta(days=31))
    with engine.connect() as c:
        assert repo.item_branding(c)[item_id]["logo_png_b64"] == "OLDICON"

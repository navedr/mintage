"""Hits the real Plaid Sandbox (fake data, free). Run with: pytest -m sandbox"""

import os
import time
from datetime import date

import plaid
import pytest
from plaid.api import plaid_api
from plaid.model.products import Products
from plaid.model.sandbox_item_reset_login_request import SandboxItemResetLoginRequest
from plaid.model.sandbox_public_token_create_request import SandboxPublicTokenCreateRequest
from sqlalchemy import func, select

from mintage.plaid_gateway import PlaidError, PlaidGateway
from mintage.store import queries, repo
from mintage.store.queries import TxnFilter
from mintage.store.schema import holdings
from mintage.sync import SyncEngine
from tests.fakes import InlineExecutor

pytestmark = pytest.mark.sandbox
CLIENT_ID = os.environ.get("PLAID_SANDBOX_CLIENT_ID")
SECRET = os.environ.get("PLAID_SANDBOX_SECRET")


@pytest.fixture
def raw_api():
    if not (CLIENT_ID and SECRET):
        pytest.skip("PLAID_SANDBOX_CLIENT_ID / PLAID_SANDBOX_SECRET not set")
    cfg = plaid.Configuration(host=plaid.Environment.Sandbox,
                              api_key={"clientId": CLIENT_ID, "secret": SECRET})
    return plaid_api.PlaidApi(plaid.ApiClient(cfg))


def test_link_sync_break_and_fix(raw_api, engine, cipher):
    gateway = PlaidGateway(client_id=CLIENT_ID, secret=SECRET, env="sandbox",
                           country_codes=("US",), api=raw_api)
    public = raw_api.sandbox_public_token_create(SandboxPublicTokenCreateRequest(
        institution_id="ins_109508",
        initial_products=[Products("transactions"), Products("investments")])).public_token
    access_token, plaid_item_id = gateway.exchange_public_token(public)
    with engine.begin() as c:
        item_id = repo.create_item(c, plaid_item_id=plaid_item_id, institution_id="ins_109508",
                                   institution_name="First Platypus Bank",
                                   access_token_enc=cipher.encrypt(access_token),
                                   now="2026-11-29T00:00:00+00:00")
    try:
        sync = SyncEngine(engine, gateway, cipher, branding_executor=InlineExecutor())

        def investments_ready() -> bool:
            with engine.connect() as c:
                return repo.get_item(c, item_id).investments == "yes"

        added = 0
        for _ in range(20):  # sandbox prepares history asynchronously (PRODUCT_NOT_READY)
            result = sync.sync_item(item_id, "manual")
            if result.error_code != "PRODUCT_NOT_READY":
                assert result.ok, result.error_code
                added += result.added
                if added and investments_ready():
                    break
            time.sleep(3)
        else:
            with engine.connect() as c:
                inv = repo.get_item(c, item_id).investments
            pytest.fail(f"sync never became ready: added={added}, investments={inv!r}")

        with engine.connect() as c:
            rows, total = queries.search_transactions(
                c, TxnFilter(start=date(2000, 1, 1), end=date(2100, 1, 1), limit=5))
            assert total > 0 and rows
            assert queries.visible_accounts(c)

            item = repo.get_item(c, item_id)
            assert item.investments == "yes"
            assert c.execute(select(func.count()).select_from(holdings)).scalar() > 0
            assert item.branding_checked_at is not None  # branding was attempted

        assert gateway.create_link_token(user_id="mintage-owner",
                                         webhook_url="https://example.com/plaid/webhook",
                                         access_token=access_token)

        raw_api.sandbox_item_reset_login(SandboxItemResetLoginRequest(access_token=access_token))
        broken = sync.sync_item(item_id, "manual")
        assert broken.ok is False and broken.error_code == "ITEM_LOGIN_REQUIRED"
        with engine.connect() as c:
            assert repo.get_item(c, item_id).status == "login_required"
    finally:
        try:
            gateway.remove_item(access_token)
        except PlaidError:
            pass  # cleanup must not mask the real failure

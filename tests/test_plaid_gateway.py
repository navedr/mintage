import ast
import json
from datetime import date
from pathlib import Path

import plaid
import pytest

from mintage.plaid_gateway import ALLOWED_ENDPOINTS, EndpointNotAllowed, PlaidError, PlaidGateway

SRC = Path(__file__).resolve().parents[1] / "src" / "mintage"
EXPECTED = {
    "link_token_create", "item_public_token_exchange", "transactions_sync", "accounts_get",
    "item_get", "webhook_verification_key_get", "item_remove", "institutions_get_by_id",
    "investments_holdings_get", "investments_transactions_get",
}


class _Resp:
    def __init__(self, data):
        self._data = data

    def to_dict(self):
        return self._data


class RecordingApi:
    def __init__(self, responses=None, raise_exc=None):
        self.calls = []
        self.responses = responses or {}
        self.raise_exc = raise_exc

    def __getattr__(self, name):
        def method(request):
            self.calls.append((name, request))
            if self.raise_exc:
                raise self.raise_exc
            return _Resp(self.responses.get(name, {}))
        return method


def gw(api):
    return PlaidGateway(client_id="c", secret="s", env="sandbox", country_codes=("US",), api=api)


def test_allowlist_is_exactly_the_free_endpoints():
    assert ALLOWED_ENDPOINTS == EXPECTED


def test_disallowed_endpoint_raises():
    g = gw(RecordingApi())
    with pytest.raises(EndpointNotAllowed):
        g._call("transactions_refresh", object())
    with pytest.raises(EndpointNotAllowed):
        g._call("accounts_balance_get", object())


def test_every_public_method_only_hits_allowlisted_endpoints():
    api = RecordingApi(responses={
        "link_token_create": {"link_token": "lt"},
        "item_public_token_exchange": {"access_token": "at", "item_id": "it"},
        "transactions_sync": {"added": [], "modified": [], "removed": [], "accounts": [],
                              "next_cursor": "c", "has_more": False},
        "accounts_get": {"accounts": []},
        "item_get": {"item": {"item_id": "it"}},
        "webhook_verification_key_get": {"key": {"kid": "k"}},
        "item_remove": {},
        "institutions_get_by_id": {"institution": {"institution_id": "ins_1", "logo": None}},
        "investments_holdings_get": {"holdings": [], "securities": [], "accounts": []},
        "investments_transactions_get": {"investment_transactions": [], "securities": [],
                                         "accounts": [], "total_investment_transactions": 0},
    })
    g = gw(api)
    assert g.create_link_token(user_id="owner", webhook_url="https://x/plaid/webhook") == "lt"
    g.create_link_token(user_id="owner", webhook_url="https://x/plaid/webhook", access_token="at")
    assert g.exchange_public_token("pub") == ("at", "it")
    assert g.transactions_sync("at", None)["next_cursor"] == "c"
    g.transactions_sync("at", "c")
    assert g.get_accounts("at") == []
    assert g.get_item("at") == {"item_id": "it"}
    assert g.get_webhook_key("k") == {"kid": "k"}
    g.remove_item("at")
    assert g.get_institution("ins_1") == {"institution_id": "ins_1", "logo": None}
    assert g.get_holdings("at")["holdings"] == []
    assert g.get_investment_transactions("at", date(2026, 1, 1), date(2026, 2, 1), 0)[
        "total_investment_transactions"] == 0
    assert {name for name, _ in api.calls} <= EXPECTED


def test_link_token_add_vs_update_mode():
    api = RecordingApi(responses={"link_token_create": {"link_token": "lt"}})
    g = gw(api)
    g.create_link_token(user_id="owner", webhook_url="https://x/plaid/webhook")
    g.create_link_token(user_id="owner", webhook_url="https://x/plaid/webhook", access_token="at")
    add_req, update_req = (req for _, req in api.calls)
    add = add_req.to_dict()
    upd = update_req.to_dict()
    assert add["products"] == ["transactions"]
    assert add["optional_products"] == ["investments"]
    assert add["transactions"]["days_requested"] == 730
    assert add["webhook"] == "https://x/plaid/webhook"
    assert "access_token" not in add
    assert upd["access_token"] == "at"
    assert "products" not in upd
    assert "optional_products" not in upd


def test_api_exception_maps_to_plaid_error():
    exc = plaid.ApiException(status=400, reason="Bad Request")
    exc.body = json.dumps({"error_code": "ITEM_LOGIN_REQUIRED", "error_type": "ITEM_ERROR"})
    g = gw(RecordingApi(raise_exc=exc))
    with pytest.raises(PlaidError) as info:
        g.transactions_sync("at", None)
    assert info.value.error_code == "ITEM_LOGIN_REQUIRED"
    assert info.value.error_type == "ITEM_ERROR"


def test_only_gateway_imports_plaid():
    offenders = []
    for path in SRC.rglob("*.py"):
        if path.name == "plaid_gateway.py":
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(n == "plaid" or n.startswith("plaid.") for n in names):
                offenders.append(str(path))
    assert offenders == []


def test_paid_endpoints_never_mentioned_in_source():
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        if path.name == "plaid_gateway.py":
            continue
        assert "transactions_refresh" not in text, path
        assert "accounts_balance_get" not in text, path
        assert "investments_refresh" not in text, path


def test_get_institution_requests_optional_metadata():
    api = RecordingApi(responses={"institutions_get_by_id": {"institution": {}}})
    g = gw(api)
    g.get_institution("ins_3")
    (name, req), = api.calls
    body = req.to_dict()
    assert name == "institutions_get_by_id"
    assert body["institution_id"] == "ins_3"
    assert body["country_codes"] == ["US"]
    assert body["options"]["include_optional_metadata"] is True


def test_investment_transactions_request_pages_by_500():
    api = RecordingApi(responses={"investments_transactions_get": {}})
    gw(api).get_investment_transactions("at", date(2026, 1, 1), date(2026, 2, 1), 500)
    (name, req), = api.calls
    body = req.to_dict()
    assert name == "investments_transactions_get"
    assert body["options"]["count"] == 500
    assert body["options"]["offset"] == 500

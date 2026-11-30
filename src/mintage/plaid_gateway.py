"""The ONLY module that talks to Plaid. Every call is checked against ALLOWED_ENDPOINTS.

Endpoints billed per request on paid plans (/transactions/refresh, /accounts/balance/get,
/investments/refresh) are intentionally absent. Do not add them.
"""

from __future__ import annotations

import json
from datetime import date

import plaid
from plaid.api import plaid_api
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.institutions_get_by_id_request import InstitutionsGetByIdRequest
from plaid.model.institutions_get_by_id_request_options import (
    InstitutionsGetByIdRequestOptions,
)
from plaid.model.investments_holdings_get_request import InvestmentsHoldingsGetRequest
from plaid.model.investments_transactions_get_request import InvestmentsTransactionsGetRequest
from plaid.model.investments_transactions_get_request_options import (
    InvestmentsTransactionsGetRequestOptions,
)
from plaid.model.item_get_request import ItemGetRequest
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.item_remove_request import ItemRemoveRequest
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.link_token_transactions import LinkTokenTransactions
from plaid.model.products import Products
from plaid.model.transactions_sync_request import TransactionsSyncRequest
from plaid.model.transactions_sync_request_options import TransactionsSyncRequestOptions
from plaid.model.webhook_verification_key_get_request import WebhookVerificationKeyGetRequest

ALLOWED_ENDPOINTS = frozenset({
    "link_token_create",
    "item_public_token_exchange",
    "transactions_sync",
    "accounts_get",
    "item_get",
    "webhook_verification_key_get",
    "item_remove",
    "institutions_get_by_id",
    "investments_holdings_get",
    "investments_transactions_get",
})
HISTORY_DAYS = 730
SYNC_PAGE_SIZE = 500


class EndpointNotAllowed(RuntimeError):
    pass


class PlaidError(Exception):
    def __init__(self, error_code: str, error_type: str | None = None) -> None:
        super().__init__(error_code)
        self.error_code = error_code
        self.error_type = error_type


def _to_plaid_error(exc: plaid.ApiException) -> PlaidError:
    try:
        body = json.loads(exc.body or "{}")
    except (TypeError, ValueError):
        body = {}
    return PlaidError(body.get("error_code") or "UNKNOWN_PLAID_ERROR", body.get("error_type"))


class PlaidGateway:
    def __init__(self, *, client_id: str, secret: str, env: str,
                 country_codes: tuple[str, ...], api=None) -> None:
        if api is None:
            host = plaid.Environment.Sandbox if env == "sandbox" else plaid.Environment.Production
            configuration = plaid.Configuration(
                host=host, api_key={"clientId": client_id, "secret": secret}
            )
            api = plaid_api.PlaidApi(plaid.ApiClient(configuration))
        self._api = api
        self._country_codes = country_codes

    @classmethod
    def from_settings(cls, settings) -> PlaidGateway:
        return cls(client_id=settings.plaid_client_id, secret=settings.plaid_secret,
                   env=settings.plaid_env, country_codes=settings.plaid_country_codes)

    def _call(self, endpoint: str, request) -> dict:
        if endpoint not in ALLOWED_ENDPOINTS:
            raise EndpointNotAllowed(endpoint)
        try:
            response = getattr(self._api, endpoint)(request)
        except plaid.ApiException as exc:
            raise _to_plaid_error(exc) from None
        return response.to_dict()

    def create_link_token(self, *, user_id: str, webhook_url: str,
                          access_token: str | None = None) -> str:
        kwargs = {
            "user": LinkTokenCreateRequestUser(client_user_id=user_id),
            "client_name": "Mintage",
            "country_codes": [CountryCode(c) for c in self._country_codes],
            "language": "en",
            "webhook": webhook_url,
        }
        if access_token:
            kwargs["access_token"] = access_token  # update mode: re-auth, no new Item
        else:
            kwargs["products"] = [Products("transactions")]
            kwargs["optional_products"] = [Products("investments")]
            kwargs["transactions"] = LinkTokenTransactions(days_requested=HISTORY_DAYS)
        return self._call("link_token_create", LinkTokenCreateRequest(**kwargs))["link_token"]

    def exchange_public_token(self, public_token: str) -> tuple[str, str]:
        data = self._call("item_public_token_exchange",
                          ItemPublicTokenExchangeRequest(public_token=public_token))
        return data["access_token"], data["item_id"]

    def transactions_sync(self, access_token: str, cursor: str | None) -> dict:
        kwargs = {
            "access_token": access_token,
            "options": TransactionsSyncRequestOptions(include_personal_finance_category=True),
            "count": SYNC_PAGE_SIZE,
        }
        if cursor:
            kwargs["cursor"] = cursor
        return self._call("transactions_sync", TransactionsSyncRequest(**kwargs))

    def get_accounts(self, access_token: str) -> list[dict]:
        return self._call("accounts_get", AccountsGetRequest(access_token=access_token))["accounts"]

    def get_item(self, access_token: str) -> dict:
        return self._call("item_get", ItemGetRequest(access_token=access_token))["item"]

    def get_webhook_key(self, kid: str) -> dict:
        return self._call("webhook_verification_key_get",
                          WebhookVerificationKeyGetRequest(key_id=kid))["key"]

    def remove_item(self, access_token: str) -> None:
        self._call("item_remove", ItemRemoveRequest(access_token=access_token))

    def get_holdings(self, access_token: str) -> dict:
        return self._call("investments_holdings_get",
                          InvestmentsHoldingsGetRequest(access_token=access_token))

    def get_investment_transactions(self, access_token: str, start: date, end: date,
                                    offset: int) -> dict:
        return self._call("investments_transactions_get", InvestmentsTransactionsGetRequest(
            access_token=access_token, start_date=start, end_date=end,
            options=InvestmentsTransactionsGetRequestOptions(count=SYNC_PAGE_SIZE, offset=offset)))

    def get_institution(self, institution_id: str) -> dict:
        request = InstitutionsGetByIdRequest(
            institution_id=institution_id,
            country_codes=[CountryCode(c) for c in self._country_codes],
            options=InstitutionsGetByIdRequestOptions(include_optional_metadata=True),
        )
        return self._call("institutions_get_by_id", request)["institution"]

from tests.factories import plaid_account

# 1x1 transparent PNG
TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def sync_page(added=(), modified=(), removed=(), accounts=None, next_cursor="c1", has_more=False):
    return {
        "added": list(added),
        "modified": list(modified),
        "removed": list(removed),
        "accounts": [plaid_account()] if accounts is None else list(accounts),
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


class FakeGateway:
    def __init__(self):
        self.sync_script: list = []
        self.calls: list[tuple] = []
        self.removed: list[str] = []
        self.webhook_keys: dict[str, dict] = {}
        self.exchange_result = ("access-sandbox-new", "item-new")
        self.institution_error = None
        self.institution_logo: str | None = TINY_PNG_B64
        self.holdings_script: list = []
        self.inv_txn_script: list = []
        self.accounts_result: list | Exception | None = None  # None = [plaid_account()]

    def create_link_token(self, *, user_id, webhook_url, access_token=None):
        self.calls.append(("create_link_token", access_token))
        return "link-sandbox-token"

    def exchange_public_token(self, public_token):
        self.calls.append(("exchange_public_token", public_token))
        return self.exchange_result

    def transactions_sync(self, access_token, cursor):
        self.calls.append(("transactions_sync", access_token, cursor))
        step = self.sync_script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def _pop(self, script):
        if not script:
            from mintage.plaid_gateway import PlaidError
            raise PlaidError("NO_INVESTMENT_ACCOUNTS")
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def get_holdings(self, access_token):
        self.calls.append(("get_holdings", access_token))
        return self._pop(self.holdings_script)

    def get_investment_transactions(self, access_token, start, end, offset):
        self.calls.append(("get_investment_transactions", access_token, start, end, offset))
        return self._pop(self.inv_txn_script)

    def get_institution(self, institution_id):
        self.calls.append(("get_institution", institution_id))
        if self.institution_error:
            raise self.institution_error
        return {"institution_id": institution_id, "name": "Test Bank",
                "logo": self.institution_logo,
                "primary_color": "#117ACA", "url": "https://bank.example"}

    def get_accounts(self, access_token):
        self.calls.append(("get_accounts", access_token))
        if isinstance(self.accounts_result, Exception):
            raise self.accounts_result
        return [plaid_account()] if self.accounts_result is None else self.accounts_result

    def get_item(self, access_token):
        return {"item_id": "item-1"}

    def get_webhook_key(self, kid):
        return self.webhook_keys[kid]

    def remove_item(self, access_token):
        self.removed.append(access_token)


class FakeGitHub:
    def __init__(self, user_id=12345):
        self.user_id = user_id
        self.exchanges: list[dict] = []

    def authorize_url(self, *, state, code_challenge, redirect_uri):
        return (f"https://github.com/login/oauth/authorize?state={state}"
                f"&code_challenge={code_challenge}&redirect_uri={redirect_uri}")

    async def exchange_code(self, *, code, code_verifier, redirect_uri):
        self.exchanges.append(
            {"code": code, "verifier": code_verifier, "redirect_uri": redirect_uri})
        return "gho_fake"

    async def fetch_user_id(self, token):
        return self.user_id


class InlineExecutor:
    def __init__(self):
        self.submitted: list[tuple] = []

    def submit(self, fn, *args):
        self.submitted.append((fn, args))
        return fn(*args)


class RecordingSync:
    def __init__(self):
        self.calls: list[tuple] = []

    def sync_item(self, item_id, trigger):
        self.calls.append(("sync_item", item_id, trigger))

    def sync_all(self, trigger):
        self.calls.append(("sync_all", trigger))
        return []

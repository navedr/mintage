"""The ONLY module that talks to Google. Every call is checked against ALLOWED_OPERATIONS.

Gmail is read with GET requests under the gmail.readonly scope; nothing here can send,
modify or delete mail. Do not add write operations.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from urllib.parse import quote, urlencode

import httpx

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - URL, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SCOPES = (READONLY_SCOPE, "openid", "email")
# What Google may report back for SCOPES ("email" can come back in its long form).
GRANTED_OK = frozenset({READONLY_SCOPE, "openid", "email",
                        "https://www.googleapis.com/auth/userinfo.email"})
ALLOWED_OPERATIONS = frozenset({
    "token_exchange", "token_refresh", "token_revoke", "userinfo",
    "messages_list", "messages_get", "threads_get", "labels_list", "labels_get",
    "attachments_get",
})
METADATA_HEADERS = ("From", "To", "Cc", "Subject", "Date")
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_DELAY_SECONDS = 1.0
NO_RETRY_OPERATIONS = frozenset({"token_exchange"})  # the authorization code is single-use
_ERROR_CODE = re.compile(r"^[a-z_]{1,40}$")


class GoogleError(Exception):
    def __init__(self, code: str, status: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class NeedsReconnect(GoogleError):
    """The refresh token stopped working (revoked, expired or the password changed)."""


class Unauthorized(GoogleError):
    """The access token was rejected; refresh it and try once more."""


def _error_code(data: dict, status: int) -> str:
    """Accept Google's error value only if it looks like an OAuth error code."""
    err = data.get("error")
    if isinstance(err, str) and _ERROR_CODE.fullmatch(err):
        return err
    return f"http_{status}"


def _lifetime(value) -> float:
    """expires_in as seconds, kept to 1 minute-1 day; Google's normal value is 3599."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 3600.0
    return min(max(seconds, 60.0), 86_400.0) if seconds == seconds else 3600.0


def _json(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class GoogleGateway:
    def __init__(self, client_id: str, client_secret: str, *,
                 transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._id = client_id
        self._secret = client_secret
        self._sleep = sleep
        self._client = httpx.Client(timeout=TIMEOUT, transport=transport, trust_env=False,
                                    follow_redirects=False)

    @classmethod
    def from_settings(cls, settings) -> GoogleGateway:
        return cls(settings.google_client_id, settings.google_client_secret)

    # ---- OAuth -------------------------------------------------------------

    def authorize_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        return AUTH_URL + "?" + urlencode({
            "client_id": self._id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
            "include_granted_scopes": "false", "state": state,
            "code_challenge": code_challenge, "code_challenge_method": "S256",
        })

    def login_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        """Viewer sign-in: who they are and their address, once. No mail, no offline access."""
        return AUTH_URL + "?" + urlencode({
            "client_id": self._id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": "openid email", "prompt": "select_account",
            "include_granted_scopes": "false", "state": state,
            "code_challenge": code_challenge, "code_challenge_method": "S256",
        })

    def login_email(self, *, code: str, code_verifier: str, redirect_uri: str) -> str:
        """The verified address of whoever signed in. The access token is used once, here."""
        return self.userinfo_email(
            self._exchange(code, code_verifier, redirect_uri, "access_token")["access_token"])

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> dict:
        return self._exchange(code, code_verifier, redirect_uri, "access_token", "refresh_token")

    def _exchange(self, code: str, code_verifier: str, redirect_uri: str, *needed: str) -> dict:
        resp = self._send("token_exchange", "POST", TOKEN_URL, data={
            "client_id": self._id, "client_secret": self._secret, "code": code,
            "code_verifier": code_verifier, "redirect_uri": redirect_uri,
            "grant_type": "authorization_code"})
        data = _json(resp)
        if resp.status_code != 200 or not all(data.get(k) for k in needed):
            raise GoogleError(_error_code(data, resp.status_code), resp.status_code)
        return data

    def refresh(self, refresh_token: str) -> tuple[str, float]:
        resp = self._send("token_refresh", "POST", TOKEN_URL, data={
            "client_id": self._id, "client_secret": self._secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token"})
        data = _json(resp)
        if resp.status_code == 400 and data.get("error") == "invalid_grant":
            raise NeedsReconnect("invalid_grant", 400)
        if resp.status_code != 200 or not data.get("access_token"):
            raise GoogleError(_error_code(data, resp.status_code), resp.status_code)
        return str(data["access_token"]), _lifetime(data.get("expires_in"))

    def revoke(self, token: str) -> bool:
        """Best effort: revoking any token of a grant revokes the whole grant."""
        try:
            resp = self._send("token_revoke", "POST", REVOKE_URL, data={"token": token})
        except GoogleError:
            return False
        return resp.status_code == 200

    def userinfo_email(self, access_token: str) -> str:
        resp = self._send("userinfo", "GET", USERINFO_URL,
                          headers={"Authorization": f"Bearer {access_token}"})
        data = _json(resp)
        email = data.get("email")
        if resp.status_code != 200 or not isinstance(email, str) or data.get(
                "email_verified") is not True:
            raise GoogleError("userinfo_failed", resp.status_code)
        return email.strip().lower()

    # ---- Gmail (GET only) --------------------------------------------------

    def list_messages(self, access_token: str, *, query: str, max_results: int,
                      page_token: str | None = None) -> dict:
        params: dict = {"q": query, "maxResults": max_results}
        if page_token:
            params["pageToken"] = page_token
        return self._gmail("messages_list", access_token, "messages", params)

    def get_message(self, access_token: str, message_id: str, *, fmt: str) -> dict:
        if fmt not in ("metadata", "full"):
            raise GoogleError("bad_format")
        params: list = [("format", fmt)]
        if fmt == "metadata":
            params += [("metadataHeaders", h) for h in METADATA_HEADERS]
        return self._gmail("messages_get", access_token, f"messages/{quote(message_id, safe='')}",
                           params)

    def get_thread(self, access_token: str, thread_id: str) -> dict:
        return self._gmail("threads_get", access_token, f"threads/{quote(thread_id, safe='')}",
                           {"format": "full"})

    def list_labels(self, access_token: str) -> dict:
        return self._gmail("labels_list", access_token, "labels")

    def get_label(self, access_token: str, label_id: str) -> dict:
        return self._gmail("labels_get", access_token, f"labels/{quote(label_id, safe='')}")

    def get_attachment(self, access_token: str, message_id: str, attachment_id: str) -> dict:
        path = (f"messages/{quote(message_id, safe='')}/attachments/"
                f"{quote(attachment_id, safe='')}")
        return self._gmail("attachments_get", access_token, path)

    # ---- plumbing ----------------------------------------------------------

    def _gmail(self, op: str, access_token: str, path: str, params=None) -> dict:
        resp = self._send(op, "GET", f"{GMAIL_BASE}/{path}", params=params,
                          headers={"Authorization": f"Bearer {access_token}"})
        if resp.status_code == 401:
            raise Unauthorized("unauthorized", 401)
        if resp.status_code == 404:
            raise GoogleError("not_found", 404)
        if resp.status_code != 200:
            raise GoogleError(f"http_{resp.status_code}", resp.status_code)
        return _json(resp)

    def _send(self, op: str, method: str, url: str, **kwargs) -> httpx.Response:
        if op not in ALLOWED_OPERATIONS:
            raise GoogleError("operation_not_allowed")
        resp = self._attempt(method, url, **kwargs)
        if op not in NO_RETRY_OPERATIONS and (resp is None or resp.status_code in RETRY_STATUS):
            self._sleep(RETRY_DELAY_SECONDS)
            resp = self._attempt(method, url, **kwargs)
        if resp is None:
            raise GoogleError("network_error")
        if resp.status_code in RETRY_STATUS:
            raise GoogleError(f"http_{resp.status_code}", resp.status_code)
        return resp

    def _attempt(self, method: str, url: str, **kwargs) -> httpx.Response | None:
        try:
            return self._client.request(method, url, **kwargs)
        except httpx.HTTPError:
            return None

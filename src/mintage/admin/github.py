"""GitHub OAuth web flow for the admin UI. Requests no scopes; only the numeric user ID is used."""

from __future__ import annotations

from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105 - URL, not a secret
USER_URL = "https://api.github.com/user"


class GitHubAuthError(Exception):
    pass


class HttpGitHubOAuth:
    def __init__(self, client_id: str, client_secret: str) -> None:
        self._client_id = client_id
        self._client_secret = client_secret

    def authorize_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        return AUTHORIZE_URL + "?" + urlencode({
            "client_id": self._client_id, "redirect_uri": redirect_uri, "state": state,
            "code_challenge": code_challenge, "code_challenge_method": "S256",
            "allow_signup": "false",
        })

    async def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> str:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(TOKEN_URL, headers={"Accept": "application/json"}, data={
                "client_id": self._client_id, "client_secret": self._client_secret,
                "code": code, "redirect_uri": redirect_uri, "code_verifier": code_verifier,
            })
        data = resp.json() if resp.status_code == 200 else {}
        token = data.get("access_token")
        if not token:
            raise GitHubAuthError(data.get("error") or f"http_{resp.status_code}")
        return token

    async def fetch_user_id(self, token: str) -> int:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(USER_URL, headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                "User-Agent": "mintage"})
        if resp.status_code != 200:
            raise GitHubAuthError(f"http_{resp.status_code}")
        return int(resp.json()["id"])

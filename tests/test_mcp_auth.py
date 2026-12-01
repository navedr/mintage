import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastmcp import FastMCP
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubTokenVerifier
from starlette.testclient import TestClient

from mintage import mcp_auth
from mintage.mcp_auth import (
    ALLOWED_CLIENT_REDIRECTS,
    CLIENT_REGISTRATION_TTL,
    AllowedUserVerifier,
    RegistrationLimitMiddleware,
    build_auth,
    expire_legacy_registrations,
)


def _token(sub: str) -> AccessToken:
    return AccessToken(token="gho_x", client_id=sub, scopes=["user"], expires_at=None,
                       subject=sub, claims={"sub": sub, "login": "someone"})


@pytest.mark.parametrize(("sub", "allowed"), [("12345", True), ("1", False)])
async def test_verifier_only_accepts_allowed_user(monkeypatch, sub, allowed):
    async def fake_parent(self, token):
        return _token(sub)

    monkeypatch.setattr(GitHubTokenVerifier, "verify_token", fake_parent)
    v = AllowedUserVerifier(allowed_user_id=12345)
    result = await v.verify_token("gho_x")
    assert (result is not None) is allowed


async def test_verifier_passes_through_invalid(monkeypatch):
    async def fake_parent(self, token):
        return None

    monkeypatch.setattr(GitHubTokenVerifier, "verify_token", fake_parent)
    assert await AllowedUserVerifier(allowed_user_id=12345).verify_token("bad") is None


def test_redirect_allowlist_is_exact():
    assert ALLOWED_CLIENT_REDIRECTS == [
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
        "http://localhost:*",
        "http://127.0.0.1:*",
    ]


@pytest.fixture
def client(settings):
    mcp = FastMCP("t", auth=build_auth(settings)[0])
    app = mcp.http_app(path="/mcp")
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def _register(client, redirect):
    return client.post("/register", json={
        "redirect_uris": [redirect], "client_name": "probe",
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
    })


def test_claude_callback_can_register(client):
    assert _register(client, "https://claude.ai/api/mcp/auth_callback").status_code == 201


def test_foreign_redirect_never_receives_a_code(client):
    """Either registration is refused, or /authorize refuses to redirect to the foreign URI."""
    reg = _register(client, "https://evil.example/cb")
    if reg.status_code >= 400:
        return
    verifier = "v" * 64
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    resp = client.get("/authorize", params={
        "response_type": "code", "client_id": reg.json()["client_id"],
        "redirect_uri": "https://evil.example/cb", "state": "s",
        "code_challenge": challenge, "code_challenge_method": "S256",
    }, follow_redirects=False)
    assert not resp.headers.get("location", "").startswith("https://evil.example")


def test_mcp_requires_bearer(client):
    resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp.status_code == 401
    assert "resource_metadata" in resp.headers.get("www-authenticate", "")


def test_metadata_advertises_our_issuer(client):
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"].rstrip("/") == "https://testserver"


def test_oauth_state_persists_under_data_dir(settings, client):
    _register(client, "https://claude.ai/api/mcp/auth_callback")
    assert any((settings.data_dir / "oauth").rglob("*"))


def _client_files(settings):
    oauth = settings.data_dir / "oauth"
    return [p for p in oauth.glob("*/*.json") if "oauth_proxy_clients" in p.parent.name]


def test_registrations_expire(settings, client):
    """/register is unauthenticated: every stored registration must carry an expiry."""
    _register(client, "https://claude.ai/api/mcp/auth_callback")
    files = _client_files(settings)
    assert files
    for f in files:
        expires = datetime.fromisoformat(json.loads(f.read_text())["expires_at"])
        assert timedelta(days=29) < expires - datetime.now(UTC) <= CLIENT_REGISTRATION_TTL


def test_legacy_registrations_get_an_expiry_and_are_kept(settings, client):
    _register(client, "https://claude.ai/api/mcp/auth_callback")
    (f,) = _client_files(settings)
    entry = json.loads(f.read_text())
    del entry["expires_at"]  # as written before the TTL existed
    f.write_text(json.dumps(entry))
    now = datetime(2026, 12, 1, tzinfo=UTC)

    assert expire_legacy_registrations(settings.data_dir / "oauth", now) == 1
    after = json.loads(f.read_text())
    assert after["expires_at"] == (now + CLIENT_REGISTRATION_TTL).isoformat()
    assert after["value"] == entry["value"]  # record kept: an active connector keeps working
    assert expire_legacy_registrations(settings.data_dir / "oauth", now) == 0


def _limited_client(settings, clock):
    mcp = FastMCP("t", auth=build_auth(settings)[0])
    app = RegistrationLimitMiddleware(mcp.http_app(path="/mcp"),
                                      storage_dir=settings.data_dir / "oauth", clock=clock)
    return TestClient(app, base_url="https://testserver")


def test_registration_rate_resets_after_an_hour(settings, monkeypatch):
    monkeypatch.setattr(mcp_auth, "MAX_REGISTRATIONS_PER_HOUR", 2)
    now = [0.0]
    with _limited_client(settings, lambda: now[0]) as c:
        codes = [_register(c, "https://claude.ai/api/mcp/auth_callback").status_code
                 for _ in range(3)]
        assert codes == [201, 201, 429]
        now[0] += 3600
        assert _register(c, "https://claude.ai/api/mcp/auth_callback").status_code == 201


def test_stored_registrations_are_capped(settings, monkeypatch):
    monkeypatch.setattr(mcp_auth, "MAX_STORED_REGISTRATIONS", 2)
    now = [0.0]
    with _limited_client(settings, lambda: now[0]) as c:
        for _ in range(2):
            assert _register(c, "https://claude.ai/api/mcp/auth_callback").status_code == 201
            now[0] += 3600  # stay clear of the hourly limit
        r = _register(c, "https://claude.ai/api/mcp/auth_callback")
        assert r.status_code == 429 and r.headers["retry-after"] == "3600"
    assert mcp_auth.stored_registrations(settings.data_dir / "oauth") == 2

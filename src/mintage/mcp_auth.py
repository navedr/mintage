"""OAuth for the MCP endpoint: FastMCP OAuthProxy → GitHub, one numeric GitHub user allowed."""

from __future__ import annotations

import asyncio
import logging

from cryptography.fernet import Fernet
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.oauth_proxy import OAuthProxy
from fastmcp.server.auth.providers.github import GitHubTokenVerifier
from key_value.aio.stores.filetree import (
    FileTreeStore,
    FileTreeV1CollectionSanitizationStrategy,
    FileTreeV1KeySanitizationStrategy,
)
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

from mintage.config import Settings

log = logging.getLogger("mintage.auth")

ALLOWED_CLIENT_REDIRECTS = [
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "http://localhost:*",
    "http://127.0.0.1:*",
]


async def cull_loop(store: FileTreeStore, interval_seconds: float = 3600) -> None:
    """FastMCP never culls a caller-supplied store; unauthenticated /register writes files."""
    while True:
        try:
            await store.cull()
        except Exception as exc:
            log.error("oauth store cull failed",
                      extra={"event": "oauth_cull", "error_code": type(exc).__name__})
        await asyncio.sleep(interval_seconds)


class AllowedUserVerifier(GitHubTokenVerifier):
    """GitHub token verifier that rejects every GitHub account except one numeric user ID.

    Numeric IDs never change; usernames can be renamed and re-registered by someone else.
    """

    def __init__(self, allowed_user_id: int, **kwargs) -> None:
        super().__init__(**kwargs)
        self._allowed = str(allowed_user_id)

    async def verify_token(self, token: str) -> AccessToken | None:
        result = await super().verify_token(token)
        if result is None:
            return None
        if result.claims.get("sub") != self._allowed:
            log.warning(
                "rejected GitHub user", extra={"event": "auth", "reason": "user_not_allowed"}
            )
            return None
        return result


def build_auth(settings: Settings) -> tuple[OAuthProxy, FileTreeStore]:
    """Return the provider and its raw file store (the caller must cull expired entries)."""
    storage_dir = settings.data_dir / "oauth"
    storage_dir.mkdir(parents=True, exist_ok=True)
    store = FileTreeStore(
        data_directory=storage_dir,
        key_sanitization_strategy=FileTreeV1KeySanitizationStrategy(storage_dir),
        collection_sanitization_strategy=FileTreeV1CollectionSanitizationStrategy(storage_dir),
    )
    provider = OAuthProxy(
        upstream_authorization_endpoint="https://github.com/login/oauth/authorize",
        upstream_token_endpoint="https://github.com/login/oauth/access_token",  # noqa: S106
        upstream_client_id=settings.github_client_id,
        upstream_client_secret=settings.github_client_secret,
        token_verifier=AllowedUserVerifier(allowed_user_id=settings.allowed_github_user_id,
                                           cache_ttl_seconds=300),
        base_url=settings.base_url,
        issuer_url=settings.base_url,
        redirect_path="/auth/callback",
        allowed_client_redirect_uris=ALLOWED_CLIENT_REDIRECTS,
        client_storage=FernetEncryptionWrapper(
            key_value=store, fernet=Fernet(settings.token_encryption_key.encode()),
            raise_on_decryption_error=False,  # key rotation degrades to re-login
        ),
        jwt_signing_key=settings.jwt_signing_key,
        require_authorization_consent=True,
    )
    return provider, store

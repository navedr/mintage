"""OAuth for the MCP endpoint: FastMCP OAuthProxy → GitHub, one numeric GitHub user allowed."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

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
from starlette.responses import JSONResponse

from mintage.clock import utcnow
from mintage.config import Settings

log = logging.getLogger("mintage.auth")

ALLOWED_CLIENT_REDIRECTS = [
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "http://localhost:*",
    "http://127.0.0.1:*",
]
# /register is unauthenticated, so every registration must expire. FastMCP renews the lifetime
# on each token exchange or refresh, so a connector that keeps refreshing never loses it.
CLIENT_REGISTRATION_TTL = timedelta(days=30)
CLIENTS_COLLECTION = "mcp-oauth-proxy-clients"  # FastMCP's collection name for registrations


# Expiry bounds how long a registration lives, not how many exist: these bound the count.
# Real use is a handful of clients (claude.ai, Claude Code on a few machines).
MAX_REGISTRATIONS_PER_HOUR = 20
MAX_STORED_REGISTRATIONS = 500


def _clients_dirs(storage_dir: Path) -> list[Path]:
    """The on-disk folder(s) FastMCP keeps client registrations in."""
    found = []
    for info_file in storage_dir.glob("*-info.json"):
        try:
            info = json.loads(info_file.read_text())
        except (OSError, ValueError):
            continue
        if info.get("collection") != CLIENTS_COLLECTION:
            continue
        collection_dir = storage_dir / info_file.name.removesuffix("-info.json")
        if collection_dir.is_dir() and not collection_dir.is_symlink():
            found.append(collection_dir)
    return found


def stored_registrations(storage_dir: Path) -> int:
    return sum(1 for d in _clients_dirs(storage_dir) for _ in d.glob("*.json"))


class RegistrationLimitMiddleware:
    """Rejects POST /register (429) past MAX_REGISTRATIONS_PER_HOUR or MAX_STORED_REGISTRATIONS.

    /register needs no sign-in, so without a cap a script could fill DATA_DIR (which also
    holds the database) within the 30-day expiry. While capped, adding a *new* connector waits;
    connectors that are already registered keep working.
    """

    def __init__(self, app, storage_dir: Path, clock=time.monotonic) -> None:
        self.app = app
        self._storage_dir = storage_dir
        self._clock = clock
        self._recent: deque[float] = deque()

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope["method"] == "POST"
                and scope["path"].rstrip("/") == "/register" and not self._admit()):
            log.warning("client registration refused",
                        extra={"event": "auth", "reason": "registration_limit"})
            resp = JSONResponse({"error": "temporarily_unavailable",
                                 "error_description": "Too many client registrations."},
                                status_code=429, headers={"retry-after": "3600"})
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send)

    def _admit(self) -> bool:
        now = self._clock()
        while self._recent and now - self._recent[0] >= 3600:
            self._recent.popleft()
        if len(self._recent) >= MAX_REGISTRATIONS_PER_HOUR:
            return False
        if stored_registrations(self._storage_dir) >= MAX_STORED_REGISTRATIONS:
            return False
        self._recent.append(now)
        return True


def expire_legacy_registrations(storage_dir: Path, now: datetime) -> int:
    """Give registrations stored before the TTL existed an expiry, so cull can reclaim them.

    They get a full fresh lifetime rather than being deleted, so a connector that is in use
    keeps working (its next refresh renews it). Returns how many records were updated.
    """
    updated = 0
    expires = (now + CLIENT_REGISTRATION_TTL).isoformat()
    for collection_dir in _clients_dirs(storage_dir):
        for entry_file in collection_dir.glob("*.json"):
            try:
                entry = json.loads(entry_file.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(entry, dict) or entry.get("expires_at"):
                continue
            entry["expires_at"] = expires
            tmp = entry_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(entry))
            os.replace(tmp, entry_file)
            updated += 1
    return updated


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


def build_auth(settings: Settings, now: datetime | None = None
               ) -> tuple[OAuthProxy, FileTreeStore]:
    """Return the provider and its raw file store (the caller must cull expired entries)."""
    storage_dir = settings.data_dir / "oauth"
    storage_dir.mkdir(parents=True, exist_ok=True)
    legacy = expire_legacy_registrations(storage_dir, now or utcnow())
    if legacy:
        log.info("gave old client registrations an expiry",
                 extra={"event": "oauth_cull", "count": legacy})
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
        client_registration_ttl_seconds=int(CLIENT_REGISTRATION_TTL.total_seconds()),
    )
    return provider, store

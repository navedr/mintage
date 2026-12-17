"""Environment configuration. The app refuses to start on anything missing or invalid."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from mintage.notify.vapid import VapidKeyError, public_from_private


class ConfigError(ValueError):
    """Required configuration is missing or invalid."""


PLAID_ENVS = frozenset({"sandbox", "production"})
DB_BACKENDS = frozenset({"sqlite", "postgresql"})
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1"})
REQUIRED = (
    "BASE_URL",
    "PLAID_CLIENT_ID",
    "PLAID_SECRET",
    "GITHUB_CLIENT_ID",
    "GITHUB_CLIENT_SECRET",
    "ALLOWED_GITHUB_USER_ID",
    "TOKEN_ENCRYPTION_KEY",
    "JWT_SIGNING_KEY",
)
EMAIL_RE = re.compile(r"[^@\s,]+@[^@\s,]+\.[^@\s,]+")
VAPID_KEYS = ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT")


@dataclass(frozen=True)
class Settings:
    base_url: str
    plaid_client_id: str
    plaid_secret: str
    plaid_env: str
    plaid_country_codes: tuple[str, ...]
    plaid_item_cap: int
    github_client_id: str
    github_client_secret: str
    allowed_github_user_id: int
    token_encryption_key: str
    jwt_signing_key: str
    sync_interval_hours: float
    data_dir: Path
    database_url: str
    backup_time_utc: time | None = time(9, 45)  # daily consistent DB copy; None disables
    backup_keep: int = 7
    google_client_id: str = ""
    google_client_secret: str = ""
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = ""
    owner_google_email: str = ""  # set: the owner uses Google, not GitHub, for the web app
    viewer_emails: frozenset[str] = frozenset()  # Google accounts that may look, not change

    @property
    def push_enabled(self) -> bool:
        return bool(self.vapid_public_key)

    @property
    def email_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def google_redirect_uri(self) -> str:
        return f"{self.base_url}/admin/google/callback"

    @property
    def google_login_redirect_uri(self) -> str:
        return f"{self.base_url}/admin/login/google/callback"

    @property
    def webhook_url(self) -> str:
        return f"{self.base_url}/plaid/webhook"

    @property
    def origin(self) -> str:
        parsed = urlparse(self.base_url)
        return f"{parsed.scheme}://{parsed.netloc}"


def _validate_base_url(url: str) -> None:
    parsed = urlparse(url)
    if url.endswith("/") or parsed.path not in ("",) or parsed.query or parsed.fragment:
        raise ConfigError("BASE_URL must be scheme://host[:port] with no path or trailing slash")
    if parsed.scheme == "https" and parsed.hostname:
        return
    if parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS:
        return
    raise ConfigError("BASE_URL must use https (plain http is allowed only for localhost)")


def _int(env: Mapping[str, str], key: str, default: int, minimum: int) -> int:
    raw = env.get(key, "").strip() or str(default)
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{key} must be an integer") from None
    if value < minimum:
        raise ConfigError(f"{key} must be >= {minimum}")
    return value


def _validate_vapid(public: str, private: str, subject: str) -> None:
    try:
        derived = public_from_private(private)
    except VapidKeyError:
        raise ConfigError("VAPID_PRIVATE_KEY is not a base64url P-256 private key") from None
    if derived != public.rstrip("="):
        raise ConfigError("VAPID_PUBLIC_KEY doesn't match VAPID_PRIVATE_KEY"
                          " (generate a pair with mintage-vapid-keys)")
    if not subject.startswith(("mailto:", "https://")):
        raise ConfigError("VAPID_SUBJECT must be a mailto: or https:// URL")


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    missing = [k for k in REQUIRED if not env.get(k, "").strip()]
    if missing:
        raise ConfigError("Missing required settings: " + ", ".join(missing))

    base_url = env["BASE_URL"].strip()
    _validate_base_url(base_url)

    plaid_env = env.get("PLAID_ENV", "sandbox").strip().lower() or "sandbox"
    if plaid_env not in PLAID_ENVS:
        raise ConfigError("PLAID_ENV must be 'sandbox' or 'production'")

    user_id = _int(env, "ALLOWED_GITHUB_USER_ID", 0, minimum=1)

    fernet_key = env["TOKEN_ENCRYPTION_KEY"].strip()
    try:
        Fernet(fernet_key.encode())
    except (ValueError, TypeError):
        raise ConfigError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key") from None

    jwt_key = env["JWT_SIGNING_KEY"].strip()
    if len(jwt_key) < 32:
        raise ConfigError("JWT_SIGNING_KEY must be at least 32 characters")

    try:
        interval = float(env.get("SYNC_INTERVAL_HOURS", "").strip() or "6")
    except ValueError:
        raise ConfigError("SYNC_INTERVAL_HOURS must be a number") from None
    if interval < 0:
        raise ConfigError("SYNC_INTERVAL_HOURS must be >= 0")

    countries = tuple(
        c.strip().upper() for c in env.get("PLAID_COUNTRY_CODES", "US").split(",") if c.strip()
    ) or ("US",)

    data_dir = Path(env.get("DATA_DIR", "").strip() or "/app/data")
    database_url = env.get("DATABASE_URL", "").strip() or f"sqlite:///{data_dir / 'mintage.db'}"
    try:
        backend = make_url(database_url).get_backend_name()
    except ArgumentError:
        raise ConfigError("DATABASE_URL is not a valid database URL") from None
    if backend not in DB_BACKENDS:
        raise ConfigError("DATABASE_URL must use the sqlite or postgresql scheme")

    raw_backup = env.get("BACKUP_TIME_UTC", "09:45").strip()
    backup_at = None
    if raw_backup:
        try:
            backup_at = time.fromisoformat(raw_backup)
        except ValueError:
            raise ConfigError("BACKUP_TIME_UTC must be HH:MM (24-hour, UTC) or empty") from None

    google_id = env.get("GOOGLE_CLIENT_ID", "").strip()
    google_secret = env.get("GOOGLE_CLIENT_SECRET", "").strip()
    if bool(google_id) != bool(google_secret):
        raise ConfigError("Set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, or neither")

    viewers = frozenset(e.strip().lower() for e in env.get("VIEWER_GOOGLE_EMAILS", "").split(",")
                        if e.strip())
    if not all(EMAIL_RE.fullmatch(e) for e in viewers):
        raise ConfigError("VIEWER_GOOGLE_EMAILS must be email addresses separated by commas")
    owner_email = env.get("OWNER_GOOGLE_EMAIL", "").strip().lower()
    if owner_email and not EMAIL_RE.fullmatch(owner_email):
        raise ConfigError("OWNER_GOOGLE_EMAIL must be one email address")
    for name, value in (("OWNER_GOOGLE_EMAIL", owner_email), ("VIEWER_GOOGLE_EMAILS", viewers)):
        if value and not google_id:
            raise ConfigError(f"{name} needs GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET")

    vapid = {k: env.get(k, "").strip() for k in VAPID_KEYS}
    if any(vapid.values()) and not all(vapid.values()):
        raise ConfigError(
            "Set all of VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT, or none")
    if all(vapid.values()):
        _validate_vapid(vapid["VAPID_PUBLIC_KEY"], vapid["VAPID_PRIVATE_KEY"],
                        vapid["VAPID_SUBJECT"])

    return Settings(
        base_url=base_url,
        plaid_client_id=env["PLAID_CLIENT_ID"].strip(),
        plaid_secret=env["PLAID_SECRET"].strip(),
        plaid_env=plaid_env,
        plaid_country_codes=countries,
        plaid_item_cap=_int(env, "PLAID_ITEM_CAP", 10, minimum=1),
        github_client_id=env["GITHUB_CLIENT_ID"].strip(),
        github_client_secret=env["GITHUB_CLIENT_SECRET"].strip(),
        allowed_github_user_id=user_id,
        token_encryption_key=fernet_key,
        jwt_signing_key=jwt_key,
        sync_interval_hours=interval,
        data_dir=data_dir,
        database_url=database_url,
        backup_time_utc=backup_at,
        backup_keep=_int(env, "BACKUP_KEEP", 7, minimum=1),
        google_client_id=google_id,
        google_client_secret=google_secret,
        vapid_public_key=vapid["VAPID_PUBLIC_KEY"].rstrip("="),
        vapid_private_key=vapid["VAPID_PRIVATE_KEY"],
        vapid_subject=vapid["VAPID_SUBJECT"],
        owner_google_email=owner_email,
        viewer_emails=viewers,
    )

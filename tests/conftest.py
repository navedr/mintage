import pytest
from cryptography.fernet import Fernet

from mintage.config import load_settings
from mintage.crypto import TokenCipher
from mintage.store.db import init_db, make_engine

FERNET_KEY = Fernet.generate_key().decode()
JWT_KEY = "j" * 48


@pytest.fixture
def env(tmp_path) -> dict[str, str]:
    return {
        "BASE_URL": "https://testserver",
        "PLAID_CLIENT_ID": "plaid-client",
        "PLAID_SECRET": "plaid-secret",
        "GITHUB_CLIENT_ID": "gh-client",
        "GITHUB_CLIENT_SECRET": "gh-secret",
        "ALLOWED_GITHUB_USER_ID": "12345",
        "TOKEN_ENCRYPTION_KEY": FERNET_KEY,
        "JWT_SIGNING_KEY": JWT_KEY,
        "SYNC_INTERVAL_HOURS": "0",
        "DATA_DIR": str(tmp_path / "data"),
    }


@pytest.fixture
def settings(env):
    return load_settings(env)


@pytest.fixture
def engine(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(eng)
    return eng


@pytest.fixture
def cipher(settings):
    return TokenCipher(settings.token_encryption_key)


@pytest.fixture(autouse=True)
def no_site_icon_downloads(monkeypatch):
    """Tests never reach the network for bank site icons; tests that need one patch it again."""
    monkeypatch.setattr("mintage.site_icon.fetch_site_icon", lambda url, **kw: None)

import pytest

from mintage.config import ConfigError, load_settings
from mintage.notify.vapid import generate_keys


def test_loads_valid_env_with_defaults(env):
    s = load_settings(env)
    assert s.base_url == "https://testserver"
    assert s.plaid_env == "sandbox"
    assert s.plaid_country_codes == ("US",)
    assert s.plaid_item_cap == 10
    assert s.allowed_github_user_id == 12345
    assert s.sync_interval_hours == 0
    assert s.webhook_url == "https://testserver/plaid/webhook"
    assert s.origin == "https://testserver"


def test_missing_required_lists_every_name(env):
    del env["PLAID_SECRET"]
    env["JWT_SIGNING_KEY"] = "  "
    with pytest.raises(ConfigError) as exc:
        load_settings(env)
    assert "PLAID_SECRET" in str(exc.value)
    assert "JWT_SIGNING_KEY" in str(exc.value)


@pytest.mark.parametrize(
    "url",
    ["https://x.example.com/", "http://x.example.com", "ftp://x", "https://x.example.com/sub"],
)
def test_rejects_bad_base_url(env, url):
    env["BASE_URL"] = url
    with pytest.raises(ConfigError):
        load_settings(env)


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:8000"])
def test_allows_plain_http_only_for_loopback(env, url):
    env["BASE_URL"] = url
    assert load_settings(env).base_url == url


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("TOKEN_ENCRYPTION_KEY", "not-a-fernet-key"),
        ("JWT_SIGNING_KEY", "short"),
        ("ALLOWED_GITHUB_USER_ID", "octocat"),
        ("ALLOWED_GITHUB_USER_ID", "0"),
        ("PLAID_ENV", "development"),
        ("PLAID_ITEM_CAP", "0"),
        ("SYNC_INTERVAL_HOURS", "-1"),
    ],
)
def test_rejects_invalid_values(env, key, value):
    env[key] = value
    with pytest.raises(ConfigError):
        load_settings(env)


def test_production_env_and_country_list(env):
    env["PLAID_ENV"] = "Production"
    env["PLAID_COUNTRY_CODES"] = "us, ca"
    s = load_settings(env)
    assert s.plaid_env == "production"
    assert s.plaid_country_codes == ("US", "CA")


def test_database_url_default_and_override(env, tmp_path):
    s = load_settings(env)
    assert s.database_url == f"sqlite:///{tmp_path / 'data' / 'mintage.db'}"
    env["DATABASE_URL"] = "postgresql+psycopg://mintage@db/mintage"
    assert load_settings(env).database_url == "postgresql+psycopg://mintage@db/mintage"


@pytest.mark.parametrize("url", ["mysql+pymysql://x/y", "not a url", "http://x"])
def test_database_url_rejects_other_schemes(env, url):
    env["DATABASE_URL"] = url
    with pytest.raises(ConfigError):
        load_settings(env)


def test_google_settings_are_optional(env):
    s = load_settings(env)
    assert s.email_enabled is False and s.google_client_id == ""


def test_google_settings_enable_email(env):
    s = load_settings({**env, "GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsecret"})
    assert s.email_enabled is True
    assert s.google_redirect_uri == "https://testserver/admin/google/callback"


@pytest.mark.parametrize("key", ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"])
def test_google_settings_need_both(env, key):
    with pytest.raises(ConfigError, match="GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET"):
        load_settings({**env, key: "x"})


def vapid(env, **override):
    private, public = generate_keys()
    return {**env, "VAPID_PUBLIC_KEY": public, "VAPID_PRIVATE_KEY": private,
            "VAPID_SUBJECT": "mailto:owner@example.com", **override}


def test_push_is_optional(env):
    s = load_settings(env)
    assert s.push_enabled is False and s.vapid_public_key == ""


def test_vapid_settings_enable_push(env):
    full = vapid(env)
    s = load_settings(full)
    assert s.push_enabled is True
    assert s.vapid_public_key == full["VAPID_PUBLIC_KEY"]
    assert s.vapid_subject == "mailto:owner@example.com"
    assert load_settings(vapid(env, VAPID_SUBJECT="https://mintage.example.com")).push_enabled


@pytest.mark.parametrize("missing", ["VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT"])
def test_vapid_settings_need_all_three(env, missing):
    with pytest.raises(ConfigError, match="VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT"):
        load_settings(vapid(env, **{missing: ""}))


def test_vapid_settings_are_validated(env):
    _, other_public = generate_keys()
    with pytest.raises(ConfigError, match="doesn't match"):
        load_settings(vapid(env, VAPID_PUBLIC_KEY=other_public))
    with pytest.raises(ConfigError, match="VAPID_PRIVATE_KEY"):
        load_settings(vapid(env, VAPID_PRIVATE_KEY="not a key!"))
    with pytest.raises(ConfigError, match="VAPID_SUBJECT"):
        load_settings(vapid(env, VAPID_SUBJECT="http://insecure.example"))


def test_viewer_emails(env):
    assert load_settings(env).viewer_emails == frozenset()
    google = {"GOOGLE_CLIENT_ID": "g", "GOOGLE_CLIENT_SECRET": "s"}
    s = load_settings({**env, **google, "VIEWER_GOOGLE_EMAILS": " Pat@Example.com, ,sam@x.org "})
    assert s.viewer_emails == {"pat@example.com", "sam@x.org"}
    assert s.google_login_redirect_uri == "https://testserver/admin/login/google/callback"
    with pytest.raises(ConfigError, match="needs GOOGLE_CLIENT_ID"):
        load_settings({**env, "VIEWER_GOOGLE_EMAILS": "pat@example.com"})
    with pytest.raises(ConfigError, match="separated by commas"):
        load_settings({**env, **google, "VIEWER_GOOGLE_EMAILS": "pat@example.com sam@x.org"})


def test_owner_google_email(env):
    assert load_settings(env).owner_google_email == ""
    google = {"GOOGLE_CLIENT_ID": "g", "GOOGLE_CLIENT_SECRET": "s"}
    s = load_settings({**env, **google, "OWNER_GOOGLE_EMAIL": " Me@Example.com "})
    assert s.owner_google_email == "me@example.com"
    with pytest.raises(ConfigError, match="OWNER_GOOGLE_EMAIL needs GOOGLE_CLIENT_ID"):
        load_settings({**env, "OWNER_GOOGLE_EMAIL": "me@example.com"})
    with pytest.raises(ConfigError, match="one email address"):
        load_settings({**env, **google, "OWNER_GOOGLE_EMAIL": "me@example.com,you@example.com"})

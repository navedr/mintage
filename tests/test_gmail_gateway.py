from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from mintage.gmail import gateway as gw


class Google:
    """Records requests; `routes` maps (method, path) to a list of responses served in order."""

    def __init__(self, routes):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        queue = self.routes.get((request.method, request.url.path))
        if not queue:
            return httpx.Response(599)
        status, body = queue.pop(0)
        return httpx.Response(status, json=body)


def make(routes):
    google = Google(routes)
    sleeps = []
    g = gw.GoogleGateway("cid", "csecret", transport=httpx.MockTransport(google),
                         sleep=sleeps.append)
    return g, google, sleeps


def test_authorize_url_asks_for_readonly_offline_access():
    g, _, _ = make({})
    url = urlparse(g.authorize_url(state="s", code_challenge="c", redirect_uri="https://x/cb"))
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "accounts.google.com"
    assert q["scope"] == "https://www.googleapis.com/auth/gmail.readonly openid email"
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert q["include_granted_scopes"] == "false"
    assert q["code_challenge_method"] == "S256" and q["state"] == "s"


def test_viewer_login_asks_for_identity_only():
    g, _, _ = make({})
    url = urlparse(g.login_url(state="s", code_challenge="c", redirect_uri="https://x/cb"))
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert q["scope"] == "openid email" and "access_type" not in q
    assert q["include_granted_scopes"] == "false" and q["code_challenge_method"] == "S256"


@pytest.mark.parametrize("verified", [True, False, "true", None])
def test_viewer_login_needs_a_verified_address_but_no_refresh_token(verified):
    g, _, _ = make({("POST", "/token"): [(200, {"access_token": "at"})],
                    ("GET", "/v1/userinfo"): [(200, {"email": "Pat@Example.com",
                                                     "email_verified": verified})]})
    args = {"code": "c", "code_verifier": "v", "redirect_uri": "https://x/cb"}
    if verified is True:
        assert g.login_email(**args) == "pat@example.com"
    else:
        with pytest.raises(gw.GoogleError):
            g.login_email(**args)


def test_exchange_and_refresh():
    g, google, _ = make({
        ("POST", "/token"): [(200, {"access_token": "at", "refresh_token": "rt",
                                    "scope": gw.READONLY_SCOPE, "expires_in": 3599}),
                             (200, {"access_token": "at2", "expires_in": 3599})]})
    tokens = g.exchange_code(code="c", code_verifier="v", redirect_uri="https://x/cb")
    assert tokens["refresh_token"] == "rt"
    assert g.refresh("rt") == ("at2", 3599.0)
    form = parse_qs(google.requests[1].content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["rt"]


def test_exchange_without_refresh_token_fails():
    g, _, _ = make({("POST", "/token"): [(200, {"access_token": "at"})]})
    with pytest.raises(gw.GoogleError):
        g.exchange_code(code="c", code_verifier="v", redirect_uri="https://x/cb")


def test_invalid_grant_means_reconnect():
    g, _, _ = make({("POST", "/token"): [(400, {"error": "invalid_grant"})]})
    with pytest.raises(gw.NeedsReconnect):
        g.refresh("rt")


def test_gmail_calls_are_get_with_bearer_and_quoted_ids():
    g, google, _ = make({("GET", "/gmail/v1/users/me/messages/abc"): [(200, {"id": "abc"})]})
    assert g.get_message("at", "abc", fmt="full") == {"id": "abc"}
    req = google.requests[0]
    assert req.method == "GET" and req.headers["authorization"] == "Bearer at"
    assert req.url.params["format"] == "full"


def test_metadata_format_asks_for_headers():
    g, google, _ = make({("GET", "/gmail/v1/users/me/messages/abc"): [(200, {"id": "abc"})]})
    g.get_message("at", "abc", fmt="metadata")
    assert google.requests[0].url.params.get_list("metadataHeaders") == [
        "From", "To", "Cc", "Subject", "Date"]


def test_401_is_unauthorized_and_404_not_found():
    g, _, _ = make({("GET", "/gmail/v1/users/me/labels"): [(401, {}), (404, {})]})
    with pytest.raises(gw.Unauthorized):
        g.list_labels("at")
    with pytest.raises(gw.GoogleError) as exc:
        g.list_labels("at")
    assert exc.value.code == "not_found"


def test_retries_once_on_429_then_gives_up():
    g, google, sleeps = make({("GET", "/gmail/v1/users/me/labels"): [
        (429, {}), (200, {"labels": []}), (503, {}), (503, {})]})
    assert g.list_labels("at") == {"labels": []}
    with pytest.raises(gw.GoogleError) as exc:
        g.list_labels("at")
    assert exc.value.code == "http_503" and len(sleeps) == 2 and len(google.requests) == 4


def test_unknown_operation_is_refused():
    g, google, _ = make({})
    with pytest.raises(gw.GoogleError, match="operation_not_allowed"):
        g._send("messages_send", "POST", "https://gmail.googleapis.com/x")
    assert google.requests == []


def test_allowlist_is_read_only():
    assert gw.ALLOWED_OPERATIONS == {
        "token_exchange", "token_refresh", "token_revoke", "userinfo", "messages_list",
        "messages_get", "threads_get", "labels_list", "labels_get", "attachments_get"}


def test_userinfo_requires_verified_email():
    g, _, _ = make({("GET", "/v1/userinfo"): [
        (200, {"email": "Me@Example.com", "email_verified": True}),
        (200, {"email": "x@example.com", "email_verified": False})]})
    assert g.userinfo_email("at") == "me@example.com"
    with pytest.raises(gw.GoogleError):
        g.userinfo_email("at")


def test_code_exchange_is_never_retried():
    g, google, sleeps = make({("POST", "/token"): [(503, {}), (200, {
        "access_token": "at", "refresh_token": "rt"})]})
    with pytest.raises(gw.GoogleError) as exc:
        g.exchange_code(code="c", code_verifier="v", redirect_uri="https://x/cb")
    assert exc.value.code == "http_503" and len(google.requests) == 1 and sleeps == []


def test_error_codes_from_google_are_sanitised():
    g, _, _ = make({("POST", "/token"): [
        (400, {"error": {"x": 1}}), (400, {"error": "x" * 41}), (400, {"error": "Bad\nline"}),
        (400, {"error": "invalid_request"})]})
    for _ in range(3):
        with pytest.raises(gw.GoogleError) as exc:
            g.refresh("rt")
        assert exc.value.code == "http_400"
    with pytest.raises(gw.GoogleError) as exc:
        g.refresh("rt")
    assert exc.value.code == "invalid_request"


@pytest.mark.parametrize(("value", "seconds"), [
    (3599, 3599.0), ("3599", 3599.0), (None, 3600.0), ("soon", 3600.0), ([1], 3600.0),
    (float("nan"), 3600.0), (float("inf"), 86_400.0), ("1e400", 86_400.0), (-5, 60.0)])
def test_token_lifetime_is_sanitised(value, seconds):
    assert gw._lifetime(value) == seconds

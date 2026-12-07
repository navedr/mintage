import time

import pytest
from starlette.testclient import TestClient

import mintage.app as app_mod
from mintage.admin.sessions import SESSION_COOKIE
from mintage.app import ADMIN_CSP, create_app
from tests.fakes import FakeGateway, FakeGitHub, InlineExecutor


@pytest.fixture
def dist(tmp_path):
    d = tmp_path / "web_dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text('<div id="root"></div>'
                                  '<script type="module" src="/admin/assets/app.js"></script>')
    (d / "assets" / "app.js").write_text("console.log('mintage')")
    return d


@pytest.fixture
def client(settings, dist):
    app = create_app(settings, gateway=FakeGateway(), github=FakeGitHub(),
                     executor=InlineExecutor(), web_dist=dist)
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def test_healthz_is_public(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert r.headers["x-content-type-options"] == "nosniff"


def test_mcp_rejects_missing_token_and_admin_cookie(client):
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert client.post("/mcp", json=rpc).status_code == 401
    client.cookies.set(SESSION_COOKIE, "whatever")
    assert client.post("/mcp", json=rpc).status_code == 401


def test_admin_api_ignores_bearer_tokens(client):
    r = client.get("/admin/api/overview", headers={"authorization": "Bearer something"})
    assert r.status_code == 401
    assert client.get("/admin/api/settings").status_code == 401


def test_spa_served_for_admin_routes_with_csp(client):
    for path in ("/admin", "/admin/", "/admin/settings", "/admin/accounts"):
        r = client.get(path)
        assert r.status_code == 200 and 'id="root"' in r.text, path
        assert r.headers["content-security-policy"] == ADMIN_CSP
        assert r.headers["cache-control"] == "no-store"
    assert "content-security-policy" not in client.get("/healthz").headers


def test_spa_assets(client):
    r = client.get("/admin/assets/app.js")
    assert r.status_code == 200 and "mintage" in r.text
    assert "immutable" in r.headers["cache-control"]
    assert client.get("/admin/assets/missing.js").status_code == 404
    assert client.get("/admin/assets/%2e%2e/index.html").status_code == 404


def test_unknown_api_path_is_json_404(client):
    r = client.get("/admin/api/nope")
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_login_route_not_shadowed_by_spa(client):
    r = client.get("/admin/login/github", follow_redirects=False)
    assert r.status_code == 303 and "github.com" in r.headers["location"]


def test_login_page_is_the_spa(client):
    r = client.get("/admin/login", follow_redirects=False)
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_spa_not_built_returns_503(settings, tmp_path):
    app = create_app(settings, gateway=FakeGateway(), github=FakeGitHub(),
                     executor=InlineExecutor(), web_dist=tmp_path / "absent")
    with TestClient(app, base_url="https://testserver") as c:
        r = c.get("/admin")
    assert r.status_code == 503 and "npm run build" in r.text


def test_oauth_metadata_present(client):
    assert client.get("/.well-known/oauth-authorization-server").status_code == 200
    assert client.get("/.well-known/oauth-protected-resource/mcp").status_code == 200


def test_webhook_rejects_unsigned(client):
    assert client.post("/plaid/webhook", content=b"{}").status_code == 401


def test_scheduler_runs_sync_all_when_enabled(env, monkeypatch):
    env["SYNC_INTERVAL_HOURS"] = "6"
    from mintage.config import load_settings
    calls = []
    monkeypatch.setattr(app_mod.SyncEngine, "sync_all", lambda self, trigger: calls.append(trigger))
    app = create_app(load_settings(env), gateway=FakeGateway(), github=FakeGitHub(),
                     executor=None)
    with TestClient(app, base_url="https://testserver"):
        for _ in range(50):
            if calls:
                break
            time.sleep(0.05)
    assert calls == ["schedule"]


def test_scheduler_disabled_at_zero(settings, monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod.SyncEngine, "sync_all", lambda self, trigger: calls.append(trigger))
    with TestClient(create_app(settings, gateway=FakeGateway(), github=FakeGitHub()),
                    base_url="https://testserver"):
        time.sleep(0.2)
    assert calls == []


@pytest.mark.parametrize("path", ["/consent", "/authorize"])
def test_fastmcp_pages_cannot_be_framed(path):
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    async def plain(request):
        return PlainTextResponse("x")

    async def with_csp(request):
        return PlainTextResponse("x", headers={"content-security-policy": "default-src 'self'"})

    for handler, expect in ((plain, "frame-ancestors 'none'"),
                            (with_csp, "default-src 'self'; frame-ancestors 'none'")):
        app = Starlette(routes=[Route(path, handler)],
                        middleware=[app_mod.Middleware(app_mod.SecurityHeadersMiddleware)])
        r = TestClient(app).get(path)
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["content-security-policy"] == expect


def test_other_paths_not_given_frame_headers(client):
    assert "x-frame-options" not in client.get("/healthz").headers


async def test_cull_loop_runs_and_survives_errors(caplog):
    import asyncio

    from mintage.mcp_auth import cull_loop

    class Store:
        calls = 0

        async def cull(self):
            Store.calls += 1
            if Store.calls == 1:
                raise RuntimeError("boom")

    task = asyncio.create_task(cull_loop(Store(), interval_seconds=0.01))
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert Store.calls >= 2
    assert any(r.getMessage() == "oauth store cull failed" for r in caplog.records)


def test_root_redirects_to_admin(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/admin"


def test_unrelated_paths_not_affected_by_root_redirect(client):
    r = client.get("/.well-known/oauth-authorization-server", follow_redirects=False)
    assert r.status_code == 200 and isinstance(r.json(), dict)
    r = client.get("/does-not-exist", follow_redirects=False)
    assert r.status_code == 404
    r = client.post("/", follow_redirects=False)
    assert r.status_code != 302


REG = {"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"], "client_name": "probe",
       "token_endpoint_auth_method": "none",
       "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}


def test_register_is_rate_limited(client, monkeypatch):
    from mintage import mcp_auth
    monkeypatch.setattr(mcp_auth, "MAX_REGISTRATIONS_PER_HOUR", 2)
    assert [client.post("/register", json=REG).status_code for _ in range(3)] == [201, 201, 429]
    assert client.get("/healthz").status_code == 200  # nothing else is affected


def test_email_routes_only_when_configured(env, dist):
    from mintage.config import load_settings
    from tests.gmail_fakes import FakeGoogle

    off = create_app(load_settings(env), gateway=FakeGateway(), github=FakeGitHub(),
                     executor=InlineExecutor(), web_dist=dist)
    with TestClient(off, base_url="https://testserver") as c:
        r = c.get("/admin/google/callback", follow_redirects=False)
        assert r.status_code == 200 and 'id="root"' in r.text  # just the SPA catch-all

    on = create_app(load_settings({**env, "GOOGLE_CLIENT_ID": "g", "GOOGLE_CLIENT_SECRET": "s"}),
                    gateway=FakeGateway(), github=FakeGitHub(), google=FakeGoogle(),
                    executor=InlineExecutor(), web_dist=dist)
    with TestClient(on, base_url="https://testserver") as c:
        r = c.get("/admin/google/callback", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/login"



def test_manifest_route(client):
    r = client.get("/admin/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["content-security-policy"] == ADMIN_CSP
    m = r.json()
    assert (m["name"], m["short_name"], m["display"]) == ("Mintage", "Mintage", "standalone")
    assert (m["start_url"], m["scope"]) == ("/admin/dashboard", "/admin/")
    assert m["theme_color"] == "#f4f7f2" and m["background_color"] == "#f4f7f2"
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in m["icons"]}
    assert sizes == {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")}
    assert all(i["src"].startswith("/admin/assets/icons-v2/") for i in m["icons"])


def test_worker_route_is_not_swallowed_by_the_spa(client, dist):
    assert client.get("/admin/sw.js").status_code == 404  # not built: no index.html fallback
    (dist / "sw.js").write_text("self.addEventListener('push', () => {});")
    r = client.get("/admin/sw.js")
    assert r.status_code == 200 and "addEventListener" in r.text
    assert "javascript" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["content-security-policy"] == ADMIN_CSP


def test_push_routes_only_when_configured(env, dist):
    from mintage.config import load_settings
    from tests.push_fakes import FakePushSender, vapid_env

    off = create_app(load_settings(env), gateway=FakeGateway(), github=FakeGitHub(),
                     executor=InlineExecutor(), web_dist=dist)
    with TestClient(off, base_url="https://testserver") as c:
        assert c.post("/admin/api/notifications/devices").status_code in (404, 405)
        assert c.get("/admin/api/notifications").status_code == 401  # registered, signed out

    on = create_app(load_settings(vapid_env(env)), gateway=FakeGateway(), github=FakeGitHub(),
                    executor=InlineExecutor(), push_sender=FakePushSender(),
                    push_executor=InlineExecutor(), web_dist=dist)
    with TestClient(on, base_url="https://testserver") as c:
        assert c.post("/admin/api/notifications/devices").status_code == 401

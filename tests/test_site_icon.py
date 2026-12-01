import base64
import struct
import zlib

import httpcore
import httpx
import pytest

from mintage.site_icon import DEADLINE_SECONDS, fetch_site_icon


def png(size: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00" * 10)) + chunk(b"IEND", b""))


PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731


def client(routes: dict[str, httpx.Response], seen: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        return routes.get(str(request.url), httpx.Response(404, text="nope"))
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


HOME = """<html><head>
<link rel="shortcut icon" href="/favicon.ico"/>
<link rel="apple-touch-icon" href="/icons/i-120.png" sizes="120x120" type="image/png"/>
<link rel="apple-touch-icon" href="https://media.bank.example/i-180.png" sizes="180x180"/>
</head></html>"""


def test_prefers_the_largest_declared_png():
    routes = {
        "https://www.bank.example/": httpx.Response(200, text=HOME,
                                                    headers={"content-type": "text/html"}),
        "https://www.bank.example/icons/i-120.png": httpx.Response(200, content=png(120)),
        "https://media.bank.example/i-180.png": httpx.Response(200, content=png(180)),
    }
    got = fetch_site_icon("https://www.bank.example", client=client(routes), resolve=PUBLIC)
    assert base64.b64decode(got) == png(180)


def test_falls_back_to_next_candidate_and_standard_path():
    seen: list = []
    routes = {
        "https://www.bank.example/": httpx.Response(200, text=HOME),
        # 180 is missing, 120 is an HTML error page: both rejected
        "https://www.bank.example/icons/i-120.png": httpx.Response(200, text="<html>"),
        "https://www.bank.example/apple-touch-icon.png": httpx.Response(200, content=png(60)),
    }
    got = fetch_site_icon("https://www.bank.example/some/path", client=client(routes, seen),
                          resolve=PUBLIC)
    assert base64.b64decode(got) == png(60)
    assert seen[0] == "https://www.bank.example/"


@pytest.mark.parametrize("icon", [png(16), b"\x00\x00\x01\x00ico", png(4096)])
def test_rejects_tiny_non_png_or_huge_icons(icon):
    routes = {"https://www.bank.example/": httpx.Response(200, text="<html></html>"),
              "https://www.bank.example/apple-touch-icon.png": httpx.Response(200, content=icon)}
    assert fetch_site_icon("https://www.bank.example", client=client(routes),
                           resolve=PUBLIC) is None


def test_rejects_oversized_downloads():
    routes = {"https://www.bank.example/": httpx.Response(200, text="<html></html>"),
              "https://www.bank.example/apple-touch-icon.png":
                  httpx.Response(200, content=png(120) + b"\x00" * 300_000)}
    assert fetch_site_icon("https://www.bank.example", client=client(routes),
                           resolve=PUBLIC) is None


@pytest.mark.parametrize("url", ["http://www.bank.example", "ftp://x", "not a url", ""])
def test_https_only(url):
    seen: list = []
    assert fetch_site_icon(url, client=client({}, seen), resolve=PUBLIC) is None
    assert seen == []


@pytest.mark.parametrize("addr", ["127.0.0.1", "10.0.0.5", "192.168.68.10", "169.254.169.254",
                                  "::1", "fd00::1"])
def test_refuses_private_addresses(addr):
    seen: list = []
    page = '<link rel="apple-touch-icon" href="https://internal.example/i.png" sizes="180x180">'
    routes = {"https://www.bank.example/": httpx.Response(200, text=page)}
    resolve = lambda host: [addr] if host == "internal.example" else ["93.184.216.34"]  # noqa: E731
    fetch_site_icon("https://www.bank.example", client=client(routes, seen), resolve=resolve)
    assert "https://internal.example/i.png" not in seen
    seen.clear()
    assert fetch_site_icon("https://www.bank.example", client=client(routes, seen),
                           resolve=lambda h: [addr]) is None
    assert seen == []


def test_follows_https_redirects_but_not_to_http():
    routes = {
        "https://bank.example/": httpx.Response(301, headers={"location": "https://www.bank.example/"}),
        "https://www.bank.example/": httpx.Response(200, text="<html></html>"),
        "https://www.bank.example/apple-touch-icon.png":
            httpx.Response(302, headers={"location": "http://cdn.bank.example/i.png"}),
        "http://cdn.bank.example/i.png": httpx.Response(200, content=png(120)),
    }
    assert fetch_site_icon("https://bank.example", client=client(routes), resolve=PUBLIC) is None


def test_network_errors_return_none():
    def boom(request):
        raise httpx.ConnectError("down")
    c = httpx.Client(transport=httpx.MockTransport(boom))
    assert fetch_site_icon("https://www.bank.example", client=c, resolve=PUBLIC) is None


def test_slow_trickle_is_cut_off_by_the_overall_deadline():
    """Each chunk arrives inside the per-read timeout, but the whole fetch has a deadline."""
    now = [0.0]

    def trickle():
        for _ in range(10_000):
            now[0] += 1.0  # one byte a second: never trips a per-read timeout
            yield b"x"

    pulled = []

    def handler(request):
        pulled.append(str(request.url))
        return httpx.Response(200, content=trickle())

    c = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    assert fetch_site_icon("https://www.bank.example", client=c, resolve=PUBLIC,
                           clock=lambda: now[0]) is None
    assert now[0] <= DEADLINE_SECONDS + 1
    assert len(pulled) == 1  # out of time: the fallback icon URL is never tried


def test_connects_only_to_the_checked_address(monkeypatch):
    connected = []

    def fake_connect(self, host, port, timeout=None, local_address=None, socket_options=None):
        connected.append(host)
        raise httpcore.ConnectError("stop here")

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect)
    fetch_site_icon("https://www.bank.example", resolve=PUBLIC)
    assert connected and set(connected) == {"93.184.216.34"}  # the vetted IP, not a hostname


def test_dns_rebinding_cannot_reach_a_private_address(monkeypatch):
    """First lookup (the check) says public, the next one says private: no connection."""
    answers = iter([["93.184.216.34"]] + [["10.0.0.5"]] * 20)
    connected = []

    def fake_connect(self, host, port, timeout=None, local_address=None, socket_options=None):
        connected.append(host)
        raise httpcore.ConnectError("stop here")

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect)
    assert fetch_site_icon("https://www.bank.example", resolve=lambda h: next(answers)) is None
    assert connected == []


def test_ignores_proxy_settings_from_the_environment(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.9:3128")
    connected = []

    def fake_connect(self, host, port, timeout=None, local_address=None, socket_options=None):
        connected.append(host)
        raise httpcore.ConnectError("stop here")

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect)
    fetch_site_icon("https://www.bank.example", resolve=PUBLIC)
    assert "10.0.0.9" not in connected


def test_asks_for_and_only_accepts_uncompressed_responses():
    import gzip
    sent = []

    def handler(request):
        sent.append(request.headers.get("accept-encoding"))
        if request.url.path == "/":
            return httpx.Response(200, text="<html></html>")
        # a gzip "bomb": tiny on the wire, far past MAX_ICON_BYTES once decoded
        return httpx.Response(200, content=gzip.compress(b"\x00" * 5_000_000),
                              headers={"content-encoding": "gzip"})

    c = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    assert fetch_site_icon("https://www.bank.example", client=c, resolve=PUBLIC) is None
    assert sent and set(sent) == {"identity"}

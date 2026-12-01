"""A bank's own site icon, for banks Plaid has no logo for. Best effort, never fatal.

Reads the icon links the bank's homepage declares (largest PNG first), then the standard
/apple-touch-icon.png. Only HTTPS, only public addresses, small downloads, PNGs of at least
48px, and DEADLINE_SECONDS for the whole attempt (it runs inside a sync). Anything else
returns None and the bank keeps its initials.

The public-address check is enforced at connect time by _PublicOnlyBackend: the connection
goes to the very address that was checked, so a DNS answer that changes between the check
and the connect (DNS rebinding) can't steer it to a private one. TLS still verifies the
certificate against the hostname.
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import re
import socket
import struct
import time
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpcore
import httpx

log = logging.getLogger("mintage.branding")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PAGE_BYTES = 1_000_000
MAX_ICON_BYTES = 200_000
MIN_SIDE, MAX_SIDE = 48, 1024
MAX_REDIRECTS = 3
MAX_CANDIDATES = 4
TIMEOUT_SECONDS = 8.0  # per connect / read
DEADLINE_SECONDS = 15.0  # whole fetch_site_icon call
# identity: no compressed bodies, so the byte caps below bound memory (a small gzip body can
# decompress to gigabytes before any size check sees it).
HEADERS = {"user-agent": "Mintage/1.0 (self-hosted)", "accept": "text/html,image/png,*/*",
           "accept-encoding": "identity"}
SIZES_RE = re.compile(r"(\d+)x(\d+)", re.I)

Resolver = Callable[[str], list[str]]
Clock = Callable[[], float]


def _resolve(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


def _public_addresses(host: str, resolve: Resolver) -> list[str]:
    """The host's addresses if every one of them is public, else []."""
    try:
        addrs = resolve(host)
    except (OSError, UnicodeError):
        return []
    try:
        ok = bool(addrs) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs)
    except ValueError:
        return []
    return list(dict.fromkeys(addrs)) if ok else []


def _public(host: str, resolve: Resolver) -> bool:
    return bool(_public_addresses(host, resolve))


class _PublicOnlyBackend(httpcore.SyncBackend):
    """Resolves once, checks, and connects to that same address (no second DNS lookup)."""

    def __init__(self, resolve: Resolver) -> None:
        self._resolve = resolve

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        addrs = _public_addresses(host, self._resolve)
        if not addrs:
            raise httpcore.ConnectError(f"refusing non-public address for {host}")
        last: Exception | None = None
        for addr in addrs:
            try:
                return super().connect_tcp(addr, port, timeout=timeout,
                                           local_address=local_address,
                                           socket_options=socket_options)
            except httpcore.ConnectError as exc:
                last = exc
        raise last  # type: ignore[misc]


class _PinnedTransport(httpx.HTTPTransport):
    def __init__(self, resolve: Resolver) -> None:
        super().__init__(trust_env=False)
        self._pool = httpcore.ConnectionPool(ssl_context=httpx.create_ssl_context(),
                                             network_backend=_PublicOnlyBackend(resolve))


def _client(resolve: Resolver) -> httpx.Client:
    # trust_env=False: no proxy from the environment, which would connect on our behalf.
    return httpx.Client(transport=_PinnedTransport(resolve), follow_redirects=False,
                        trust_env=False)


def _https_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    return p.scheme == "https" and bool(p.hostname)


def _get(client: httpx.Client, url: str, limit: int, resolve: Resolver, deadline: float,
         clock: Clock) -> tuple[str, bytes] | None:
    """GET with manual redirects (each hop re-checked), a byte cap and an overall deadline.
    Returns (final url, body)."""
    for _ in range(MAX_REDIRECTS + 1):
        remaining = deadline - clock()
        if remaining <= 0:
            return None
        if not _https_url(url) or not _public(urlparse(url).hostname, resolve):
            return None
        timeout = httpx.Timeout(min(TIMEOUT_SECONDS, remaining))
        with client.stream("GET", url, headers=HEADERS, timeout=timeout) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers.get("location", ""))
                continue
            if resp.status_code != 200:
                return None
            if resp.headers.get("content-encoding", "identity").strip().lower() not in (
                    "", "identity"):
                # Compressed although we asked for identity. Rejected before reading, so httpx
                # never decompresses anything: with identity, iter_bytes yields the raw bytes.
                return None
            body = b""
            for chunk in resp.iter_bytes():
                body += chunk
                # a trickling server stays under every per-read timeout: cap the total time
                if len(body) > limit or clock() > deadline:
                    return None
            return str(resp.url), body
    return None


class _IconLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[int, str]] = []  # (declared side, href)

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        rel = a.get("rel", "").lower().split()
        href = a.get("href", "")
        kinds = {"icon", "apple-touch-icon", "apple-touch-icon-precomposed"}
        if not href or not kinds & set(rel):
            return
        typ = a.get("type", "").lower()
        if typ and typ != "image/png":
            return
        if not typ and "apple-touch-icon" not in " ".join(rel) and \
                not urlparse(href).path.lower().endswith(".png"):
            return  # a plain rel=icon without type is usually .ico or .svg
        m = SIZES_RE.search(a.get("sizes", ""))
        self.links.append((int(m.group(1)) if m else 0, href))


def _png_side(data: bytes) -> int | None:
    if not data.startswith(PNG_MAGIC) or len(data) < 24 or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return min(width, height)


def fetch_site_icon(site_url: str | None, *, client: httpx.Client | None = None,
                    resolve: Resolver = _resolve, clock: Clock = time.monotonic) -> str | None:
    """Base64 PNG of the bank's icon, or None."""
    if not site_url or not _https_url(site_url):
        return None
    own = client is None
    client = client or _client(resolve)
    deadline = clock() + DEADLINE_SECONDS
    try:
        origin = "https://" + urlparse(site_url).netloc + "/"
        candidates: list[str] = []
        page = _get(client, origin, MAX_PAGE_BYTES, resolve, deadline, clock)
        if page is not None:
            final_url, body = page
            parser = _IconLinks()  # html.parser is lenient: malformed markup doesn't raise
            parser.feed(body.decode("utf-8", "replace"))
            for _, href in sorted(parser.links, key=lambda x: -x[0]):
                candidates.append(urljoin(final_url, href))
            origin = "https://" + urlparse(final_url).netloc + "/"
        candidates.append(urljoin(origin, "/apple-touch-icon.png"))
        for url in list(dict.fromkeys(candidates))[:MAX_CANDIDATES + 1]:
            got = _get(client, url, MAX_ICON_BYTES, resolve, deadline, clock)
            side = _png_side(got[1]) if got else None
            if side is not None and MIN_SIDE <= side <= MAX_SIDE:
                return base64.b64encode(got[1]).decode()
        return None
    except (httpx.HTTPError, httpcore.ConnectError, OSError, ValueError) as exc:
        log.info("site icon fetch failed", extra={"event": "branding",
                                                  "error_code": type(exc).__name__})
        return None
    finally:
        if own:
            client.close()

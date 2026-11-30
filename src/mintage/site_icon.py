"""A bank's own site icon, for banks Plaid has no logo for. Best effort, never fatal.

Reads the icon links the bank's homepage declares (largest PNG first), then the standard
/apple-touch-icon.png. Only HTTPS, only public addresses, small downloads, PNGs of at least
48px. Anything else returns None and the bank keeps its initials.
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import re
import socket
import struct
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

log = logging.getLogger("mintage.branding")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PAGE_BYTES = 1_000_000
MAX_ICON_BYTES = 200_000
MIN_SIDE, MAX_SIDE = 48, 1024
MAX_REDIRECTS = 3
MAX_CANDIDATES = 4
TIMEOUT = httpx.Timeout(8.0)
HEADERS = {"user-agent": "Mintage/1.0 (self-hosted)", "accept": "text/html,image/png,*/*"}
SIZES_RE = re.compile(r"(\d+)x(\d+)", re.I)

Resolver = Callable[[str], list[str]]


def _resolve(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


def _public(host: str, resolve: Resolver) -> bool:
    try:
        addrs = resolve(host)
    except (OSError, UnicodeError):
        return False
    try:
        return bool(addrs) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs)
    except ValueError:
        return False


def _https_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    return p.scheme == "https" and bool(p.hostname)


def _get(client: httpx.Client, url: str, limit: int, resolve: Resolver) -> tuple[str, bytes] | None:
    """GET with manual redirects (each hop re-checked) and a byte cap. Returns (final url, body)."""
    for _ in range(MAX_REDIRECTS + 1):
        if not _https_url(url) or not _public(urlparse(url).hostname, resolve):
            return None
        with client.stream("GET", url, headers=HEADERS, timeout=TIMEOUT) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers.get("location", ""))
                continue
            if resp.status_code != 200:
                return None
            body = b""
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > limit:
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
                    resolve: Resolver = _resolve) -> str | None:
    """Base64 PNG of the bank's icon, or None."""
    if not site_url or not _https_url(site_url):
        return None
    own = client is None
    client = client or httpx.Client(follow_redirects=False)
    try:
        origin = "https://" + urlparse(site_url).netloc + "/"
        candidates: list[str] = []
        page = _get(client, origin, MAX_PAGE_BYTES, resolve)
        if page is not None:
            final_url, body = page
            parser = _IconLinks()  # html.parser is lenient: malformed markup doesn't raise
            parser.feed(body.decode("utf-8", "replace"))
            for _, href in sorted(parser.links, key=lambda x: -x[0]):
                candidates.append(urljoin(final_url, href))
            origin = "https://" + urlparse(final_url).netloc + "/"
        candidates.append(urljoin(origin, "/apple-touch-icon.png"))
        for url in list(dict.fromkeys(candidates))[:MAX_CANDIDATES + 1]:
            got = _get(client, url, MAX_ICON_BYTES, resolve)
            side = _png_side(got[1]) if got else None
            if side is not None and MIN_SIDE <= side <= MAX_SIDE:
                return base64.b64encode(got[1]).decode()
        return None
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.info("site icon fetch failed", extra={"event": "branding",
                                                  "error_code": type(exc).__name__})
        return None
    finally:
        if own:
            client.close()

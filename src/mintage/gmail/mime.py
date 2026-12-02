"""Turns Gmail API message resources (format=full or metadata) into plain values."""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser

HEADER_NAMES = ("from", "to", "cc", "subject", "date")
_CHARSET_RE = re.compile(r'charset="?([\w.:-]+)"?', re.IGNORECASE)


@dataclass(frozen=True)
class Attachment:
    part_id: str
    name: str
    mime_type: str
    size: int


def b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def headers(payload: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in payload.get("headers", []):
        name = str(h.get("name", "")).lower()
        if name in HEADER_NAMES and name not in out:
            out[name] = str(h.get("value", ""))
    return out


def walk(payload: dict) -> Iterator[dict]:
    yield payload
    for child in payload.get("parts", []) or []:
        yield from walk(child)


def charset(part: dict) -> str:
    for h in part.get("headers", []):
        if str(h.get("name", "")).lower() == "content-type":
            m = _CHARSET_RE.search(str(h.get("value", "")))
            if m:
                return m.group(1)
    return "utf-8"


def decode_bytes(raw: bytes, cs: str) -> str:
    try:
        return raw.decode(cs, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _text(part: dict) -> str:
    return decode_bytes(b64url_decode(part.get("body", {}).get("data", "")), charset(part))


class _TextExtractor(HTMLParser):
    SKIP = frozenset({"script", "style", "head", "title", "noscript"})
    BLOCK = frozenset({"p", "div", "br", "tr", "li", "ul", "ol", "table", "blockquote",
                       "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5",
                       "h6"})

    CELL = frozenset({"td", "th"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0
        self._href: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.CELL:
            self.out.append(" ")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self._href = href if href.startswith(("http://", "https://")) else None

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.CELL:
            self.out.append(" ")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a" and self._href:
            self.out.append(f" ({self._href})")
            self._href = None

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in "".join(parser.out).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _body_parts(payload: dict, mime_type: str) -> list[dict]:
    return [p for p in walk(payload) if p.get("mimeType") == mime_type and not p.get("filename")]


def body_text(payload: dict) -> str:
    plain = "\n\n".join(_text(p) for p in _body_parts(payload, "text/plain")).strip()
    if plain:
        return plain
    html = _body_parts(payload, "text/html")
    if html:
        return "\n\n".join(html_to_text(_text(p)) for p in html).strip()
    return ""


def attachments(payload: dict) -> list[Attachment]:
    return [Attachment(str(p.get("partId", "")), str(p["filename"]),
                       str(p.get("mimeType", "")).lower(),
                       int(p.get("body", {}).get("size", 0) or 0))
            for p in walk(payload) if p.get("filename")]


def find_part(payload: dict, part_id: str) -> dict | None:
    return next((p for p in walk(payload) if str(p.get("partId", "")) == part_id), None)

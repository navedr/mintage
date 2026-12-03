"""Turns Gmail API message resources (format=full or metadata) into plain values."""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from html.parser import HTMLParser

HEADER_NAMES = ("from", "to", "cc", "subject", "date")
_CHARSET_RE = re.compile(r'charset="?([\w.:-]+)"?', re.IGNORECASE)
MAX_DEPTH = 50     # real mail nests a handful of levels; deeper is hostile
MAX_PARTS = 1000
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_LENGTH_RE = re.compile(r"^(-?[0-9]*\.?[0-9]+)(px|pt|em|rem|%|vh|vw)?$")
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                   "source", "track", "wbr"})
# Elements whose end tag is optional, and the start tags that implicitly close each one.
_P_CLOSERS = frozenset({"p", "div", "table", "ul", "ol", "dl", "blockquote", "section",
                        "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
                        "pre", "form", "hr", "address", "aside", "nav", "main", "figure"})
_IMPLICIT_CLOSERS = {"p": _P_CLOSERS, "li": frozenset({"li"}), "dt": frozenset({"dt", "dd"}),
                     "dd": frozenset({"dt", "dd"}), "td": frozenset({"td", "th", "tr"}),
                     "th": frozenset({"td", "th", "tr"}), "tr": frozenset({"tr"}),
                     "option": frozenset({"option"})}


class MalformedMessage(ValueError):
    """The message structure is not something Gmail would send (too deep or too many parts)."""


@dataclass(frozen=True)
class Body:
    text: str
    hidden_text_removed: bool = False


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
    """Every part, depth first in document order. Iterative, with depth and count caps."""
    stack: list[tuple[dict, int]] = [(payload, 0)]
    seen = 0
    while stack:
        part, depth = stack.pop()
        if not isinstance(part, dict):
            raise MalformedMessage("part is not an object")
        if depth > MAX_DEPTH:
            raise MalformedMessage("parts nested too deeply")
        seen += 1
        if seen > MAX_PARTS:
            raise MalformedMessage("too many parts")
        yield part
        children = part.get("parts") or []
        if not isinstance(children, list):
            raise MalformedMessage("parts is not a list")
        stack.extend((child, depth + 1) for child in reversed(children))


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
    except (LookupError, ValueError):  # unknown charset, or one like idna that can't "replace"
        return raw.decode("utf-8", errors="replace")


# Fetches a body that Gmail stored by reference (body.attachmentId instead of body.data).
BodyFetcher = Callable[[str], bytes]
TOO_LARGE_NOTE = "[This part of the message is too large for Mintage to read.]"


def _text(part: dict, fetch: BodyFetcher | None = None, max_bytes: int | None = None) -> str:
    body = part.get("body") or {}
    data = body.get("data")
    if not data and body.get("attachmentId") and fetch is not None:
        if max_bytes is not None and int(body.get("size", 0) or 0) > max_bytes:
            return TOO_LARGE_NOTE
        raw = fetch(str(body["attachmentId"]))
        if max_bytes is not None and len(raw) > max_bytes:
            return TOO_LARGE_NOTE
        return decode_bytes(raw, charset(part))
    return decode_bytes(b64url_decode(data or ""), charset(part))


def _zero(value: str) -> bool:
    m = _CSS_LENGTH_RE.match(value)
    return bool(m) and float(m.group(1)) <= 0


def _hidden(attrs: dict[str, str | None]) -> bool:
    """Whether inline markup hides this element from a person reading the email.

    Preheaders and other hidden text are a common place to plant instructions for an AI
    reader, so hidden elements are dropped. CSS escapes and stylesheet rules are not decoded:
    this catches the inline tricks mail actually uses, not every way CSS can hide text.
    """
    if "hidden" in attrs:
        return True
    style = _CSS_COMMENT_RE.sub("", attrs.get("style") or "").lower()
    decls: dict[str, str] = {}
    for decl in style.split(";"):
        name, sep, value = decl.partition(":")
        if sep:
            decls[name.strip()] = re.sub(r"\s*!important\s*$", "", value.strip())
    if decls.get("display") == "none" or decls.get("visibility") in ("hidden", "collapse"):
        return True
    if any(_zero(decls.get(k, "x")) for k in ("opacity", "font-size")):
        return True
    clipped = decls.get("overflow") == "hidden"
    return clipped and any(_zero(decls.get(k, "x"))
                           for k in ("height", "max-height", "width", "max-width"))


class _TextExtractor(HTMLParser):
    SKIP = frozenset({"script", "style", "head", "title", "noscript", "template"})
    BLOCK = frozenset({"p", "div", "tr", "li", "ul", "ol", "table", "blockquote",
                       "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5",
                       "h6"})

    CELL = frozenset({"td", "th"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.hidden_text_removed = False
        self._skip = 0
        self._hide_tag: str | None = None  # the hidden element we are inside, if any
        self._hide_open: list[str] = []    # non-void elements opened inside it, still open
        self._href: str | None = None
        self._href_start = 0

    def handle_startendtag(self, tag, attrs):
        # Browsers ignore the "/" in <div/>: only void elements close themselves.
        self.handle_starttag(tag, attrs)
        if tag in _VOID:
            self.handle_endtag(tag)

    def handle_starttag(self, tag, attrs):
        if self._hide_tag is not None:
            if (not self._hide_open
                    and tag in _IMPLICIT_CLOSERS.get(self._hide_tag, frozenset())):
                self._hide_tag = None  # e.g. <p hidden>x<p>: the new <p> closes the hidden one
            else:
                if tag not in _VOID:
                    # an optional-end sibling closes its predecessor inside the hidden element
                    if (self._hide_open
                            and tag in _IMPLICIT_CLOSERS.get(self._hide_open[-1], frozenset())):
                        self._hide_open.pop()
                    self._hide_open.append(tag)
                return
        attr_map = dict(attrs)
        if _hidden(attr_map) and tag not in _VOID:
            self._hide_tag, self._hide_open = tag, []
        elif tag in self.SKIP:
            self._skip += 1
        elif tag == "br":
            self.out.append("\n")
        elif tag in self.CELL:
            self.out.append(" ")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a":
            href = attr_map.get("href") or ""
            self._href = href if href.startswith(("http://", "https://")) else None
            self._href_start = len(self.out)

    def handle_endtag(self, tag):
        if self._hide_tag is not None:
            if tag in self._hide_open:  # close it and anything left open inside it
                del self._hide_open[len(self._hide_open) - 1 - self._hide_open[::-1].index(tag):]
            elif tag == self._hide_tag:
                # Elements with optional end tags close implicitly; any other open element
                # means this end tag is a stray one that browsers ignore, so stay hidden.
                while self._hide_open and self._hide_open[-1] in _IMPLICIT_CLOSERS:
                    self._hide_open.pop()
                if not self._hide_open:
                    self._hide_tag = None
            return
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.CELL:
            self.out.append(" ")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a" and self._href:
            # A link with no text (a tracking pixel or bare image link) adds nothing to read.
            if "".join(self.out[self._href_start:]).strip():
                self.out.append(f" ({self._href})")
            self._href = None

    def handle_data(self, data):
        if self._hide_tag is not None:
            if data.strip():
                self.hidden_text_removed = True
        elif not self._skip:
            self.out.append(data)


def html_text(html: str) -> Body:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in "".join(parser.out).splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return Body(text, parser.hidden_text_removed)


def html_to_text(html: str) -> str:
    return html_text(html).text


def _body_parts(payload: dict, mime_type: str) -> list[dict]:
    return [p for p in walk(payload) if p.get("mimeType") == mime_type and not p.get("filename")]


def body(payload: dict, fetch: BodyFetcher | None = None, max_bytes: int | None = None) -> Body:
    """The message body as plain text: text/plain parts, else text/html parts converted."""
    plain = "\n\n".join(_text(p, fetch, max_bytes)
                         for p in _body_parts(payload, "text/plain")).strip()
    if plain:
        return Body(plain)
    converted = [html_text(_text(p, fetch, max_bytes)) for p in _body_parts(payload, "text/html")]
    return Body("\n\n".join(b.text for b in converted).strip(),
                any(b.hidden_text_removed for b in converted))


def body_text(payload: dict) -> str:
    return body(payload).text


def attachments(payload: dict) -> list[Attachment]:
    return [Attachment(str(p.get("partId", "")), str(p["filename"]),
                       str(p.get("mimeType", "")).lower(),
                       int(p.get("body", {}).get("size", 0) or 0))
            for p in walk(payload) if p.get("filename")]


def find_part(payload: dict, part_id: str) -> dict | None:
    return next((p for p in walk(payload) if str(p.get("partId", "")) == part_id), None)

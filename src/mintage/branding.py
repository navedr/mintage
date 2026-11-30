"""Bank logos and brand colors from Plaid's institution metadata. Best effort, never fatal."""

from __future__ import annotations

import base64
import binascii
import logging
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import Engine

from mintage import site_icon
from mintage.clock import iso, parse_iso
from mintage.plaid_gateway import PlaidError
from mintage.store import repo

log = logging.getLogger("mintage.branding")
MAX_LOGO_BYTES = 200_000
RECHECK_AFTER = timedelta(days=30)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")


def clean_branding(inst: dict) -> tuple[str | None, str | None, str | None]:
    logo = inst.get("logo")
    if isinstance(logo, str) and len(logo) <= MAX_LOGO_BYTES * 4 // 3 + 4:
        try:
            raw = base64.b64decode(logo, validate=True)
        except (binascii.Error, ValueError):
            raw = b""
        logo = logo if raw.startswith(PNG_MAGIC) and len(raw) <= MAX_LOGO_BYTES else None
    else:
        logo = None
    color = inst.get("primary_color")
    color = color.upper() if isinstance(color, str) and COLOR_RE.fullmatch(color) else None
    url = inst.get("url")
    try:
        ok = isinstance(url, str) and urlparse(url).scheme in ("http", "https")
    except ValueError:
        ok = False
    url = url if ok else None
    return logo, color, url


def refresh_branding(engine: Engine, gateway, item_id: int, now: datetime) -> bool:
    with engine.connect() as conn:
        item = repo.get_item(conn, item_id)
    if item is None or item.removed_at is not None or not item.institution_id:
        return False
    if item.branding_checked_at and now - parse_iso(item.branding_checked_at) < RECHECK_AFTER:
        return False
    try:
        fetched = clean_branding(gateway.get_institution(item.institution_id))
    except Exception as exc:  # Plaid or malformed data: keep what we have, retry in 30 days
        code = exc.error_code if isinstance(exc, PlaidError) else type(exc).__name__
        log.info("no institution metadata", extra={"event": "branding", "item_id": item_id,
                                                   "error_code": code})
        fetched = None
    if fetched is not None and fetched[0] is None and fetched[2]:
        # Plaid has no logo for this bank: try the icon its own website declares.
        icon = site_icon.fetch_site_icon(fetched[2])
        # Neither source had one this time: keep whatever logo we already had.
        fetched = (icon or item.logo_png_b64, fetched[1], fetched[2])
    with engine.begin() as conn:
        if fetched is None:
            repo.stamp_branding_checked(conn, item_id, iso(now))
        else:
            logo, color, url = fetched
            repo.set_item_branding(conn, item_id, logo_png_b64=logo, brand_color=color,
                                   institution_url=url, checked_at=iso(now))
    return True

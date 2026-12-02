"""Read-only Gmail operations across every visible connected account (the tools' logic).

IDs given to Claude are "<email_account_id>:<gmail_id>". Attachment ids are MIME part ids,
because Gmail issues a new attachmentId on every messages.get.
"""

from __future__ import annotations

import base64
import binascii
import html
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography.fernet import InvalidToken
from sqlalchemy import Engine

from mintage.clock import iso
from mintage.crypto import TokenCipher
from mintage.gmail import mime
from mintage.gmail.gateway import GoogleError, NeedsReconnect, Unauthorized
from mintage.gmail.pdf_extract import extract_pdf_text
from mintage.store import email_repo

log = logging.getLogger("mintage.gmail")

SEARCH_DEFAULT, SEARCH_MAX, QUERY_MAX = 20, 50, 500
BODY_WINDOW, THREAD_BODY_WINDOW, THREAD_MAX = 20_000, 5_000, 50
LABELS_MAX = 100
ATTACHMENT_MAX_BYTES = 15 * 1024 * 1024
TOKEN_MARGIN_SECONDS = 60
WORKERS = 8
RECONNECT = "Reconnect it in Mintage admin → Settings → Email (/admin/settings/email)."
NO_ACCOUNTS = "No Gmail accounts are connected. Connect one at /admin/settings/email."
CURSOR_MAX = 4096
ID_RE = re.compile(r"^(\d{1,9}):([A-Za-z0-9_-]{1,64})$")
PART_RE = re.compile(r"^[0-9][0-9.]{0,31}$")


class EmailInputError(ValueError):
    """Bad input from the caller; the message says how to fix it."""


class EmailUnavailable(Exception):
    """Gmail couldn't answer; the message says why."""


@dataclass(frozen=True)
class Account:
    id: int
    address: str
    refresh_token_enc: str


def _join(warnings: list[str]) -> str | None:
    return " ".join(dict.fromkeys(warnings)) or None


def _date(msg: dict) -> str | None:
    try:
        return iso(datetime.fromtimestamp(int(msg["internalDate"]) / 1000, UTC))
    except (KeyError, ValueError, TypeError):
        return None


def _reconnect_text(address: str) -> str:
    return f"{address} needs reconnecting. {RECONNECT}"


class EmailService:
    def __init__(self, engine: Engine, gateway, cipher: TokenCipher, *,
                 clock: Callable[[], float] = time.monotonic,
                 pdf_extractor: Callable[[bytes], str | None] = extract_pdf_text) -> None:
        self._engine = engine
        self._gw = gateway
        self._cipher = cipher
        self._clock = clock
        self._pdf = pdf_extractor
        self._tokens: dict[int, tuple[str, float]] = {}
        self._lock = threading.Lock()

    # ---- accounts and tokens ------------------------------------------------

    def _scope(self, address: str | None) -> tuple[list[Account], list[str], bool]:
        """(usable accounts, warnings, any visible account exists)."""
        with self._engine.connect() as conn:
            rows = email_repo.visible_accounts(conn)
        any_visible = bool(rows)
        if address is not None:
            wanted = str(address).strip().lower()
            rows = [r for r in rows if r["address"] == wanted]
            if not rows:
                raise EmailInputError("account must be the address of a connected Gmail account"
                                      " that is visible to Claude (see list_labels).")
        usable = [Account(r["id"], r["address"], r["refresh_token_enc"]) for r in rows
                  if r["status"] == "ok" and r["refresh_token_enc"]]
        warnings = [_reconnect_text(r["address"]) for r in rows if r["status"] != "ok"]
        return usable, warnings, any_visible

    def _resolve(self, message_id: str) -> tuple[Account, str]:
        m = ID_RE.fullmatch(message_id if isinstance(message_id, str) else "")
        if not m:
            raise EmailInputError("id must be a message id from search_email, like '3:18c2f0a1b'.")
        with self._engine.connect() as conn:
            row = email_repo.get_active(conn, int(m.group(1)))
        if row is None or row["hidden"]:
            raise EmailInputError("That id belongs to a Gmail account that isn't connected or"
                                  " is hidden from Claude.")
        if row["status"] != "ok" or not row["refresh_token_enc"]:
            raise EmailUnavailable(_reconnect_text(row["address"]))
        return Account(row["id"], row["address"], row["refresh_token_enc"]), m.group(2)

    def _token(self, acct: Account, *, force: bool = False) -> str:
        now = self._clock()
        with self._lock:
            cached = self._tokens.get(acct.id)
        if cached and not force and cached[1] > now + TOKEN_MARGIN_SECONDS:
            return cached[0]
        try:
            refresh_token = self._cipher.decrypt(acct.refresh_token_enc)
        except InvalidToken:
            raise NeedsReconnect("token_unreadable") from None
        token, ttl = self._gw.refresh(refresh_token)
        with self._lock:
            self._tokens[acct.id] = (token, now + ttl)
        return token

    def _call(self, acct: Account, fn, *args, **kwargs):
        try:
            return fn(self._token(acct), *args, **kwargs)
        except Unauthorized:
            return fn(self._token(acct, force=True), *args, **kwargs)

    def _mark_reconnect(self, acct: Account, code: str) -> None:
        with self._lock:
            self._tokens.pop(acct.id, None)
        with self._engine.begin() as conn:
            email_repo.set_status(conn, acct.id, "needs_reconnect", code)
        log.warning("gmail account needs reconnecting",
                    extra={"event": "gmail", "email_account_id": acct.id, "error_code": code})

    def _one(self, acct: Account, fn, *args, **kwargs):
        """A call for one account; failures become EmailInputError/EmailUnavailable."""
        try:
            return self._call(acct, fn, *args, **kwargs)
        except NeedsReconnect as exc:
            self._mark_reconnect(acct, exc.code)
            raise EmailUnavailable(_reconnect_text(acct.address)) from None
        except GoogleError as exc:
            if exc.code == "not_found":
                raise EmailInputError("Gmail has no message with that id; it may have been"
                                      " deleted.") from None
            log.warning("gmail call failed", extra={"event": "gmail", "email_account_id": acct.id,
                                                    "error_code": exc.code})
            raise EmailUnavailable(f"Gmail didn't answer for {acct.address} ({exc.code})."
                                   " Try again shortly.") from None

    def _each(self, accounts: list[Account], fn,
              reconnect: set[int] | None = None) -> tuple[dict[int, object], list[str]]:
        """fn(account) for every account in parallel; failures become warnings.

        Ids of accounts that need reconnecting are added to `reconnect` when given.
        """
        results: dict[int, object] = {}
        warnings: list[str] = []
        if not accounts:
            return results, warnings
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(accounts))) as pool:
            futures = [(a, pool.submit(fn, a)) for a in accounts]
            for acct, fut in futures:
                try:
                    results[acct.id] = fut.result()
                except NeedsReconnect as exc:
                    self._mark_reconnect(acct, exc.code)
                    if reconnect is not None:
                        reconnect.add(acct.id)
                    warnings.append(_reconnect_text(acct.address))
                except GoogleError as exc:
                    log.warning("gmail call failed", extra={
                        "event": "gmail", "email_account_id": acct.id, "error_code": exc.code})
                    warnings.append(f"{acct.address}: Gmail didn't answer ({exc.code}), so its"
                                    " results are missing.")
        if not results:
            raise EmailUnavailable(" ".join(warnings))
        return results, warnings

    # ---- shaping --------------------------------------------------------------

    def _summary(self, acct: Account, msg: dict) -> dict:
        h = mime.headers(msg.get("payload", {}))
        return {"id": f"{acct.id}:{msg['id']}", "account": acct.address,
                "from": h.get("from"), "to": h.get("to"), "subject": h.get("subject"),
                "date": _date(msg), "snippet": html.unescape(msg.get("snippet", "")),
                "labels": list(msg.get("labelIds", []))}

    def _full(self, acct: Account, msg: dict, *, window: int, offset: int = 0) -> dict:
        payload = msg.get("payload", {})
        h = mime.headers(payload)
        body = mime.body_text(payload)
        chunk = body[offset:offset + window]
        end = offset + len(chunk)
        return {"id": f"{acct.id}:{msg['id']}", "thread_id": f"{acct.id}:{msg.get('threadId')}",
                "account": acct.address, "from": h.get("from"), "to": h.get("to"),
                "cc": h.get("cc"), "subject": h.get("subject"), "date": _date(msg),
                "labels": list(msg.get("labelIds", [])), "body": chunk,
                "body_truncated": end < len(body),
                "next_offset": end if end < len(body) else None,
                "attachments": [{"attachment_id": a.part_id, "name": a.name,
                                 "type": a.mime_type, "size": a.size}
                                for a in mime.attachments(payload)]}

    # ---- cursor ---------------------------------------------------------------

    @staticmethod
    def _encode_cursor(state: dict, query: str, account: str | None) -> str:
        raw = json.dumps({"q": query, "a": account, "s": state}, separators=(",", ":"))
        return base64.urlsafe_b64encode(raw.encode()).decode()

    @staticmethod
    def _decode_cursor(cursor: str, query: str, account: str | None,
                       usable: set[str]) -> dict[str, list]:
        bad = EmailInputError("cursor doesn't belong to this search (or an account changed);"
                              " search again without it.")
        if not isinstance(cursor, str) or len(cursor) > CURSOR_MAX:
            raise bad
        try:
            data = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        except (ValueError, binascii.Error, UnicodeDecodeError, RecursionError):
            raise bad from None
        if not isinstance(data, dict) or data.get("q") != query or data.get("a") != account:
            raise bad
        state = data.get("s")
        if not isinstance(state, dict):
            raise bad
        for value in state.values():
            if (not isinstance(value, list) or len(value) != 3
                    or not (value[0] is None or isinstance(value[0], str))
                    or not isinstance(value[1], int) or not isinstance(value[2], int)
                    or not 0 <= value[1] < value[2] <= SEARCH_MAX):
                raise bad
        # Accounts that are no longer usable (reconnect needed, hidden, removed) just drop out.
        return {k: v for k, v in state.items() if k in usable}

    # ---- operations -------------------------------------------------------------

    def search(self, *, query: str, account: str | None = None, limit: int = SEARCH_DEFAULT,
               cursor: str | None = None) -> dict:
        if not isinstance(query, str) or not query.strip() or len(query) > QUERY_MAX:
            raise EmailInputError("query must be 1-500 characters of Gmail search syntax.")
        if not isinstance(limit, int) or not 1 <= limit <= SEARCH_MAX:
            raise EmailInputError("limit must be between 1 and 50.")
        accounts, warnings, any_visible = self._scope(account)
        if not any_visible:
            return {"messages": [], "next_cursor": None, "warning": NO_ACCOUNTS}
        usable = {str(a.id) for a in accounts}
        state = (self._decode_cursor(cursor, query, account, usable) if cursor
                 else {str(a.id): [None, 0, limit] for a in accounts})
        active = [a for a in accounts if str(a.id) in state]

        def fetch(acct: Account) -> dict:
            page_token, skip, size = state[str(acct.id)]
            listing = self._call(acct, self._gw.list_messages, query=query, max_results=size,
                                 page_token=page_token)
            refs = listing.get("messages", []) or []
            wanted = refs[skip:skip + limit]

            def meta(ref: dict) -> dict | None:
                try:
                    return self._call(acct, self._gw.get_message, ref["id"], fmt="metadata")
                except GoogleError as exc:
                    if exc.code == "not_found":  # deleted between list and get
                        return None
                    raise

            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                fetched = list(pool.map(meta, wanted))
            # (position in this page's refs, message); deleted messages leave gaps
            metas = [(i, m) for i, m in enumerate(fetched) if m is not None]
            return {"metas": metas, "fetched": len(wanted), "on_page": len(refs),
                    "next": listing.get("nextPageToken"), "page_token": page_token,
                    "skip": skip, "size": size}

        reconnect: set[int] = set()
        results, failed = self._each(active, fetch, reconnect) if active else ({}, [])
        ranked = sorted(((a, m, i) for a in active if a.id in results
                         for i, m in results[a.id]["metas"]),
                        key=lambda t: int(t[1].get("internalDate", 0) or 0),
                        reverse=True)[:limit]
        merged = [(a, m) for a, m, _ in ranked]
        # Refs consumed per account: all it fetched, unless the merge cut some of its messages
        # off, in which case up to and including its last message shown.
        shown: dict[int, list[int]] = {}
        for a, _, i in ranked:
            shown.setdefault(a.id, []).append(i)
        used: dict[int, int] = {}
        for acct in active:
            r = results.get(acct.id)
            if r is not None:
                idx = shown.get(acct.id, [])
                used[acct.id] = (r["fetched"] if len(idx) == len(r["metas"])
                                 else max(idx, default=-1) + 1)
        new_state: dict[str, list] = {}
        for acct in active:
            r = results.get(acct.id)
            if r is None:  # failed this time: keep its place, unless it needs reconnecting
                if acct.id not in reconnect:
                    new_state[str(acct.id)] = state[str(acct.id)]
                continue
            consumed = r["skip"] + used.get(acct.id, 0)
            if consumed < r["on_page"]:
                new_state[str(acct.id)] = [r["page_token"], consumed, r["size"]]
            elif r["next"]:
                new_state[str(acct.id)] = [r["next"], 0, limit]
        return {"messages": [self._summary(a, m) for a, m in merged],
                "next_cursor": self._encode_cursor(new_state, query, account) if new_state
                else None,
                "warning": _join(warnings + failed)}

    def read_email(self, *, id: str, offset: int = 0) -> dict:  # noqa: A002 - tool parameter
        if not isinstance(offset, int) or offset < 0:
            raise EmailInputError("offset must be 0 or more.")
        acct, gid = self._resolve(id)
        msg = self._one(acct, self._gw.get_message, gid, fmt="full")
        return {**self._full(acct, msg, window=BODY_WINDOW, offset=offset), "warning": None}

    def read_thread(self, *, id: str) -> dict:  # noqa: A002
        acct, gid = self._resolve(id)
        meta = self._one(acct, self._gw.get_message, gid, fmt="metadata")
        thread = self._one(acct, self._gw.get_thread, str(meta.get("threadId") or gid))
        messages = sorted(thread.get("messages", []) or [],
                          key=lambda m: int(m.get("internalDate", 0) or 0))
        shown = messages[-THREAD_MAX:]
        warning = (f"Showing the last {THREAD_MAX} of {len(messages)} messages."
                   if len(messages) > THREAD_MAX else None)
        return {"thread_id": f"{acct.id}:{thread.get('id', gid)}", "account": acct.address,
                "messages": [self._full(acct, m, window=THREAD_BODY_WINDOW) for m in shown],
                "warning": warning}

    def list_labels(self, *, account: str | None = None) -> dict:
        accounts, warnings, any_visible = self._scope(account)
        if not any_visible:
            return {"accounts": [], "warning": NO_ACCOUNTS}

        def labels(acct: Account) -> list[dict]:
            def label(lb: dict) -> dict | None:
                try:
                    return self._call(acct, self._gw.get_label, lb["id"])
                except GoogleError as exc:
                    if exc.code == "not_found":  # deleted since the listing
                        return None
                    raise

            listing = (self._call(acct, self._gw.list_labels).get("labels", []) or [])[:LABELS_MAX]
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                details = list(pool.map(label, listing))
            return [{"name": d.get("name"), "type": d.get("type"),
                     "unread": d.get("messagesUnread"), "total": d.get("messagesTotal")}
                    for d in details if d is not None]

        results, failed = self._each(accounts, labels) if accounts else ({}, [])
        return {"accounts": [{"account": a.address, "labels": results[a.id]}
                             for a in accounts if a.id in results],
                "warning": _join(warnings + failed)}

    def read_attachment(self, *, id: str, attachment_id: str, offset: int = 0) -> dict:  # noqa: A002
        if not isinstance(offset, int) or offset < 0:
            raise EmailInputError("offset must be 0 or more.")
        if not isinstance(attachment_id, str) or not PART_RE.fullmatch(attachment_id):
            raise EmailInputError("attachment_id must be one listed by read_email.")
        acct, gid = self._resolve(id)
        msg = self._one(acct, self._gw.get_message, gid, fmt="full")
        part = mime.find_part(msg.get("payload", {}), attachment_id)
        if part is None or not part.get("filename"):
            raise EmailInputError("That message has no attachment with that attachment_id.")
        mime_type = str(part.get("mimeType", "")).lower()
        body = part.get("body", {}) or {}
        info = {"id": id, "attachment_id": attachment_id, "name": part["filename"],
                "type": mime_type, "size": int(body.get("size", 0) or 0)}

        def no_text(reason: str) -> dict:
            return {**info, "text": None, "reason": reason, "next_offset": None,
                    "warning": None}

        if mime_type != "application/pdf" and not mime_type.startswith("text/"):
            return no_text("Mintage only reads text from PDF and text attachments.")
        if info["size"] > ATTACHMENT_MAX_BYTES:
            return no_text("The attachment is larger than 15 MB.")
        data = (self._one(acct, self._gw.get_attachment, gid, body["attachmentId"]).get("data", "")
                if body.get("attachmentId") else body.get("data", ""))
        raw = mime.b64url_decode(data or "")
        if len(raw) > ATTACHMENT_MAX_BYTES:
            return no_text("The attachment is larger than 15 MB.")
        if mime_type == "application/pdf":
            text = self._pdf(raw)
        else:
            text = mime.decode_bytes(raw, mime.charset(part))
            if mime_type == "text/html":
                text = mime.html_to_text(text)
        if text is None:
            return no_text("Mintage could not extract text from this file.")
        chunk = text[offset:offset + BODY_WINDOW]
        end = offset + len(chunk)
        return {**info, "text": chunk, "reason": None,
                "next_offset": end if end < len(text) else None, "warning": None}

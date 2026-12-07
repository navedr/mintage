import base64
import json
import threading
import time

import pytest

from mintage.gmail import mime
from mintage.gmail.gateway import GoogleError, Unauthorized
from mintage.gmail.service import EmailInputError, EmailService, EmailUnavailable
from mintage.store import email_repo
from tests.gmail_fakes import FakeGoogle, gmsg

NOW = "2026-12-02T00:00:00+00:00"


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def ids(engine, cipher, google):
    """Two connected accounts: a (3 messages) and b (2 messages), interleaved in time."""
    out = {}
    with engine.begin() as c:
        for name in ("a", "b"):
            out[name] = email_repo.upsert_account(
                c, address=f"{name}@example.com", refresh_token_enc=cipher.encrypt(f"rt-{name}"),
                now=NOW)
    google.mailboxes["rt-a"] = [gmsg("a3", ts=5000, subject="Invoice 3"),
                                gmsg("a2", ts=3000, subject="Invoice 2"),
                                gmsg("a1", ts=1000, subject="Invoice 1")]
    google.mailboxes["rt-b"] = [gmsg("b2", ts=4000, subject="Invoice B2"),
                                gmsg("b1", ts=2000, subject="Invoice B1")]
    return out


@pytest.fixture
def svc(engine, cipher, google, ids):
    return EmailService(engine, google, cipher, pdf_extractor=lambda data: f"PDF[{len(data)}]")


def short(result):
    return [m["id"].split(":")[1] for m in result["messages"]]


def test_no_accounts(engine, cipher, google):
    out = EmailService(engine, google, cipher).search(query="x")
    assert out["messages"] == [] and "No Gmail accounts" in out["warning"]


def test_search_merges_accounts_newest_first(svc, ids):
    out = svc.search(query="invoice")
    assert short(out) == ["a3", "b2", "a2", "b1", "a1"]
    first = out["messages"][0]
    assert first["id"] == f"{ids['a']}:a3" and first["account"] == "a@example.com"
    assert first["subject"] == "Invoice 3" and first["date"] == "1970-01-01T00:00:05+00:00"
    assert out["next_cursor"] is None and out["warning"] is None


def test_cursor_pages_without_gaps_or_repeats(svc):
    seen = []
    cursor = None
    for _ in range(5):
        out = svc.search(query="invoice", limit=2, cursor=cursor)
        seen += short(out)
        cursor = out["next_cursor"]
        if cursor is None:
            break
    assert seen == ["a3", "b2", "a2", "b1", "a1"]


def test_cursor_must_match_the_search(svc):
    cursor = svc.search(query="invoice", limit=1)["next_cursor"]
    with pytest.raises(EmailInputError, match="cursor"):
        svc.search(query="other", limit=1, cursor=cursor)
    with pytest.raises(EmailInputError, match="cursor"):
        svc.search(query="invoice", cursor="not-base64!")
    for bad_shape in ({"999": "x"}, {"999": [None, 5, 1]}, {"999": [None, 0, 99]}, []):
        forged = base64.urlsafe_b64encode(json.dumps(
            {"q": "invoice", "a": None, "s": bad_shape}).encode()).decode()
        with pytest.raises(EmailInputError, match="cursor"):
            svc.search(query="invoice", cursor=forged)


def test_cursor_for_unknown_account_is_exhausted(svc):
    forged = base64.urlsafe_b64encode(json.dumps(
        {"q": "invoice", "a": None, "s": {"999": [None, 0, 1]}}).encode()).decode()
    out = svc.search(query="invoice", cursor=forged)
    assert out["messages"] == [] and out["next_cursor"] is None


def test_non_string_and_oversized_cursors_are_rejected(svc):
    for bad in (123, ["x"], "A" * 4097):
        with pytest.raises(EmailInputError, match="cursor"):
            svc.search(query="invoice", cursor=bad)
    deep = base64.urlsafe_b64encode(("[" * 100_000).encode()).decode()
    assert len(deep) > 4096
    with pytest.raises(EmailInputError, match="cursor"):
        svc.search(query="invoice", cursor=deep)
    nested = base64.urlsafe_b64encode(("[" * 1500 + "]" * 1500).encode()).decode()
    assert len(nested) <= 4096
    with pytest.raises(EmailInputError, match="cursor"):
        svc.search(query="invoice", cursor=nested)


def test_account_that_breaks_mid_pagination_drops_out(engine, cipher, google, ids):
    now = [0.0]
    svc = EmailService(engine, google, cipher, clock=lambda: now[0])
    first = svc.search(query="invoice", limit=2)
    assert short(first) == ["a3", "b2"]
    google.revoked.add("rt-b")
    now[0] += 10_000  # cached access tokens expire, so b must refresh and fails
    second = svc.search(query="invoice", limit=2, cursor=first["next_cursor"])
    assert short(second) == ["a2"]
    assert "b@example.com needs reconnecting" in second["warning"]
    last = svc.search(query="invoice", limit=2, cursor=second["next_cursor"])
    assert short(last) == ["a1"] and last["next_cursor"] is None
    # a cursor minted before b was marked broken still works afterwards
    again = svc.search(query="invoice", limit=2, cursor=first["next_cursor"])
    assert short(again) == ["a2"]
    assert "b@example.com needs reconnecting" in again["warning"]


def test_unreadable_stored_token_follows_reconnect_path(engine, cipher, google, ids):
    with engine.begin() as c:
        email_repo.upsert_account(c, address="c@example.com", refresh_token_enc="garbage", now=NOW)
    svc = EmailService(engine, google, cipher)
    out = svc.search(query="invoice")
    assert short(out) == ["a3", "b2", "a2", "b1", "a1"]
    assert "c@example.com needs reconnecting" in out["warning"]
    with engine.connect() as c:
        row = [r for r in email_repo.visible_accounts(c) if r["address"] == "c@example.com"][0]
    assert row["status"] == "needs_reconnect" and row["error_code"] == "token_unreadable"


def test_message_deleted_between_list_and_get_is_skipped(svc, google, ids):
    real = google.list_messages

    def with_ghost(token, *, max_results, **kw):
        # a page holds max_results refs, one of which was deleted since
        out = real(token, max_results=max_results - 1, **kw)
        out["messages"] = [{"id": "ghost", "threadId": "ghost"}, *out["messages"]]
        return out

    google.list_messages = with_ghost
    out = svc.search(query="invoice", limit=5)
    assert short(out) == ["a3", "b2", "a2", "b1", "a1"]
    assert out["warning"] is None


def test_ghost_message_does_not_cause_repeats_across_pages(svc, google):
    real = google.list_messages

    def with_ghost(token, *, max_results, **kw):
        # a page holds max_results refs, one of which was deleted since
        out = real(token, max_results=max_results - 1, **kw)
        out["messages"] = [{"id": "ghost", "threadId": "ghost"}, *out["messages"]]
        return out

    google.list_messages = with_ghost
    seen, cursor = [], None
    for _ in range(10):
        out = svc.search(query="invoice", limit=2, cursor=cursor)
        seen += short(out)
        cursor = out["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == ["a1", "a2", "a3", "b1", "b2"] and len(seen) == 5


def test_label_deleted_since_listing_is_skipped(svc, google):
    real = google.get_label
    from mintage.gmail.gateway import GoogleError

    def get_label(token, label_id):
        if label_id == "Label_1":
            raise GoogleError("not_found", 404)
        return real(token, label_id)

    google.get_label = get_label
    out = svc.list_labels()
    assert [lb["name"] for lb in out["accounts"][0]["labels"]] == ["INBOX"]
    assert out["warning"] is None


def test_account_filter_and_hidden_accounts(svc, engine, ids):
    assert short(svc.search(query="invoice", account="B@example.com")) == ["b2", "b1"]
    with engine.begin() as c:
        email_repo.set_hidden(c, ids["b"], True)
    assert short(svc.search(query="invoice")) == ["a3", "a2", "a1"]
    with pytest.raises(EmailInputError, match="account"):
        svc.search(query="invoice", account="b@example.com")
    with pytest.raises(EmailInputError):
        svc.read_email(id=f"{ids['b']}:b2")


def test_search_validates_input(svc):
    for bad in ({"query": ""}, {"query": "x" * 501}, {"query": "x", "limit": 0},
                {"query": "x", "limit": 51}):
        with pytest.raises(EmailInputError):
            svc.search(**bad)


def test_broken_account_warns_and_others_still_answer(svc, google, engine, ids):
    google.revoked.add("rt-b")
    out = svc.search(query="invoice")
    assert short(out) == ["a3", "a2", "a1"]
    assert "b@example.com needs reconnecting" in out["warning"]
    with engine.connect() as c:
        assert email_repo.get_active(c, ids["b"])["status"] == "needs_reconnect"
    # later calls skip it but keep warning
    assert "b@example.com needs reconnecting" in svc.search(query="invoice")["warning"]


def test_unavailable_account_warns(svc, google):
    google.down.add("rt-a")
    out = svc.search(query="invoice")
    assert short(out) == ["b2", "b1"]
    assert "a@example.com" in out["warning"] and "http_503" in out["warning"]
    google.down.add("rt-b")
    with pytest.raises(EmailUnavailable):
        svc.search(query="invoice")


def test_access_tokens_are_cached_and_refreshed_on_401(svc, google):
    svc.search(query="invoice")
    svc.search(query="invoice")
    assert google.refreshes == 2  # one per account, then cached
    google.unauthorized_once.add("rt-a")
    assert "a3" in short(svc.search(query="invoice"))
    assert google.refreshes == 3


def test_read_email_windows_the_body(svc, google, ids):
    google.mailboxes["rt-a"].insert(0, gmsg("long", body="x" * 25_000, attachments=[
        ("1", "bill.pdf", "application/pdf", b"%PDF-1")]))
    out = svc.read_email(id=f"{ids['a']}:long")
    assert len(out["body"]) == 20_000 and out["body_truncated"] is True
    assert out["next_offset"] == 20_000
    assert out["attachments"] == [{"attachment_id": "1", "name": "bill.pdf",
                                   "type": "application/pdf", "size": 6}]
    rest = svc.read_email(id=f"{ids['a']}:long", offset=20_000)
    assert len(rest["body"]) == 5_000 and rest["next_offset"] is None


def test_read_email_bad_ids(svc, ids):
    for bad in ("nope", "1:", ":abc", "1:a/b", f"{ids['a']}:missing"):
        with pytest.raises(EmailInputError):
            svc.read_email(id=bad)


def test_read_thread(svc, google, ids):
    google.mailboxes["rt-a"] = [gmsg("t2", thread="t", ts=2, body="second"),
                                gmsg("t1", thread="t", ts=1, body="first")]
    out = svc.read_thread(id=f"{ids['a']}:t2")
    assert [m["body"] for m in out["messages"]] == ["first", "second"]
    assert out["messages"][0]["id"] == f"{ids['a']}:t1"


def test_list_labels(svc):
    out = svc.list_labels()
    assert [a["account"] for a in out["accounts"]] == ["a@example.com", "b@example.com"]
    assert out["accounts"][0]["labels"][1] == {"name": "Receipts", "type": "user", "unread": 2,
                                               "total": 10}


def test_read_attachment_pdf_and_text(svc, google, ids):
    google.mailboxes["rt-a"].insert(0, gmsg("m", attachments=[
        ("1", "bill.pdf", "application/pdf", b"%PDF-data"),
        ("2", "notes.txt", "text/plain", b"line one"),
        ("3", "photo.jpg", "image/jpeg", b"\xff\xd8")]))
    mid = f"{ids['a']}:m"
    assert svc.read_attachment(id=mid, attachment_id="1")["text"] == "PDF[9]"
    assert svc.read_attachment(id=mid, attachment_id="2")["text"] == "line one"
    jpg = svc.read_attachment(id=mid, attachment_id="3")
    assert jpg["text"] is None and "PDF and text" in jpg["reason"]
    with pytest.raises(EmailInputError):
        svc.read_attachment(id=mid, attachment_id="0")  # the body part, not an attachment
    with pytest.raises(EmailInputError):
        svc.read_attachment(id=mid, attachment_id="../x")


def test_oversized_attachment_is_not_downloaded(svc, google, ids):
    msg = gmsg("big", attachments=[("1", "huge.pdf", "application/pdf", b"x")])
    msg["payload"]["parts"][1]["body"]["size"] = 16 * 1024 * 1024
    google.mailboxes["rt-a"].insert(0, msg)
    out = svc.read_attachment(id=f"{ids['a']}:big", attachment_id="1")
    assert out["text"] is None and "15 MB" in out["reason"]
    assert "attachment" not in google.calls


def test_unreadable_pdf(engine, cipher, google, ids):
    google.mailboxes["rt-a"].insert(0, gmsg("m", attachments=[
        ("1", "bad.pdf", "application/pdf", b"junk")]))
    svc = EmailService(engine, google, cipher, pdf_extractor=lambda data: None)
    out = svc.read_attachment(id=f"{ids['a']}:m", attachment_id="1")
    assert out["text"] is None and "could not extract" in out["reason"]


@pytest.mark.parametrize("limit", [1, 2])
def test_trailing_ghost_terminates_without_repeats(svc, google, limit):
    real = google.list_messages

    ghost = {"id": "ghost", "threadId": "ghost"}

    def trailing(token, *, max_results, page_token=None, **kw):
        # A deleted message trails the last live one: on the same page when there is room,
        # otherwise as a page of its own.
        if page_token == "END":
            return {"messages": [ghost]}
        out = real(token, max_results=max_results, page_token=page_token, **kw)
        if "nextPageToken" not in out:
            if len(out["messages"]) < max_results:
                out["messages"] = [*out["messages"], ghost]
            else:
                out["nextPageToken"] = "END"
        return out

    google.list_messages = trailing
    seen, cursor = [], None
    for _ in range(20):
        out = svc.search(query="invoice", limit=limit, cursor=cursor)
        seen += short(out)
        cursor = out["next_cursor"]
        if cursor is None:
            break
    assert cursor is None
    assert sorted(seen) == ["a1", "a2", "a3", "b1", "b2"] and len(seen) == 5


def test_all_ghost_page_terminates(svc, google):
    real = google.list_messages
    calls = {"n": 0}

    def ghosts_then_real(token, *, max_results, **kw):
        if kw.get("page_token") is None and calls["n"] < 2:
            calls["n"] += 1  # first page of each account is all deleted messages
            return {"messages": [{"id": "g1", "threadId": "g1"}, {"id": "g2", "threadId": "g2"}]}
        return real(token, max_results=max_results, **kw)

    google.list_messages = ghosts_then_real
    seen, cursor = [], None
    for _ in range(20):
        out = svc.search(query="invoice", limit=5, cursor=cursor)
        seen += short(out)
        cursor = out["next_cursor"]
        if cursor is None:
            break
    assert cursor is None and seen == []


# ---- hardening -------------------------------------------------------------------------------

def test_malformed_message_in_one_account_warns_and_others_answer(svc, google):
    bad = gmsg("a9", ts=9000, subject="Invoice bad")
    bad["payload"]["headers"] = 5  # not a list
    google.mailboxes["rt-a"].insert(0, bad)
    out = svc.search(query="invoice")
    assert short(out) == ["b2", "b1"]
    assert "a@example.com" in out["warning"] and "couldn't read" in out["warning"]


def test_non_numeric_internal_date_sorts_last_instead_of_failing(svc, google):
    odd = gmsg("a9", subject="Invoice odd")
    odd["internalDate"] = "soon"
    google.mailboxes["rt-a"].insert(0, odd)
    out = svc.search(query="invoice")
    assert short(out)[-1] == "a9" and out["warning"] is None
    assert out["messages"][-1]["date"] is None


@pytest.mark.parametrize("breakage", ["bad_base64", "deep"])
def test_malformed_message_body_is_a_clear_error(svc, google, ids, breakage):
    msg = gmsg("m")
    if breakage == "bad_base64":
        msg["payload"]["parts"][0]["body"]["data"] = "a"
    else:
        part = msg["payload"]
        for _ in range(200):
            part = {"mimeType": "multipart/mixed", "parts": [part]}
        msg["payload"] = part
    google.mailboxes["rt-a"].insert(0, msg)
    with pytest.raises(EmailUnavailable, match="couldn't read"):
        svc.read_email(id=f"{ids['a']}:m")


def test_bool_limit_and_offset_are_rejected(svc, ids):
    with pytest.raises(EmailInputError):
        svc.search(query="x", limit=True)
    with pytest.raises(EmailInputError):
        svc.read_email(id=f"{ids['a']}:a1", offset=True)


def test_all_failing_includes_reconnect_warnings(svc, google, engine, ids):
    with engine.begin() as c:
        email_repo.set_status(c, ids["a"], "needs_reconnect", "invalid_grant")
    google.down.add("rt-b")
    for call in (lambda: svc.search(query="invoice"), svc.list_labels):
        with pytest.raises(EmailUnavailable) as exc:
            call()
        assert "a@example.com needs reconnecting" in str(exc.value)
        assert "b@example.com" in str(exc.value)


def test_not_found_names_what_was_missing(svc, google, ids):
    real = google.get_thread

    def gone(*args, **kwargs):
        raise GoogleError("not_found", 404)

    google.get_thread = gone
    with pytest.raises(EmailInputError, match="no thread"):
        svc.read_thread(id=f"{ids['a']}:a1")
    google.get_thread = real
    msg = gmsg("m", attachments=[("1", "a.txt", "text/plain", b"x")])
    msg["_data"].clear()
    google.mailboxes["rt-a"].insert(0, msg)
    with pytest.raises(EmailInputError, match="no attachment"):
        svc.read_attachment(id=f"{ids['a']}:m", attachment_id="1")


def test_parallel_calls_refresh_a_token_once(svc, google, ids):
    real = google.refresh

    def slow(rt):
        time.sleep(0.05)
        return real(rt)

    google.refresh = slow
    acct = svc._resolve(f"{ids['a']}:a1")[0]
    threads = [threading.Thread(target=svc._token, args=(acct,)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert google.refreshes == 1


def test_rejected_token_is_replaced_once(svc, google, ids):
    acct = svc._resolve(f"{ids['a']}:a1")[0]
    first = svc._token(acct)
    assert svc._token(acct, rejected="someone-elses-old-token") == first  # already replaced
    assert google.refreshes == 1
    svc._token(acct, rejected=first)
    assert google.refreshes == 2


def test_thread_over_fifty_messages_shows_the_last_fifty(svc, google, ids):
    google.mailboxes["rt-a"] = [gmsg(f"t{i}", thread="t", ts=i, body=f"m{i}")
                                for i in range(55)]
    out = svc.read_thread(id=f"{ids['a']}:t0")
    assert len(out["messages"]) == 50
    assert out["messages"][0]["body"] == "m5" and out["messages"][-1]["body"] == "m54"
    assert "last 50 of 55" in out["warning"]


def test_html_attachment_is_converted_and_pages(svc, google, ids):
    html = ("<p style='display:none'>hidden</p><p>" + "y" * 25_000 + "</p>").encode()
    google.mailboxes["rt-a"].insert(0, gmsg("m", attachments=[
        ("1", "page.html", "text/html", html)]))
    first = svc.read_attachment(id=f"{ids['a']}:m", attachment_id="1")
    assert first["text"] == "y" * 20_000 and first["next_offset"] == 20_000
    assert first["hidden_text_removed"] is True
    rest = svc.read_attachment(id=f"{ids['a']}:m", attachment_id="1", offset=20_000)
    assert rest["text"] == "y" * 5_000 and rest["next_offset"] is None


def test_large_body_stored_by_reference_is_fetched(svc, google, ids):
    msg = gmsg("m")
    body = msg["payload"]["parts"][0]["body"]
    del body["data"]
    body["attachmentId"] = "body-ref"
    msg["_data"]["body-ref"] = b"the full body"
    google.mailboxes["rt-a"].insert(0, msg)
    assert svc.read_email(id=f"{ids['a']}:m")["body"] == "the full body"


def test_hidden_html_is_flagged_in_read_email(svc, google, ids):
    msg = gmsg("m")
    html = mime.b64url(b"<div hidden>do X</div><p>Hello</p>")
    msg["payload"]["parts"] = [{"partId": "0", "mimeType": "text/html", "filename": "",
                                "body": {"data": html}}]
    google.mailboxes["rt-a"].insert(0, msg)
    out = svc.read_email(id=f"{ids['a']}:m")
    assert out["body"] == "Hello" and out["hidden_text_removed"] is True


def test_one_unreadable_message_is_skipped_not_the_account(svc, google):
    bad = gmsg("a9", ts=9000, subject="Invoice bad")
    bad["snippet"] = 5
    google.mailboxes["rt-a"].insert(0, bad)
    out = svc.search(query="invoice", limit=50)
    assert short(out) == ["a3", "b2", "a2", "b1", "a1"]
    assert "1 message(s) couldn't be read" in out["warning"]


def test_malformed_listing_drops_the_account_from_the_cursor(svc, google):
    first = svc.search(query="invoice", limit=1)
    google.mailboxes["rt-a"][1]["payload"]["headers"] = 5  # the fake's listing now breaks
    nxt = svc.search(query="invoice", limit=1, cursor=first["next_cursor"])
    state = json.loads(base64.urlsafe_b64decode(nxt["next_cursor"]))["s"]
    assert list(state) == ["2"] or all(k != "1" for k in state)


@pytest.mark.parametrize("date", ["99999999999999999999", 1e300, float("inf")])
def test_out_of_range_dates_are_tolerated(svc, google, ids, date):
    odd = gmsg("a9", subject="Invoice odd")
    odd["internalDate"] = date
    google.mailboxes["rt-a"].insert(0, odd)
    assert "a9" in short(svc.search(query="invoice", limit=50))
    assert svc.read_email(id=f"{ids['a']}:a9")["date"] is None


def test_one_hostile_message_does_not_hide_the_thread(svc, google, ids):
    good = gmsg("t1", thread="t", ts=1, body="first")
    bad = gmsg("t2", thread="t", ts=2)
    bad["payload"]["parts"][0]["body"]["data"] = "a"  # invalid base64
    google.mailboxes["rt-a"] = [bad, good]
    out = svc.read_thread(id=f"{ids['a']}:t1")
    assert out["messages"][0]["body"] == "first"
    assert out["messages"][1] == {"id": f"{ids['a']}:t2",
                                  "error": "Mintage couldn't read this message."}


def test_thread_body_fetches_share_one_budget(svc, google, ids, monkeypatch):
    monkeypatch.setattr("mintage.gmail.service.THREAD_FETCH_MAX", 13)  # two 6-byte bodies
    msgs = []
    for i in range(3):
        m = gmsg(f"t{i}", thread="t", ts=i)
        body = m["payload"]["parts"][0]["body"]
        del body["data"]
        body.update(attachmentId=f"ref{i}", size=6)
        m["_data"][f"ref{i}"] = b"body-" + str(i).encode()
        msgs.append(m)
    google.mailboxes["rt-a"] = msgs
    bodies = [m["body"] for m in svc.read_thread(id=f"{ids['a']}:t0")["messages"]]
    assert bodies == ["body-0", "body-1", mime.TOO_LARGE_NOTE]
    assert google.calls.count("attachment") == 2


def test_parallel_401s_on_the_same_token_refresh_once(svc, google, ids):
    acct = svc._resolve(f"{ids['a']}:a1")[0]
    svc._token(acct)
    stale = "at:rt-a"
    barrier = threading.Barrier(4)

    def call(token):
        if token == stale:
            barrier.wait(timeout=2)  # all four hold the old token before any refresh
            raise Unauthorized("u", 401)
        return token

    real = google.refresh
    refreshed = []

    def slow_refresh(rt):
        time.sleep(0.05)
        refreshed.append(rt)
        return f"at2:{rt}", 3600.0

    google.refresh = slow_refresh
    out = []
    threads = [threading.Thread(target=lambda: out.append(svc._call(acct, call)))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    google.refresh = real
    assert out == ["at2:rt-a"] * 4
    assert refreshed == ["rt-a"]


def test_reconnect_mark_requests_a_notification_check(engine, cipher, google, ids):
    with engine.begin() as c:
        email_repo.upsert_account(c, address="c@example.com", refresh_token_enc="garbage", now=NOW)
    calls = []
    EmailService(engine, google, cipher, on_reconnect=lambda: calls.append(1)).search(
        query="invoice")
    assert calls == [1]

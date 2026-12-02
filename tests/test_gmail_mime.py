from mintage.gmail import mime


def part(mime_type, text=None, *, part_id="0", filename="", charset=None, parts=None,
         size=None, attachment_id=None):
    ct = mime_type + (f'; charset="{charset}"' if charset else "")
    body = {"size": size if size is not None else len((text or "").encode())}
    if text is not None:
        try:
            raw = text.encode(charset or "utf-8")
        except LookupError:  # deliberately bogus charset in the header; body stays utf-8
            raw = text.encode("utf-8")
        body["data"] = mime.b64url(raw)
    if attachment_id:
        body["attachmentId"] = attachment_id
    p = {"partId": part_id, "mimeType": mime_type, "filename": filename,
         "headers": [{"name": "Content-Type", "value": ct}], "body": body}
    if parts:
        p["parts"] = parts
    return p


def test_headers_first_occurrence_lowercased():
    payload = {"headers": [{"name": "From", "value": "A <a@x.com>"},
                           {"name": "Subject", "value": "Hi"},
                           {"name": "subject", "value": "ignored"},
                           {"name": "X-Other", "value": "no"}]}
    assert mime.headers(payload) == {"from": "A <a@x.com>", "subject": "Hi"}


def test_body_prefers_plain_text():
    payload = part("multipart/alternative", part_id="", parts=[
        part("text/plain", "plain body", part_id="0"),
        part("text/html", "<p>html body</p>", part_id="1")])
    assert mime.body_text(payload) == "plain body"


def test_body_falls_back_to_html():
    payload = part("multipart/alternative", part_id="", parts=[
        part("text/html", "<html><head><style>p{}</style></head><body><p>Hello&nbsp;<b>you</b>"
                          "</p><script>evil()</script><a href='https://x.com/a'>link</a>"
                          "</body></html>", part_id="0")])
    assert mime.body_text(payload) == "Hello you\nlink (https://x.com/a)"


def test_html_to_text_drops_non_http_links_and_collapses_blank_lines():
    html = "<div>a</div><div></div><div></div><div>b <a href='javascript:x'>c</a></div>"
    assert mime.html_to_text(html) == "a\n\nb c"


def test_charset_decoding_and_fallback():
    p = part("text/plain", "café", charset="iso-8859-1")
    assert mime.body_text(p) == "café"
    bogus = part("text/plain", "ok", charset="no-such-charset")
    assert mime.body_text(bogus) == "ok"


def test_attachment_text_parts_are_not_body():
    payload = part("multipart/mixed", part_id="", parts=[
        part("text/plain", "the body", part_id="0"),
        part("text/plain", "file contents", part_id="1", filename="notes.txt"),
        part("application/pdf", None, part_id="2", filename="bill.pdf", size=1234,
             attachment_id="ATT")])
    assert mime.body_text(payload) == "the body"
    assert mime.attachments(payload) == [
        mime.Attachment("1", "notes.txt", "text/plain", len(b"file contents")),
        mime.Attachment("2", "bill.pdf", "application/pdf", 1234)]
    assert mime.find_part(payload, "2")["body"]["attachmentId"] == "ATT"
    assert mime.find_part(payload, "9") is None


def test_b64url_round_trip_without_padding():
    assert mime.b64url_decode(mime.b64url(b"ab")) == b"ab"
    assert "=" not in mime.b64url(b"ab")


def test_html_table_cells_are_separated():
    html = "<table><tr><td>Amount</td><td>$12.00</td></tr></table>"
    assert mime.html_to_text(html) == "Amount $12.00"


def test_blank_plain_part_falls_back_to_html():
    payload = part("multipart/alternative", part_id="", parts=[
        part("text/plain", "  \n", part_id="0"),
        part("text/html", "<p>real body</p>", part_id="1")])
    assert mime.body_text(payload) == "real body"

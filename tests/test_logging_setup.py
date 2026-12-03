import json
import logging

from mintage.logging_setup import JsonFormatter, configure_logging


def test_email_account_id_is_emitted():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)
    record.email_account_id = 7
    record.secret = "nope"
    out = json.loads(JsonFormatter().format(record))
    assert out["email_account_id"] == 7
    assert "secret" not in out


def test_request_urls_are_not_logged(capsys):
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    configure_logging("DEBUG")
    logging.getLogger("httpx").info(
        "HTTP Request: GET https://gmail.googleapis.com/gmail/v1/users/me/messages?q=secret")
    logging.getLogger("httpcore.http11").debug("send_request_headers q=secret")
    logging.getLogger("httpx").warning("kept")
    root.handlers[:], root.level = saved
    err = capsys.readouterr().err
    assert "secret" not in err and "kept" in err

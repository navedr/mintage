import json
import logging

from mintage.logging_setup import JsonFormatter


def test_email_account_id_is_emitted():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)
    record.email_account_id = 7
    record.secret = "nope"
    out = json.loads(JsonFormatter().format(record))
    assert out["email_account_id"] == 7
    assert "secret" not in out

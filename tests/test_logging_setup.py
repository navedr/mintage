import json
import logging
import logging.handlers

import pytest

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


@pytest.fixture
def restore_root():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        if handler not in saved[0]:
            handler.close()
    root.handlers[:], root.level = saved


def test_log_dir_gets_rotating_json_file(tmp_path, restore_root, capsys):
    log_dir = tmp_path / "logs"
    configure_logging("INFO", str(log_dir))
    logging.getLogger("mintage").info("hello", extra={"event": "t"})
    handler = next(h for h in logging.getLogger().handlers
                   if isinstance(h, logging.handlers.RotatingFileHandler))
    assert (handler.maxBytes, handler.backupCount) == (10 * 1024 * 1024, 5)
    handler.flush()
    line = json.loads((log_dir / "mintage.log").read_text().strip())
    assert (line["msg"], line["event"]) == ("hello", "t")
    assert "hello" in capsys.readouterr().err  # stdout/stderr logging continues
    assert oct(log_dir.stat().st_mode & 0o777) == "0o700"
    assert oct((log_dir / "mintage.log").stat().st_mode & 0o777) == "0o600"


def test_unwritable_log_dir_falls_back_to_stream(tmp_path, restore_root, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    configure_logging("INFO", str(blocker / "logs"))  # parent is a file: mkdir fails
    assert len(logging.getLogger().handlers) == 1
    assert "log directory not writable" in capsys.readouterr().err


def test_no_log_dir_means_stream_only(restore_root):
    configure_logging("INFO")
    assert [type(h) for h in logging.getLogger().handlers] == [logging.StreamHandler]

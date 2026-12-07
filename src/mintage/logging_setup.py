"""JSON logs. Only whitelisted extra fields are emitted, so secrets can't leak via `extra=`."""

import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from mintage.clock import iso, utcnow

# Libraries whose INFO/DEBUG lines carry full request URLs: Gmail search queries, message ids,
# OAuth codes, push endpoints. Kept at WARNING whatever LOG_LEVEL says.
QUIET_LOGGERS = ("httpx", "httpcore", "urllib3", "requests", "pywebpush")
LOG_FILE = "mintage.log"
LOG_FILE_BYTES = 10 * 1024 * 1024
LOG_FILE_BACKUPS = 5  # mintage.log plus mintage.log.1-5: at most about 60 MB
SAFE_EXTRAS = ("event", "item_id", "trigger", "status", "error_code", "reason", "count",
               "email_account_id", "push_device_id")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": iso(utcnow()),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in SAFE_EXTRAS:
            if key in record.__dict__:
                payload[key] = record.__dict__[key]
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload, default=str)


def _file_handler(log_dir: str) -> logging.Handler:
    path = Path(log_dir)
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    handler = RotatingFileHandler(path / LOG_FILE, maxBytes=LOG_FILE_BYTES,
                                  backupCount=LOG_FILE_BACKUPS, encoding="utf-8")
    os.chmod(path / LOG_FILE, 0o600)
    return handler


def configure_logging(level: str = "INFO", log_dir: str | None = None) -> None:
    """JSON lines to stdout and, when log_dir is set, to rotating files there."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    problem = None
    if log_dir:
        try:
            handlers.append(_file_handler(log_dir))
        except OSError as exc:  # logging to stdout still works; say why the file doesn't
            problem = type(exc).__name__
    root = logging.getLogger()
    for handler in handlers:
        handler.setFormatter(JsonFormatter())
    root.handlers[:] = handlers
    root.setLevel(level)
    if problem:
        logging.getLogger("mintage").error("log directory not writable; logging to stdout only",
                                           extra={"event": "logging", "error_code": problem})
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

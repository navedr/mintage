"""JSON logs. Only whitelisted extra fields are emitted, so secrets can't leak via `extra=`."""

import json
import logging

from mintage.clock import iso, utcnow

# Libraries whose INFO/DEBUG lines carry full request URLs: Gmail search queries, message ids,
# OAuth codes. Kept at WARNING whatever LOG_LEVEL says.
QUIET_LOGGERS = ("httpx", "httpcore")
SAFE_EXTRAS = ("event", "item_id", "trigger", "status", "error_code", "reason", "count",
               "email_account_id")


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


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

import os
import sys

import uvicorn

from mintage.app import create_app
from mintage.config import ConfigError, load_settings
from mintage.logging_setup import configure_logging


def main() -> None:
    configure_logging(os.environ.get("LOG_LEVEL", "INFO"), os.environ.get("LOG_DIR") or None)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"mintage: configuration error: {exc}", file=sys.stderr)
        sys.exit(2)
    uvicorn.run(
        create_app(settings),
        host=os.environ.get("HOST", "0.0.0.0"),  # noqa: S104 - container; publish to 127.0.0.1 on host
        port=int(os.environ.get("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        log_config=None,
        access_log=False,  # access lines carry OAuth code/state query strings
    )

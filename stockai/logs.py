"""Logging and error tracking.

LOG_FORMAT=json gives one JSON object per line (for log collectors); the default is
readable text. If SENTRY_DSN is set, errors are also sent to Sentry.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time

_configured = False


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + "Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for k in ("service", "job", "ticker"):
            if hasattr(record, k):
                out[k] = getattr(record, k)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out)


def setup(service: str = "stocksense") -> None:
    global _configured
    if _configured:
        return
    handler = logging.StreamHandler(sys.stdout)
    if os.getenv("LOG_FORMAT", "text") == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(f"%(asctime)s %(levelname)-7s [{service}] %(name)s: %(message)s",
                                               "%H:%M:%S"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    for noisy in ("httpx", "httpx2", "httpcore", "urllib3", "yfinance", "peewee", "apscheduler",
                  "tensorflow", "absl", "transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    dsn = os.getenv("SENTRY_DSN")
    if dsn:
        try:
            import sentry_sdk
            sentry_sdk.init(dsn=dsn, traces_sample_rate=0.0,
                            environment=os.getenv("ENVIRONMENT", "production"),
                            server_name=service)
        except Exception as exc:  # never fail start-up because of monitoring
            logging.getLogger(__name__).warning("Sentry init failed: %s", exc)
    _configured = True


def get(name: str) -> logging.Logger:
    if not _configured:
        setup()
    return logging.getLogger(name)


def capture(exc: BaseException) -> None:
    """Report a handled exception to Sentry (if configured)."""
    if os.getenv("SENTRY_DSN"):
        try:
            import sentry_sdk
            sentry_sdk.capture_exception(exc)
        except Exception:  # noqa: S110 - error reporting must never raise
            pass

"""Structured logging and request correlation context."""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

_DSN_CRED_RE = re.compile(r"([A-Za-z][A-Za-z0-9_+.-]*://[^:/@\s]+):([^@\s]+)@")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_SHARE_PATH_RE = re.compile(r"(/shared/dashboards/)([A-Za-z0-9_-]{8,})")
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}")
_KV_SECRET_RE = re.compile(
    r"((?:password|passwd|secret|token|api[_-]?key|authorization)\s*[:=]\s*)([^\s&,;'\"]+)",
    re.IGNORECASE,
)

_SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "secret",
    "token",
    "storage_key",
    "authorization",
    "cookie",
    "credential",
    "database_url",
    "dsn",
    "csv_content",
    "raw_body",
    "request_body",
    "email",
    "refresh_token",
    "access_token",
    "reset_token",
    "invitation_token",
    "activation_token",
)


def scrub_sensitive_text(text: str) -> str:
    """Mask URL credentials, bearer/JWT tokens, secret key-values, and share tokens in logs."""
    scrubbed = _DSN_CRED_RE.sub(r"\1:***@", text)
    scrubbed = _BEARER_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _JWT_RE.sub("[REDACTED_JWT]", scrubbed)
    scrubbed = _SHARE_PATH_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _KV_SECRET_RE.sub(r"\1[REDACTED]", scrubbed)
    return scrubbed


def _scrub_extra_value(value: Any, *, _depth: int = 0) -> Any:
    if _depth >= 4:
        return "[TRUNCATED]"
    if isinstance(value, str):
        return scrub_sensitive_text(value)
    if isinstance(value, dict):
        return {
            str(k): (
                "[REDACTED]"
                if any(marker in str(k).lower() for marker in _SENSITIVE_KEY_MARKERS)
                else _scrub_extra_value(v, _depth=_depth + 1)
            )
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_scrub_extra_value(item, _depth=_depth + 1) for item in value]
    return value


_STANDARD_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


class RequestIdFilter(logging.Filter):
    """Attach the active request correlation ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get() or "-"
        return True


class JsonLogFormatter(logging.Formatter):
    """Format log records as single-line structured JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_sensitive_text(record.getMessage()),
            "request_id": getattr(record, "request_id", "-"),
        }

        raw_extra = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_RECORD_ATTRS and key != "request_id" and not key.startswith("_")
        }
        if raw_extra:
            payload["context"] = _scrub_extra_value(raw_extra)

        if record.exc_info:
            payload["exception"] = scrub_sensitive_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


class ConsoleLogFormatter(logging.Formatter):
    """Human-readable structured log formatter for local development."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        req_id = getattr(record, "request_id", "-")
        message = scrub_sensitive_text(record.getMessage())
        base = f"{timestamp} | {record.levelname:<8} | req={req_id} | {record.name} | {message}"
        raw_extra = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_RECORD_ATTRS and key != "request_id" and not key.startswith("_")
        }
        if raw_extra:
            ctx = json.dumps(_scrub_extra_value(raw_extra), default=str)
            base = f"{base} | ctx={ctx}"
        if record.exc_info:
            return f"{base}\n{scrub_sensitive_text(self.formatException(record.exc_info))}"
        return base


def configure_logging(level: str = "INFO", log_format: str = "json") -> None:
    """Configure root and uvicorn logging handlers idempotently."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())

    # Replace existing handlers to avoid duplicate output across reloads/tests.
    root_logger.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())
    if log_format == "console":
        handler.setFormatter(ConsoleLogFormatter())
    else:
        handler.setFormatter(JsonLogFormatter())

    root_logger.addHandler(handler)

    # Re-enable application loggers if third-party fileConfig(disable_existing_loggers=True) ran.
    for logger_name, logger_obj in logging.root.manager.loggerDict.items():
        if (logger_name == "app" or logger_name.startswith("app.")) and isinstance(
            logger_obj, logging.Logger
        ):
            logger_obj.disabled = False

    # Align uvicorn access/error loggers without duplicating root handlers.
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True

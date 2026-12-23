"""Structured logging + request tracing (ADR 004).

Provides:
- context vars (``current_request_id``, ``current_job_id``, ``current_user``)
  that a FastAPI middleware sets per request;
- a logging.Filter that injects those fields into every LogRecord;
- a JSON formatter that emits the ADR's mandatory field set;
- ``configure_structured_logging(service)`` to install them via dictConfig.

The filter is safe to install on any logger (including uvicorn access/error):
it only adds attributes, never drops records.
"""
from __future__ import annotations

import json
import logging
import logging.config
import re
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_VALID_TRACE_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def normalize_request_id(raw: str | None) -> str:
    """Return a safe request ID from inbound header or a fresh UUID4."""
    candidate = (raw or "").strip()
    if candidate and _VALID_TRACE_ID.fullmatch(candidate):
        return candidate
    return str(uuid.uuid4())


def normalize_trace_field(raw: str | None) -> str | None:
    """Return a safe optional trace header value (e.g. X-Job-ID) or None."""
    candidate = (raw or "").strip()
    if candidate and _VALID_TRACE_ID.fullmatch(candidate):
        return candidate
    return None

# Per-request context (set by middleware; default to None/empty).
current_request_id: ContextVar[str | None] = ContextVar("current_request_id", default=None)
current_job_id: ContextVar[str | None] = ContextVar("current_job_id", default=None)
current_user: ContextVar[str | None] = ContextVar("current_user", default=None)
current_action: ContextVar[str | None] = ContextVar("current_action", default=None)
current_iteration: ContextVar[int | None] = ContextVar("current_iteration", default=None)

# Standard LogRecord attributes we never copy into the JSON "extra" bag.
_RESERVED = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "taskName", "message", "asctime",
    # our injected fields
    "timestamp", "service", "request_id", "job_id", "iteration", "user_id",
    "action", "duration_ms", "status", "error_code",
}


class RequestContextFilter(logging.Filter):
    """Inject per-request tracing fields into every log record."""

    def __init__(self, service: str = ""):
        super().__init__()
        self.service = service

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = getattr(record, "service", None) or self.service
        record.request_id = getattr(record, "request_id", None) or current_request_id.get()
        record.job_id = getattr(record, "job_id", None) or current_job_id.get()
        record.user_id = getattr(record, "user_id", None) or current_user.get()
        record.action = getattr(record, "action", None) or current_action.get()
        record.iteration = getattr(record, "iteration", None) if getattr(record, "iteration", None) is not None else current_iteration.get()
        # duration_ms / status / error_code are set by callers when relevant; default None.
        if not hasattr(record, "duration_ms"):
            record.duration_ms = None
        if not hasattr(record, "status"):
            record.status = None
        if not hasattr(record, "error_code"):
            record.error_code = None
        return True


class JsonLogFormatter(logging.Formatter):
    """Emit one JSON object per line with the ADR 004 mandatory fields."""

    def __init__(self, service: str = ""):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).isoformat().replace("+00:00", "Z")
        payload: dict[str, Any] = {
            "timestamp": ts,
            "level": record.levelname,
            "service": getattr(record, "service", None) or self.service,
            "request_id": getattr(record, "request_id", None),
            "job_id": getattr(record, "job_id", None),
            "iteration": getattr(record, "iteration", None),
            "user_id": getattr(record, "user_id", None),
            "action": getattr(record, "action", None),
            "duration_ms": getattr(record, "duration_ms", None),
            "status": getattr(record, "status", None),
            "error_code": getattr(record, "error_code", None),
            "message": record.getMessage(),
            "logger": record.name,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        # Carry through any extra non-reserved fields (audit, etc.).
        for key, value in record.__dict__.items():
            if key in _RESERVED or key in payload or key.startswith("_"):
                continue
            try:
                json.dumps(value)
                payload[key] = value
            except Exception:
                payload[key] = repr(value)
        # Drop None-valued optional fields to keep logs compact, but keep the
        # mandatory identifiers even when None so the schema is stable.
        mandatory = {"timestamp", "level", "service", "request_id", "message"}
        compact = {k: v for k, v in payload.items() if v is not None or k in mandatory}
        return json.dumps(compact, default=str, ensure_ascii=False)


def configure_structured_logging(
    service: str,
    *,
    level: str | int = "INFO",
    json_output: bool = True,
    force: bool = False,
) -> None:
    """Install structured logging for ``service``.

    When ``json_output`` is True (default), root/uvicorn handlers emit JSON with
    the ADR 004 fields. When False, keeps a human-readable format but still
    injects the context fields via the filter (useful for local dev).
    """
    log_level = getattr(logging, str(level).upper(), level) if isinstance(level, str) else level
    fmt_cls = "services.common.logging_config.JsonLogFormatter" if json_output else "logging.Formatter"
    fmt_args: dict[str, Any] = {"service": service} if json_output else {
        "fmt": "%(asctime)s [%(levelname)s] [%(name)s] [rid=%(request_id)s] %(message)s"
    }

    config = {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "request_context": {
                "()": "services.common.logging_config.RequestContextFilter",
                "service": service,
            },
        },
        "formatters": {
            "structured": {"()": fmt_cls, **fmt_args},
        },
        "handlers": {
            "default": {
                "class": "logging.StreamHandler",
                "formatter": "structured",
                "filters": ["request_context"],
                "stream": "ext://sys.stdout",
            },
        },
        "root": {"level": log_level, "handlers": ["default"]},
        "loggers": {
            "uvicorn": {"level": log_level, "handlers": ["default"], "propagate": False},
            "uvicorn.error": {"level": log_level, "handlers": ["default"], "propagate": False},
            "uvicorn.access": {"level": log_level, "handlers": ["default"], "propagate": False},
        },
    }
    logging.config.dictConfig(config)


def install_request_context(service: str, logger: logging.Logger | None = None) -> RequestContextFilter:
    """Attach the context filter to a logger (or root) without replacing formatters.

    This is the low-risk adoption path: existing formatting stays intact, but
    records gain ``request_id``/``user_id``/... attributes so JSON formatters and
    downstream shippers can read them.
    """
    filt = RequestContextFilter(service)
    target = logger or logging.getLogger()
    if not any(isinstance(f, RequestContextFilter) for f in target.filters):
        target.addFilter(filt)
    # Also attach to uvicorn loggers which may not propagate.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, RequestContextFilter) for f in lg.filters):
            lg.addFilter(RequestContextFilter(service))
    return filt

def install_json_formatter(service: str) -> None:
    """Swap existing root/uvicorn handler formatters to JSON (non-destructive).

    Keeps existing handlers (so central-log handlers survive) but makes their
    output structured JSON.
    """
    fmt = JsonLogFormatter(service)
    targets = [logging.getLogger(), logging.getLogger("uvicorn"), logging.getLogger("uvicorn.error"), logging.getLogger("uvicorn.access")]
    for lg in targets:
        for handler in lg.handlers:
            handler.setFormatter(fmt)
        # Ensure filter present too.
        if not any(isinstance(f, RequestContextFilter) for f in lg.filters):
            lg.addFilter(RequestContextFilter(service))


__all__ = [
    "JsonLogFormatter",
    "RequestContextFilter",
    "configure_structured_logging",
    "current_action",
    "current_iteration",
    "current_job_id",
    "current_request_id",
    "current_user",
    "install_json_formatter",
    "install_request_context",
    "normalize_request_id",
    "normalize_trace_field",
]

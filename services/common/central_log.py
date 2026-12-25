"""Ship every service's warnings, errors and audit lines to the central log.

Only the gateway used to send anything to the logging service. Every other
service wrote to container stdout, which a redeploy deletes with the container:
a garage event at 00:37 was gone by the morning because HomeHub was recreated
at 03:09. This handler sends the lines that matter from wherever they happen.

It is deliberately boring about failure: ``emit`` only puts an entry on a
bounded in-memory queue and returns, so a logging outage can never slow a
request down or block a thread. A daemon thread batches entries and POSTs them
to the logging service. When the queue is full, or the POST fails, entries are
dropped and counted (:attr:`CentralLogHandler.dropped`) rather than retried
forever or logged again (which would recurse through this same handler).

Every service installs it once at startup with
``install_central_logging("<service>")``. It ships WARNING and above, plus any
line marked ``extra={"audit": True}`` (services/common/audit.py), tagged with
the service name.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import sys
import threading
import traceback
import urllib.request
from collections.abc import Callable
from typing import Any

#: Entries held in memory while the logging service is slow or down. Bounded so
#: a busy service cannot grow without limit; the oldest are dropped and counted.
DEFAULT_CAPACITY = 2000
DEFAULT_BATCH_SIZE = 100
DEFAULT_FLUSH_SECONDS = 1.0
POST_TIMEOUT_SECONDS = 2.0

Sender = Callable[[list[dict[str, Any]]], None]

_handlers: dict[str, CentralLogHandler] = {}


def _testing() -> bool:
    return "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules


def _post_batch(url: str, secret: str, entries: list[dict[str, Any]]) -> None:
    """POST one batch. Never raises to the caller: the handler counts the drop."""
    body = json.dumps({"entries": entries}, default=str).encode()
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/logs/batch",
        data=body,
        headers={"Content-Type": "application/json", "X-Internal-Secret": secret},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=POST_TIMEOUT_SECONDS) as response:
        response.read()


class CentralLogHandler(logging.Handler):
    """A non-blocking, batched handler for WARNING+ and audit lines."""

    def __init__(
        self,
        service: str,
        *,
        url: str | None = None,
        secret: str | None = None,
        sender: Sender | None = None,
        capacity: int = DEFAULT_CAPACITY,
        batch_size: int = DEFAULT_BATCH_SIZE,
        flush_seconds: float = DEFAULT_FLUSH_SECONDS,
    ) -> None:
        super().__init__(level=logging.DEBUG)
        self.service = service
        self._capacity = max(1, capacity)
        self._batch_size = max(1, batch_size)
        self._flush_seconds = max(0.05, flush_seconds)
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=self._capacity)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._dropped = 0
        if sender is not None:
            self._sender = sender
        elif url and secret:
            # A service that is not given the stack's settings and keys names both itself.
            self._sender = lambda entries: _post_batch(url, secret, entries)
        else:
            from services.config import INTERNAL_SECRET, LOGGING_SVC_URL

            self._sender = lambda entries: _post_batch(
                url or LOGGING_SVC_URL, secret or INTERNAL_SECRET, entries
            )

    @property
    def dropped(self) -> int:
        with self._lock:
            return self._dropped

    def _drop(self, count: int = 1) -> None:
        with self._lock:
            self._dropped += count

    def _wanted(self, record: logging.LogRecord) -> bool:
        return bool(getattr(record, "audit", False)) or record.levelno >= logging.WARNING

    def _entry(self, record: logging.LogRecord) -> dict[str, Any]:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        context: dict[str, Any] = {"logger": record.name}
        if record.exc_info:
            context["traceback"] = "".join(traceback.format_exception(*record.exc_info))[:4000]
        audit = bool(getattr(record, "audit", False))
        if audit:
            context["event"] = getattr(record, "audit_event", None)
            if getattr(record, "audit_user", None):
                context["user"] = record.audit_user
            if getattr(record, "audit_origin", None):
                context["origin"] = record.audit_origin
            if getattr(record, "audit_service", None):
                context["reported_by"] = record.audit_service
            fields = getattr(record, "audit_fields", None)
            if isinstance(fields, dict):
                for key, value in fields.items():
                    context.setdefault(str(key), value)
        return {
            "service": self.service,
            "level": record.levelname,
            "message": message,
            "context": context,
            "audit": audit,
        }

    def emit(self, record: logging.LogRecord) -> None:
        if not self._wanted(record):
            return
        try:
            entry = self._entry(record)
        except Exception:  # pragma: no cover - a broken record must not raise
            self._drop()
            return
        try:
            self._queue.put_nowait(entry)
        except queue.Full:
            self._drop()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run,
            name=f"central-log-{self.service}",
            daemon=True,
        )
        self._thread.start()

    def _drain_batch(self) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        try:
            batch.append(self._queue.get(timeout=self._flush_seconds))
        except queue.Empty:
            return batch
        while len(batch) < self._batch_size:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return batch

    def _send(self, batch: list[dict[str, Any]]) -> None:
        if not batch:
            return
        try:
            self._sender(batch)
        except Exception:
            # The logging service is down, refused us, or the URL is wrong.
            # Dropping is the contract: count it, never log it (that would
            # come straight back through this handler). The container's own
            # stdout still has the original line.
            self._drop(len(batch))

    def _run(self) -> None:
        while not self._stop.is_set():
            self._send(self._drain_batch())
        # Final flush at shutdown, bounded by the queue contents.
        while True:
            batch = self._drain_batch()
            if not batch:
                break
            self._send(batch)

    def flush(self) -> None:  # logging.Handler API
        # Do not block: emit already returned. A flush from logging.shutdown
        # just lets the background thread drain what is queued.
        return None

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        super().close()


def install_central_logging(
    service: str,
    *,
    start: bool | None = None,
    url: str | None = None,
    secret: str | None = None,
    capacity: int = DEFAULT_CAPACITY,
) -> CentralLogHandler:
    """Attach the central handler to the root logger once per process.

    Under pytest the handler is attached (so a test can prove every service
    installs one) but its worker thread is not started, so importing a service
    cannot open sockets. Tests that exercise delivery construct a handler
    directly with their own sender.
    """
    existing = _handlers.get(service)
    if existing is not None and existing in logging.getLogger().handlers:
        return existing

    handler = CentralLogHandler(
        service, url=url, secret=secret, capacity=capacity
    )
    logging.getLogger().addHandler(handler)
    _handlers[service] = handler
    should_start = (not _testing()) if start is None else start
    if should_start:
        handler.start()
        atexit.register(handler.close)
    return handler


def installed_handler(service: str) -> CentralLogHandler | None:
    handler = _handlers.get(service)
    if handler is not None and handler in logging.getLogger().handlers:
        return handler
    return None


def reset_for_tests() -> None:
    """Detach every installed handler (tests)."""
    root = logging.getLogger()
    for handler in list(_handlers.values()):
        handler.close()
        if handler in root.handlers:
            root.removeHandler(handler)
    _handlers.clear()

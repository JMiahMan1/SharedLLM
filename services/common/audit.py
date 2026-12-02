"""Account and admin events for the central audit stream.

The audit stream is separate from the ordinary log because it must not age out
with routine INFO lines: account creation and removal, sign-ins and failed
sign-ins, permission changes and admin setting changes are kept for
``log_audit_retention_days`` (90 by default) in Redis ``logs:audit``.

Device state and command history does **not** belong here. Door, lock, garage,
alarm and sensor changes stay in HomeHub's own device history and journal;
HomeHub only ships its warnings and errors to the central log.

Call it from the path that performs the change::

    audit("user.create", user="alice", origin="POST /api/users", target="bob")

The line travels through the same non-blocking handler as every other
service's warnings (services/common/central_log.py), marked ``audit`` so the
logging service stores it in the audit stream even though its level is INFO.
"""
from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger("audit")
#: An explicit level so a service that raises its root LOG_LEVEL cannot gate a
#: sign-in record away before any handler sees it (the root level also gates
#: child loggers); WARNING+ ships on level, audit ships on the marker.
log.setLevel(logging.INFO)


def _plain(value: Any) -> Any:
    """A JSON-safe copy, so a caller cannot hand the handler a DB row."""
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def audit(
    event: str,
    *,
    user: str | None = None,
    origin: str | None = None,
    service: str | None = None,
    **fields: Any,
) -> None:
    """Record one account/admin event in the central audit stream.

    ``event`` is a dotted name such as ``auth.sign_in`` or ``user.delete``.
    ``user`` is who acted, ``origin`` is how (a request or service) and any
    extra keyword fields are kept in the entry's context. Never raises: an
    audit line must not undo the change it describes.
    """
    try:
        log.info(
            event,
            extra={
                "audit": True,
                "audit_event": event,
                "audit_user": user,
                "audit_origin": origin,
                "audit_service": service,
                "audit_fields": {key: _plain(value) for key, value in fields.items()},
            },
        )
    except Exception:  # pragma: no cover - defensive
        return

"""Logging helpers shared by the services."""

from __future__ import annotations

import logging
import re
import time

from services.common.sanitizer import (
    SENSITIVE_QUERY_KEYS as _SENSITIVE_QUERY_KEYS,
)
from services.common.sanitizer import (
    redact_url as _central_redact_url,
)
from services.common.sanitizer import (
    sanitize_text as _central_sanitize_text,
)

#: How long a repeated failure stays quiet before it is worth saying again.
DEFAULT_WARN_COOLDOWN_S = 900

_last_warned: dict[str, float] = {}


def warn_periodically(
    logger: logging.Logger,
    key: str,
    message: str,
    *args: object,
    cooldown_s: float = DEFAULT_WARN_COOLDOWN_S,
) -> None:
    """Warn about a repeated failure, but not on every attempt.

    A dependency that is down for an hour used to be invisible (logged at
    debug) or a flood (a warning per poll). The first failure is a warning,
    repeats inside the cooldown drop to debug, and it warns again once the
    cooldown expires so a long outage stays visible.

    ``key`` identifies the failure so two unrelated ones do not silence each
    other; ``message``/``args`` are the usual logging pair.
    """
    now = time.monotonic()
    # `None` means "never warned", not "warned at monotonic 0". Using 0.0 as the
    # sentinel meant the first failure only warned once the machine had been up
    # for the whole cooldown: on a freshly booted host (a CI runner, a just
    # restarted box) the first real failure logged at debug.
    last = _last_warned.get(key)
    if last is None or now - last >= cooldown_s:
        _last_warned[key] = now
        logger.warning(message, *args)
    else:
        logger.debug(message, *args)


def describe_exc(exc: BaseException) -> str:
    """``TimeoutError`` or ``ClientOSError: [Errno 104] ...``: an exception as a log line can show it.

    ``f"{exc}"`` is empty for a timeout or a dropped connection, which left lines such
    as "request attempt 1/3 failed: " with nothing to say what went wrong.
    """
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


#: Query parameters whose values are credentials. A WebSocket or a webhook can
#: only carry its secret in the URL, and uvicorn's access log writes the whole
#: URL: the git-pull webhook token and the media token (``mt``) were both found
#: in plain text in the service logs (2026-11-13).
#
# ADR 004: delegate to the central sanitizer so rules live in one place.

SECRET_QUERY_KEYS = tuple(sorted(_SENSITIVE_QUERY_KEYS))

_SECRET_QUERY_RE = re.compile(
    r"([?&](?:" + "|".join(sorted(re.escape(k) for k in _SENSITIVE_QUERY_KEYS)) + r")=)[^&#\s\"]*",
    re.IGNORECASE,
)


def redact_query_secrets(text: str) -> str:
    """``text`` with the value of every credential query parameter replaced by ``***``."""
    if "=" not in text:
        return text
    # Fast path for URL-like strings.
    if "?" in text and " " not in text.strip():
        redacted = _central_redact_url(text)
        if redacted != text:
            return redacted
    return _SECRET_QUERY_RE.sub(r"\1***", text)


def redact_secrets(text: str, known: tuple[str, ...] | list[str] = ()) -> str:
    """``text`` with anything that looks like a credential replaced by ``***``.

    Delegates to the central sanitizer (ADR 004) while preserving this function's
    API for existing callers.
    """
    if not text:
        return text
    return _central_sanitize_text(text, known=known, replacement="***")


#: Environment variables whose names say they hold a credential.
_SECRET_ENV_NAME = re.compile(r"(PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|APIKEY|PRIVATE_KEY|PSK|_KEY$|CREDENTIAL)", re.I)


def secret_env_values(environ: dict[str, str] | None = None) -> tuple[str, ...]:
    """The values of this process's secret-looking environment variables, for ``redact_secrets(known=...)``.

    Read once at service start (the environment is not re-read per call).
    """
    import os

    env = os.environ if environ is None else environ
    return tuple(sorted({v for k, v in env.items() if _SECRET_ENV_NAME.search(k) and v and len(v) >= 8},
                        key=len, reverse=True))


class _RedactQuerySecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            record.args = tuple(redact_query_secrets(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.msg, str):
            record.msg = redact_query_secrets(record.msg)
        return True


def redact_access_log() -> None:
    """Mask credential query parameters in uvicorn's access log. Call once at import.

    WebSocket handshakes are logged on ``uvicorn.error`` (``"WebSocket /path?token=..." [accepted]``),
    not ``uvicorn.access``, so that logger is filtered too: the calls socket carries the caller's API key
    as ``?token=``, and it was written there in plain text.
    """
    for name in ("uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, _RedactQuerySecrets) for f in logger.filters):
            logger.addFilter(_RedactQuerySecrets())

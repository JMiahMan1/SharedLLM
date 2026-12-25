"""What the gateway and the chat service both need to know about a file in the family chat."""

from __future__ import annotations

import os

#: Headers of a stored file the gateway hands on to the browser, and nothing else.
FILE_HEADERS = (
    "Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition",
    "Content-Security-Policy", "X-Content-Type-Options", "Cache-Control", "ETag",
)
TOO_LARGE = "This file is too large. The limit is {mb} MB."


def max_mb() -> int:
    """The largest file, from ``CHAT_FILES_MAX_MB`` (default 100: a minute or so of phone video)."""
    try:
        return max(1, int(os.getenv("CHAT_FILES_MAX_MB", "") or 100))
    except ValueError:
        return 100


def max_bytes() -> int:
    return max_mb() * 1024 * 1024


def declared_size(value: str | None) -> int:
    """The Content-Length a client names, or 0. It is only a hint; the bytes are counted too."""
    return int(value) if value and value.isdigit() else 0

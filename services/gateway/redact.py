"""URL redaction for logging (BUG-06).

Delegates to the central sanitizer (ADR 004) so query-secret rules live in one
place. The public API is preserved for existing call sites.
"""
from services.common.sanitizer import (
    SENSITIVE_QUERY_KEYS,
    redact_url,
)

__all__ = ["SENSITIVE_QUERY_KEYS", "redact_url"]

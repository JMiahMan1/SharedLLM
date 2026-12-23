"""Centralized sanitizer (ADR 004).

Canonical implementation lives in :mod:`services.common.sanitizer` so every
service can import it. This module re-exports the same API at the ADR's named
path (``services/gateway/sanitizer.py``).
"""
from services.common.sanitizer import (
    REDACTED,
    SECRET_KEY_TOKENS,
    SECRET_KEYS,
    SENSITIVE_QUERY_KEYS,
    TOKEN_PATTERNS,
    redact_url,
    sanitize_dict,
    sanitize_key,
    sanitize_text,
)

__all__ = [
    "REDACTED",
    "SECRET_KEYS",
    "SECRET_KEY_TOKENS",
    "SENSITIVE_QUERY_KEYS",
    "TOKEN_PATTERNS",
    "redact_url",
    "sanitize_dict",
    "sanitize_key",
    "sanitize_text",
]

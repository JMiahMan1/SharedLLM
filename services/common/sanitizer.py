"""Centralized secret sanitization (ADR 004).

One place that knows what a secret looks like. Every service boundary that logs,
returns, or forwards structured data should scrub it through here instead of
carrying its own ad-hoc redaction list.

The key list and token patterns are intentionally conservative: when in doubt,
redact. A false redaction is a debugging annoyance; a leaked secret is an
incident.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "[REDACTED]"

# Keys known to contain secrets (case-insensitive). A key matches when one of
# these tokens appears as a whole token (delimited by start/end or a non-letter,
# so "api_key" matches "key" but "keyboard" does not).
SECRET_KEY_TOKENS = {
    "api_key",
    "apikey",
    "access_key",
    "accesskey",
    "auth_key",
    "authkey",
    "secret_key",
    "secretkey",
    "signing_key",
    "signingkey",
    "encryption_key",
    "encryptionkey",
    "master_key",
    "masterkey",
    "client_secret",
    "clientsecret",
    "token",
    "password",
    "passwd",
    "secret",
    "ha_token",
    "nextcloud_pass",
    "github_token",
    "gitlab_token",
    "git_token",
    "fernet_key",
    "fernetkey",
    "internal_secret",
    "authorization",
    "cookie",
    "access_token",
    "accesstoken",
    "refresh_token",
    "refreshtoken",
    "private_key",
    "privatekey",
    "preshared_key",
    "psk",
    "credential",
    "credentials",
}

# Back-compat name the ADR mentions explicitly.
SECRET_KEYS = SECRET_KEY_TOKENS

# Regex patterns for tokens that may appear in unstructured text or values.
TOKEN_PATTERNS = [
    re.compile(r"ghp_[a-zA-Z0-9]{20,}"),          # GitHub PAT (classic)
    re.compile(r"gho_[a-zA-Z0-9]{20,}"),          # GitHub OAuth
    re.compile(r"ghu_[a-zA-Z0-9]{20,}"),          # GitHub user-to-server
    re.compile(r"ghs_[a-zA-Z0-9]{20,}"),          # GitHub server-to-server
    re.compile(r"ghr_[a-zA-Z0-9]{20,}"),          # GitHub refresh
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),   # GitHub fine-grained PAT
    re.compile(r"glpat-[a-zA-Z0-9\-_]+"),          # GitLab PAT
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),        # OpenAI-style keys
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.DOTALL),
]

# Query parameter names whose values are credentials.
SENSITIVE_QUERY_KEYS = frozenset({
    "token", "mt", "api_key", "access_token", "refresh_token", "code",
    "key", "secret", "password", "passwd", "client_secret",
})

_QUERY_RE = re.compile(
    r"([?&](?:" + "|".join(sorted(re.escape(k) for k in SENSITIVE_QUERY_KEYS)) + r")=)[^&#\s\"]*",
    re.IGNORECASE,
)

# For text redaction of name=value / name: value assignments.
_SECRET_NAME = (
    r"[\w-]*(?:password|passwd|secret|api[_-]?key|apikey|access[_-]?token|refresh[_-]?token"
    r"|auth[_-]?token|private[_-]?key|preshared[_-]?key|psk|token|credential|fernet[_-]?key"
    r"|internal[_-]?secret)"
)
_SECRET_ASSIGN_RE = re.compile(
    r"(?P<k>[\"']?\b" + _SECRET_NAME + r"\b[\"']?\s*[:=]\s*[\"']?)(?P<v>[A-Za-z0-9._~+/=-]{8,})",
    re.IGNORECASE,
)
_SECRET_HEADER_RE = re.compile(
    r"(?P<k>\b(?:authorization|x-internal-secret|x-api-key|cookie|set-cookie)\b[\"']?\s*[:=]\s*[\"']?)"
    r"(?:(?:bearer|basic|token)\s+)?(?P<v>[^\s\"',;\[\]]{6,})",
    re.IGNORECASE,
)


def _key_is_secret(key: str) -> bool:
    """True when ``key`` names a secret field.

    Matches on token boundaries so ``api_key``/``my-token``/``token`` match but
    ``keyboard``/``monkey`` do not. Also catches common exact camelCase forms.
    """
    lowered = key.lower()
    # Fast path: exact or common delimited forms.
    if lowered in SECRET_KEY_TOKENS:
        return True
    # Token-boundary match: the secret token appears bounded by non-alpha chars.
    for token in SECRET_KEY_TOKENS:
        # Build a boundary pattern per token (cached by Python's re cache is fine,
        # but this list is tiny so a simple check is cheaper to reason about).
        idx = 0
        while True:
            pos = lowered.find(token, idx)
            if pos == -1:
                break
            before = lowered[pos - 1] if pos > 0 else ""
            after_pos = pos + len(token)
            after = lowered[after_pos] if after_pos < len(lowered) else ""
            before_ok = pos == 0 or not before.isalpha()
            after_ok = after_pos == len(lowered) or not after.isalpha()
            if before_ok and after_ok:
                return True
            idx = pos + 1
    # CamelCase: "apiKey", "accessToken", "clientSecret" etc.
    # Only match when the suffix is a real camelCase word boundary (preceded by
    # a lowercase letter or digit and the original has the marker capitalized),
    # not natural words like "monkey"/"donkey".
    camel_markers = (
        "ApiKey", "PrivateKey", "SecretKey", "AccessKey", "FernetKey",
        "SigningKey", "EncryptionKey", "MasterKey", "AuthKey",
        "Token", "Secret", "Password", "Passwd", "Credential",
    )
    for marker in camel_markers:
        if key.endswith(marker) and len(key) > len(marker):
            prev = key[-len(marker) - 1]
            if prev.islower() or prev.isdigit() or prev == '_':
                return True
    return False


def sanitize_key(key: str, value: Any) -> Any:
    """Redact ``value`` if ``key`` names a secret or the value looks like a token."""
    if _key_is_secret(str(key)):
        return REDACTED
    if isinstance(value, str) and value:
        for pattern in TOKEN_PATTERNS:
            if pattern.search(value):
                return REDACTED
    return value


def sanitize_dict(data: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secrets in a dict/list structure.

    Non-dict/list scalars are returned unchanged (use :func:`sanitize_text` for
    raw strings). Depth-limited to avoid pathological recursion.
    """
    if _depth > 20:
        return REDACTED
    if isinstance(data, dict):
        result: dict[str, Any] = {}
        for k, v in data.items():
            key = str(k)
            if _key_is_secret(key):
                result[key] = REDACTED
                continue
            if isinstance(v, dict):
                result[key] = sanitize_dict(v, _depth=_depth + 1)
            elif isinstance(v, (list, tuple)):
                result[key] = [
                    sanitize_dict(item, _depth=_depth + 1)
                    if isinstance(item, (dict, list, tuple))
                    else sanitize_key(key, item)
                    for item in v
                ]
            else:
                result[key] = sanitize_key(key, v)
        return result
    if isinstance(data, list):
        return [sanitize_dict(item, _depth=_depth + 1) for item in data]
    if isinstance(data, tuple):
        return [sanitize_dict(item, _depth=_depth + 1) for item in data]
    return data


def sanitize_text(
    text: str,
    *,
    known: tuple[str, ...] | list[str] = (),
    replacement: str = REDACTED,
) -> str:
    """Redact secret-looking content from a free-form string.

    Catches credential query params, auth headers, bearer/JWT/key shapes,
    ``name=value`` secret assignments, and any exact ``known`` secret values.
    """
    if not text:
        return text
    out = str(text)
    # Exact known values first (longest first so a prefix doesn't partial-match).
    for value in sorted((v for v in known if v and len(v) >= 8), key=len, reverse=True):
        if value in out:
            out = out.replace(value, replacement)
    out = _QUERY_RE.sub(r"\1***", out) if "=" in out else out
    out = _SECRET_HEADER_RE.sub(lambda m: m.group("k") + replacement, out)
    out = _SECRET_ASSIGN_RE.sub(lambda m: m.group("k") + replacement, out)
    for pattern in TOKEN_PATTERNS:
        out = pattern.sub(
            lambda m: "Bearer " + replacement if m.group(0)[:6].lower() == "bearer" else replacement,
            out,
        )
    return out


def redact_url(url: str) -> str:
    """Return ``url`` with sensitive query-parameter values masked.

    Preserves non-sensitive query params, path, host and fragment. Never raises;
    on parse failure falls back to regex, then to ``<redacted>``.
    """
    if not url or "?" not in url:
        return url
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        redacted = [
            (k, "***" if (k.lower() in SENSITIVE_QUERY_KEYS or _key_is_secret(k)) else v)
            for k, v in pairs
        ]
        if redacted == pairs:
            return url
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(redacted, safe="*"), parts.fragment)
        )
    except Exception:
        try:
            masked = _QUERY_RE.sub(r"\1***", url)
            if masked != url:
                return masked
            return "<redacted>"
        except Exception:
            return "<redacted>"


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

"""Zero-secret capability broker for Alpaca Curator on opted-in ``dev`` workspaces.

A hosted Curator worker NEVER receives ``.env`` files, ``env_enc`` secrets,
or git credentials. Instead, the gateway mints a short-lived, HMAC-signed
lease bound to one ``privacy == "dev"`` workspace (and optional feature
branch). Curator calls scoped broker endpoints with that lease token; this
module injects workspace secrets ONLY into the local subprocess environment
and scrubs every secret value (plus common token patterns) before returning
stdout/stderr.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException

from services.config import INTERNAL_SECRET
from services.workspace_runtime.crypto import decrypt

VALID_PRIVACY_VALUES = frozenset({"private", "dev"})
PROTECTED_BRANCHES = frozenset({"main", "master", "microservices", "production", "prod", "release"})
MAX_LEASE_TTL_SECONDS = 14400
DEFAULT_LEASE_TTL_SECONDS = 3600
MAX_OUTPUT_CHARS = 12_000

_REVOKED_LEASES: set[str] = set()

_GENERIC_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----[\s\S]*?-----END [A-Z ]+ PRIVATE KEY-----"),
    re.compile(r"(?i)((?:password|token|secret|api[_-]?key|passphrase)\s*[:=]\s*)\S+"),
)


def _signing_key() -> bytes:
    secret = (os.environ.get("INTERNAL_SECRET") or INTERNAL_SECRET or "").strip()
    if not secret:
        raise RuntimeError("INTERNAL_SECRET is required to sign Curator broker leases.")
    return hashlib.sha256(f"curator-broker:{secret}".encode()).digest()


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def validate_workspace_privacy(
    privacy: str | None,
    sync_mode: str | None,
    curator_worktree: str | None = None,
) -> tuple[str, str | None]:
    """Validate privacy ('private'|'dev') and optional curator_worktree name."""
    norm = str(privacy or "private").strip().lower()
    if norm not in VALID_PRIVACY_VALUES:
        raise HTTPException(status_code=400, detail="privacy must be 'private' or 'dev'")
    if norm == "dev" and str(sync_mode or "").strip().lower() == "nextcloud":
        raise HTTPException(
            status_code=400,
            detail="Nextcloud-synced workspaces must stay 'private' and cannot use Alpaca Curator.",
        )
    wt_val: str | None = None
    if curator_worktree is not None:
        raw = str(curator_worktree).strip()
        if raw:
            if "/" in raw or "\\" in raw or raw in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", raw):
                raise HTTPException(
                    status_code=400,
                    detail="curator_worktree must be a simple folder name (letters, digits, ., _, -)",
                )
            wt_val = raw
    return norm, wt_val


def mint_lease(
    workspace_id: str,
    *,
    branch: str = "",
    issued_by: str = "gateway",
    ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
) -> dict[str, Any]:
    """Create a signed, expiring Curator broker lease bound to one workspace."""
    ttl = max(60, min(int(ttl_seconds or DEFAULT_LEASE_TTL_SECONDS), MAX_LEASE_TTL_SECONDS))
    now = int(time.time())
    lease_id = f"cbl_{uuid.uuid4().hex[:16]}"
    payload = {
        "lease_id": lease_id,
        "workspace_id": str(workspace_id),
        "branch": str(branch or "").strip(),
        "issued_by": str(issued_by or "gateway")[:64],
        "iat": now,
        "exp": now + ttl,
    }
    encoded = _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64e(hmac.new(_signing_key(), encoded.encode("ascii"), hashlib.sha256).digest())
    token = f"{encoded}.{sig}"
    return {
        "lease_id": lease_id,
        "workspace_id": payload["workspace_id"],
        "branch": payload["branch"],
        "expires_at": payload["exp"],
        "ttl_seconds": ttl,
        "token": token,
    }


def revoke_lease(lease_id: str) -> None:
    if lease_id:
        _REVOKED_LEASES.add(str(lease_id).strip())


def verify_lease(auth_header: str | None, expected_workspace_id: str) -> dict[str, Any]:
    """Validate Authorization: Bearer <lease_token> against signature, expiry, and workspace."""
    raw = str(auth_header or "").strip()
    if not raw.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Curator broker Bearer token")
    token = raw[7:].strip()
    parts = token.split(".")
    if len(parts) != 2:
        raise HTTPException(status_code=401, detail="Malformed Curator broker token")
    encoded, sig = parts
    expected_sig = _b64e(hmac.new(_signing_key(), encoded.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=401, detail="Invalid Curator broker token signature")
    try:
        payload = json.loads(_b64d(encoded).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=401, detail="Corrupt Curator broker token payload") from None
    lease_id = str(payload.get("lease_id") or "")
    if lease_id in _REVOKED_LEASES:
        raise HTTPException(status_code=401, detail="Curator broker lease has been revoked")
    if int(payload.get("exp") or 0) < int(time.time()):
        raise HTTPException(status_code=401, detail="Curator broker lease has expired")
    if str(payload.get("workspace_id") or "") != str(expected_workspace_id):
        raise HTTPException(status_code=403, detail="Curator broker lease is scoped to a different workspace")
    return payload


def decrypt_workspace_env(ws: Any) -> dict[str, str]:
    """Decrypt workspace.env_enc into a plain dict for server-side subprocess injection only."""
    raw_enc = getattr(ws, "env_enc", None)
    if not raw_enc:
        return {}
    try:
        parsed = json.loads(decrypt(raw_enc) or "{}")
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if k and v is not None}


def redact_broker_output(text: str, secret_values: Iterable[str] = ()) -> str:
    """Scrub exact workspace secret values and generic credential patterns from output."""
    if not text:
        return ""
    out = str(text)
    # Exact secret values first (longest first so substrings do not leave fragments).
    cleaned_vals = sorted(
        {str(v) for v in secret_values if v and len(str(v)) >= 4},
        key=len,
        reverse=True,
    )
    for val in cleaned_vals:
        out = out.replace(val, "[REDACTED]")
        url_val = quote(val, safe="")
        if url_val != val and len(url_val) >= 4:
            out = out.replace(url_val, "[REDACTED]")

    # Generic credential regexes.
    for pat in _GENERIC_SECRET_PATTERNS:
        out = pat.sub(r"\1[REDACTED]", out) if pat.groups else pat.sub("[REDACTED]", out)

    result = out
    if len(result) > MAX_OUTPUT_CHARS:
        result = result[: MAX_OUTPUT_CHARS - 32] + "\n...[truncated by broker]..."
    return result


def is_protected_branch(branch: str) -> bool:
    norm = str(branch or "").strip().lower()
    if norm.startswith("refs/heads/"):
        norm = norm[len("refs/heads/"):]
    return norm in PROTECTED_BRANCHES or not norm


def _safe_target(target: str) -> str:
    t = str(target or "").strip()
    if not t or t.startswith("-") or os.path.isabs(t) or ".." in Path(t).parts:
        raise HTTPException(status_code=400, detail=f"Unsafe test target: {target!r}")
    return t


def _broker_subprocess_env(ws: Any) -> tuple[dict[str, str], list[str]]:
    ws_env = decrypt_workspace_env(ws)
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "PYTHONUNBUFFERED": "1",
    }
    env.update(ws_env)
    return env, list(ws_env.values())


def broker_status(ws_dir: Path, ws: Any) -> dict[str, Any]:
    """Return non-secret git status and workspace metadata for a leased dev workspace."""
    branch = ""
    head = ""
    dirty_count = 0
    if (ws_dir / ".git").exists():
        for cmd, key in (
            (["git", "rev-parse", "--abbrev-ref", "HEAD"], "branch"),
            (["git", "rev-parse", "--short", "HEAD"], "head"),
            (["git", "status", "--porcelain"], "status"),
        ):
            res = subprocess.run(cmd, cwd=str(ws_dir), capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                if key == "branch":
                    branch = res.stdout.strip()
                elif key == "head":
                    head = res.stdout.strip()
                else:
                    dirty_count = len([ln for ln in res.stdout.splitlines() if ln.strip()])
    return {
        "status": "SUCCESS",
        "workspace_id": getattr(ws, "id", ""),
        "privacy": getattr(ws, "privacy", "private"),
        "curator_worktree": getattr(ws, "curator_worktree", None),
        "branch": branch,
        "head": head,
        "dirty_files": dirty_count,
        "has_broker_secrets": bool(getattr(ws, "env_enc", None)),
    }


def broker_run_tests(
    ws_dir: Path,
    ws: Any,
    *,
    runner_kind: str = "pytest",
    targets: list[str] | None = None,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    """Run an allowlisted test/lint runner with server-side workspace secrets; scrub all output."""
    kind = str(runner_kind or "pytest").strip().lower()
    safe_targets = [_safe_target(t) for t in (targets or [])][:20]
    if kind == "pytest":
        cmd = [sys.executable, "-m", "pytest", "-q", *safe_targets]
    elif kind == "ruff":
        cmd = ["ruff", "check", *(safe_targets or ["."])]
    elif kind == "vitest":
        cmd = ["npx", "vitest", "run", *safe_targets]
    else:
        raise HTTPException(status_code=400, detail="runner must be one of: pytest, ruff, vitest")

    env, secret_vals = _broker_subprocess_env(ws)
    timeout = max(5, min(int(timeout_seconds or 180), 600))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ws_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "status": "SUCCESS" if proc.returncode == 0 else "FAILED",
            "runner": kind,
            "returncode": proc.returncode,
            "passed": proc.returncode == 0,
            "stdout": redact_broker_output(proc.stdout, secret_vals),
            "stderr": redact_broker_output(proc.stderr, secret_vals),
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "status": "FAILED",
            "runner": kind,
            "returncode": 124,
            "passed": False,
            "stdout": redact_broker_output((exc.stdout or "") if isinstance(exc.stdout, str) else "", secret_vals),
            "stderr": f"Test runner timed out after {timeout}s.",
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=f"Test runner binary not found: {exc.filename}") from None


def broker_git_push(
    ws_dir: Path,
    ws: Any,
    *,
    branch: str,
    leased_branch: str = "",
    remote: str = "origin",
) -> dict[str, Any]:
    """Push a non-protected feature branch using server-side workspace credentials only."""
    target_branch = str(branch or "").strip()
    if is_protected_branch(target_branch):
        raise HTTPException(
            status_code=403,
            detail=f"Curator broker refuses pushing to protected branch '{target_branch}'. Use a feature branch.",
        )
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,120}", target_branch) or target_branch.startswith("-") or ".." in target_branch:
        raise HTTPException(status_code=400, detail=f"Invalid branch name: {target_branch!r}")
    if leased_branch and leased_branch != target_branch:
        raise HTTPException(
            status_code=403,
            detail=f"Curator broker lease only permits branch '{leased_branch}', not '{target_branch}'.",
        )
    rem = str(remote or "origin").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", rem):
        raise HTTPException(status_code=400, detail=f"Invalid git remote: {rem!r}")

    env, secret_vals = _broker_subprocess_env(ws)
    # Never allow force push; explicit refspec without '+'.
    proc = subprocess.run(
        ["git", "push", rem, f"refs/heads/{target_branch}:refs/heads/{target_branch}"],
        cwd=str(ws_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return {
        "status": "SUCCESS" if proc.returncode == 0 else "FAILED",
        "branch": target_branch,
        "remote": rem,
        "returncode": proc.returncode,
        "stdout": redact_broker_output(proc.stdout, secret_vals),
        "stderr": redact_broker_output(proc.stderr, secret_vals),
    }

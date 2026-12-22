#!/usr/bin/env python3
"""Change INTERNAL_SECRET in the server's .env without any secret ever being printed.

Used by scripts/rotate_internal_secret.sh; standard library only, so it runs with the
host's python3. Every write is atomic (a temporary file in the same directory, then a
rename) and keeps the file's mode; nothing else in the file changes.

    internal_secret_env.py status       --env .env   # which key is set, as one-way fingerprint
    internal_secret_env.py stage-new    --env .env   # INTERNAL_SECRET -> INTERNAL_SECRET_PREVIOUS, a new INTERNAL_SECRET
    internal_secret_env.py drop-previous --env .env  # remove INTERNAL_SECRET_PREVIOUS
    internal_secret_env.py rotate       --env .env   # stage-new + drop-previous (for automation)

``stage-new`` refuses to run while INTERNAL_SECRET_PREVIOUS is already set (a rotation is in
progress: finish it before starting another). The new key is made here from os.urandom and
goes straight into the file; it is never printed, never in an argument, never in the
environment of another process.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import tempfile

_LINE = re.compile(r"^(?P<export>export\s+)?(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>.*)$")


class EnvError(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"internal_secret_env: {message}")


def _value(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    return raw


def read_env(path: str) -> tuple[list[str], dict[str, str]]:
    if not os.path.exists(path):
        raise EnvError(f"{path} does not exist")
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    values: dict[str, str] = {}
    for line in lines:
        m = _LINE.match(line.strip())
        if m:
            values[m.group("key")] = _value(m.group("value"))
    return lines, values


def fingerprint(key: str | None) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12] if key else ""


def new_key() -> str:
    """Generate a new INTERNAL_SECRET (32 bytes, base64url encoded)."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def write_env(path: str, lines: list[str]) -> None:
    st = os.stat(path)
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
        # Not root: the file stays ours, which it already was to be writable.
        with contextlib.suppress(PermissionError):
            os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _set(lines: list[str], key: str, value: str | None, after: str | None = None) -> list[str]:
    """Replace ``key``'s line (or drop it when value is None); add it after ``after`` when missing."""
    out: list[str] = []
    found = False
    for line in lines:
        m = _LINE.match(line.strip())
        if m and m.group("key") == key:
            found = True
            if value is not None:
                out.append(f"{key}={value}")
            continue
        out.append(line)
    if not found and value is not None:
        index = len(out)
        if after:
            for i, line in enumerate(out):
                m = _LINE.match(line.strip())
                if m and m.group("key") == after:
                    index = i + 1
                    break
        out.insert(index, f"{key}={value}")
    return out


def status(path: str) -> dict[str, object]:
    _, values = read_env(path)
    current = values.get("INTERNAL_SECRET") or ""
    previous = [p.strip() for p in (values.get("INTERNAL_SECRET_PREVIOUS") or "").split(",") if p.strip()]
    mode = stat.S_IMODE(os.stat(path).st_mode)
    return {
        "env": os.path.abspath(path),
        "internal_secret": fingerprint(current),
        "previous": [fingerprint(p) for p in previous],
        "rotating": bool(previous),
        "mode": oct(mode),
        "readable_by_others": bool(mode & 0o077),
    }


def stage_new(path: str) -> dict[str, object]:
    lines, values = read_env(path)
    current = values.get("INTERNAL_SECRET") or ""
    if not current:
        raise EnvError("INTERNAL_SECRET is not set in the .env; there is nothing to rotate from")
    if (values.get("INTERNAL_SECRET_PREVIOUS") or "").strip():
        raise EnvError(
            "INTERNAL_SECRET_PREVIOUS is already set: a rotation is in progress. Finish it "
            "(rotate_internal_secret.sh rotate, then finalize) before starting another"
        )
    fresh = new_key()
    lines = _set(lines, "INTERNAL_SECRET", fresh)
    lines = _set(lines, "INTERNAL_SECRET_PREVIOUS", current, after="INTERNAL_SECRET")
    write_env(path, lines)
    return status(path)


def drop_previous(path: str) -> dict[str, object]:
    lines, values = read_env(path)
    if not (values.get("INTERNAL_SECRET_PREVIOUS") or "").strip():
        return status(path)
    write_env(path, _set(lines, "INTERNAL_SECRET_PREVIOUS", None))
    return status(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Change INTERNAL_SECRET in a .env without printing any secret.")
    parser.add_argument("command", choices=("status", "stage-new", "drop-previous", "rotate"))
    parser.add_argument("--env", default=".env", help="the .env to read and change (default: ./.env)")
    args = parser.parse_args(argv)
    if args.command == "status":
        result = status(args.env)
    elif args.command == "stage-new":
        result = stage_new(args.env)
    elif args.command == "drop-previous":
        result = drop_previous(args.env)
    else:  # rotate
        result = stage_new(args.env)
        result = drop_previous(args.env)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

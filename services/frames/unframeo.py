"""Thin wrapper around the ``unframeo`` CLI.

The binary is run as a separate process with an argument list (no shell), a
time limit, and captured output.  The config file (which holds the private key)
is never read, printed, or included in errors.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("frames.unframeo")

DEFAULT_BIN = os.getenv("UNFRAMEO_BIN", "unframeo")
PAIR_TIMEOUT_S = int(os.getenv("FRAME_PAIR_TIMEOUT_S", "120"))
SEND_TIMEOUT_S = int(os.getenv("FRAME_SEND_TIMEOUT_S", "120"))
INFO_TIMEOUT_S = int(os.getenv("FRAME_INFO_TIMEOUT_S", "30"))

# unframeo speaks to a real frame over the network; give it a bounded time.
MAX_TIMEOUT_S = 300


def _timeout(value: int) -> int:
    if value <= 0:
        return 120
    return min(value, MAX_TIMEOUT_S)


@dataclass
class RunResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    def summary(self, *, limit: int = 400) -> str:
        text = " ".join((self.stderr or self.stdout or "").split())
        if len(text) > limit:
            text = text[: limit - 3] + "..."
        return text


def _safe_env() -> dict[str, str]:
    # Pass only what the tool needs to run.  The frame key lives in a config
    # file, not in the environment, and service secrets must not be inherited.
    env: dict[str, str] = {}
    for key in ("PATH", "HOME", "TZ", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


async def run_unframeo(
    args: list[str],
    *,
    config_path: str | Path,
    timeout_s: int,
    stdin_bytes: bytes | None = None,
) -> RunResult:
    """Run ``unframeo`` with ``-config <path>`` and the given args.

    Never uses a shell.  Never logs or returns the config/key contents.
    """
    cfg = str(config_path)
    cmd = [DEFAULT_BIN, "-config", cfg, *args]
    # Log only the subcommand name and non-sensitive flags (no paths, no captions
    # are logged here either to stay safe; the caller logs the action).
    safe_cmd = [DEFAULT_BIN, "-config", "<config>", *[a for a in args if not a.startswith("/")]]
    log.info("unframeo start: %s", " ".join(safe_cmd[:6]))
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_safe_env(),
        )
    except FileNotFoundError:
        return RunResult(ok=False, returncode=127, stdout="", stderr="The picture frame tool is not installed.")
    except Exception as exc:
        return RunResult(ok=False, returncode=1, stdout="", stderr=f"Could not start the picture frame tool: {type(exc).__name__}")

    timed_out = False
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(input=stdin_bytes), timeout=_timeout(timeout_s))
    except TimeoutError:
        timed_out = True
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=5)
        except Exception:
            stdout_b, stderr_b = b"", b""
    except Exception as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        return RunResult(ok=False, returncode=1, stdout="", stderr=f"Picture frame tool failed: {type(exc).__name__}")

    stdout = (stdout_b or b"").decode("utf-8", errors="replace").strip()
    stderr = (stderr_b or b"").decode("utf-8", errors="replace").strip()
    rc = proc.returncode if proc.returncode is not None else 1
    if timed_out:
        return RunResult(ok=False, returncode=rc, stdout=stdout, stderr="The frame did not answer in time.", timed_out=True)
    return RunResult(ok=rc == 0, returncode=rc, stdout=stdout, stderr=stderr)


def is_unreachable(result: RunResult) -> bool:
    """True when the failure looks like an offline/unreachable frame."""
    if result.timed_out:
        return True
    text = f"{result.stdout}\n{result.stderr}".lower()
    markers = [
        "did not answer",
        "off the network",
        "switched off",
        "could not be reached",
        "timed out",
        "timeout",
        "no route",
        "connection refused",
        "network is unreachable",
        "temporary failure",
        "i/o timeout",
        "deadline exceeded",
        "no such host",
        "dial tcp",
        "dial udp",
        "error dialing",
    ]
    return any(m in text for m in markers)


def is_code_refused(result: RunResult) -> bool:
    text = f"{result.stdout}\n{result.stderr}".lower()
    return (
        "did not recognise that code" in text
        or "code was not accepted" in text
        or "pairing failed" in text
        or "not accepted" in text
    )


async def pair_frame(*, config_path: str | Path, frame_id: str, code: str, timeout_s: int = PAIR_TIMEOUT_S) -> RunResult:
    # -frame names the frame in the config; it must be a stable id (never the
    # display name).  code is positional.  Options come before the command.
    return await run_unframeo(
        ["-timeout", f"{_timeout(timeout_s)}s", "-frame", frame_id, "pair", code],
        config_path=config_path,
        timeout_s=_timeout(timeout_s) + 10,
    )


async def send_picture(
    *,
    config_path: str | Path,
    frame_id: str,
    image_path: str | Path,
    caption: str = "",
    fit: bool = False,
    timeout_s: int = SEND_TIMEOUT_S,
) -> RunResult:
    # Options must come before the command: unframeo stops reading options at the
    # first non-option word, and "send" is not a command that takes options after
    # its name.  -frame is the stable frame id (never the display name).
    args = ["-timeout", f"{_timeout(timeout_s)}s", "-json", "-frame", frame_id]
    if caption:
        args.extend(["-caption", caption])
    if fit:
        args.append("-fit")
    args.extend(["send", str(image_path)])
    return await run_unframeo(args, config_path=config_path, timeout_s=_timeout(timeout_s) + 10)


async def forget_frame(*, config_path: str | Path, frame_id: str, timeout_s: int = 30) -> RunResult:
    # Local config operation; short timeout.  Use the stable frame id.
    return await run_unframeo(["forget", frame_id], config_path=config_path, timeout_s=timeout_s)

"""Thin wrapper around the ``unframeo`` CLI.

The binary is run as a separate process with an argument list (no shell), a
time limit, and captured output.  The config file (which holds the private key)
is never read, printed, or included in errors.
"""
from __future__ import annotations

import asyncio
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
    # Inherit the process environment (PATH/SSL/etc.) so the tool can run in the
    # container.  The frame key lives in a config file, not in the environment.
    return dict(os.environ)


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
    except asyncio.TimeoutError:
        timed_out = True
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=5)
        except Exception:
            stdout_b, stderr_b = b"", b""
    except Exception as exc:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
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


async def pair_frame(*, config_path: str | Path, frame_name: str, code: str, timeout_s: int = PAIR_TIMEOUT_S) -> RunResult:
    # -frame sets the name in the config; code is positional.
    return await run_unframeo(
        ["-timeout", f"{_timeout(timeout_s)}s", "-frame", frame_name, "pair", code],
        config_path=config_path,
        timeout_s=_timeout(timeout_s) + 10,
    )


async def send_picture(
    *,
    config_path: str | Path,
    frame_name: str,
    image_path: str | Path,
    caption: str = "",
    fit: bool = False,
    timeout_s: int = SEND_TIMEOUT_S,
) -> RunResult:
    args = ["-timeout", f"{_timeout(timeout_s)}s", "-json", "-frame", frame_name, "send"]
    if caption:
        args.extend(["-caption", caption])
    if fit:
        args.append("-fit")
    args.append(str(image_path))
    return await run_unframeo(args, config_path=config_path, timeout_s=_timeout(timeout_s) + 10)


async def forget_frame(*, config_path: str | Path, frame_name: str, timeout_s: int = 30) -> RunResult:
    # Local config operation; short timeout.
    return await run_unframeo(["forget", frame_name], config_path=config_path, timeout_s=timeout_s)

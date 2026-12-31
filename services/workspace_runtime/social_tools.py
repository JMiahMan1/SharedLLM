"""Social workspace tools (images/cards/devotional/music/voiceover/reel compose).

These are small, testable tool functions. External side effects (studio
commands, ffmpeg, bible service, publish) are injected/mocked in tests so CI
has zero live external network calls.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

from services.common.social.publish_gate import CONFIRM_WORD, SocialPublishGate


class SocialToolError(ValueError):
    pass


def _run(cmd: list[str], *, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)


def make_text_card(*, text: str, out_path: str, width: int = 1080, height: int = 1080,
                   bg: str = "#1f4d3a", fg: str = "#f7f3e8") -> dict[str, Any]:
    """Create a simple text-on-background card as an SVG (no external deps)."""
    if not text or not text.strip():
        raise SocialToolError("text is required")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    # Minimal SVG card (readable at 100%/130% because text is large and vector).
    safe = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    lines = [line.strip() for line in safe.splitlines() if line.strip()] or [safe.strip()]
    y = 180
    tspans = []
    for line in lines[:12]:
        tspans.append(f'<tspan x="{width/2}" y="{y}">{line}</tspan>')
        y += 72
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <rect width="100%" height="100%" fill="{bg}"/>
  <text font-family="DejaVu Sans, Arial, sans-serif" font-size="56" fill="{fg}" text-anchor="middle">
    {''.join(tspans)}
  </text>
</svg>'''
    Path(out_path).write_text(svg, encoding="utf-8")
    return {"kind": "text_card", "path": out_path, "width": width, "height": height}


def verify_devotional(*, text: str, scripture_reference: str, bible_lookup: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    """Bible-verify a short devotional by confirming the reference resolves.

    `bible_lookup(reference)` must return a dict with at least `ok`/`text` or
    raise. This keeps verification hermetic in tests and uses the real bible
    service when wired.
    """
    if not text or not text.strip():
        raise SocialToolError("devotional text is required")
    if not scripture_reference or not scripture_reference.strip():
        raise SocialToolError("scripture_reference is required for Bible verification")
    result = bible_lookup(scripture_reference.strip())
    if not result or not result.get("ok"):
        raise SocialToolError(f"Bible reference could not be verified: {scripture_reference}")
    return {
        "kind": "devotional",
        "verified": True,
        "scripture_reference": scripture_reference.strip(),
        "scripture_text": result.get("text", ""),
        "devotional_text": text.strip(),
    }


def run_studio_tool(*, studio_script: str, args: list[str], runner: Callable[..., Any] = _run, cwd: str | None = None) -> dict[str, Any]:
    """Run a local studio command (picture/speak/music/...) and return result."""
    if not studio_script:
        raise SocialToolError("studio_script is required")
    cmd = ["bash", studio_script, *args]
    proc = runner(cmd, cwd=cwd)
    if proc.returncode != 0:
        raise SocialToolError(f"studio command failed: {(proc.stderr or proc.stdout or '').strip()[:400]}")
    return {"ok": True, "stdout": (proc.stdout or "").strip(), "stderr": (proc.stderr or "").strip(), "cmd": cmd}


def compose_reel(*, image_or_video: str, audio_path: str | None, out_path: str, ffmpeg: str = "ffmpeg",
                 runner: Callable[..., Any] = _run) -> dict[str, Any]:
    """Compose a simple Reel/video from a still image (or video) + optional audio."""
    if not image_or_video:
        raise SocialToolError("image_or_video is required")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    if audio_path:
        cmd = [ffmpeg, "-y", "-loop", "1", "-i", image_or_video, "-i", audio_path,
               "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac", "-b:a", "192k",
               "-pix_fmt", "yuv420p", "-shortest", out_path]
    else:
        cmd = [ffmpeg, "-y", "-loop", "1", "-i", image_or_video,
               "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-t", "5", out_path]
    proc = runner(cmd)
    if proc.returncode != 0:
        raise SocialToolError(f"ffmpeg compose failed: {(proc.stderr or proc.stdout or '').strip()[:400]}")
    return {"kind": "reel", "path": out_path, "audio_path": audio_path, "cmd": cmd}


def build_preview_payload(*, kind: str, caption: str, asset_path: str, devotional: dict | None = None) -> dict[str, Any]:
    if kind not in {"image", "carousel", "reel"}:
        raise SocialToolError("kind must be image, carousel, or reel")
    if not asset_path:
        raise SocialToolError("asset_path is required")
    payload = {"kind": kind, "caption": caption or "", "asset_path": asset_path}
    if devotional:
        payload["devotional"] = devotional
    return payload

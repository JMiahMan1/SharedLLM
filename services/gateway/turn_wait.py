"""Waiting for the model with a person in front of the screen.

The local AI does one thing at a time: a picture or a song has the graphics
cards to itself, and chats wait in line. A turn that gave up at once showed an
error where only patience was needed. ``wait_in_line`` keeps the turn in line
and reports why it waits, so the page can say so.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

log = logging.getLogger("gateway.turn_wait")

#: A picture takes minutes and several may be in line; after this long something is wrong.
WAIT_LIMIT_S = 1800.0
#: How often the reason is looked up, and how long a refused request waits before it asks again.
LOOK_EVERY_S = 4.0
#: An answer usually begins within this time; before it nothing is said about waiting.
PATIENCE_S = 3.0

Emit = Callable[[dict[str, Any]], Awaitable[None]]


def _plain(model: Any) -> str:
    return str(model or "").lower().removesuffix(":latest")


def why_it_waits(runtime: dict[str, Any], model: str) -> str | None:
    """``picture``, ``song``, ``loading``, ``line`` or None, from the proxy's ``/admin/runtime``."""
    busy = runtime.get("cards_busy_with")
    if busy:
        return str(busy)
    loaded = {_plain(entry.get(key)) for entry in runtime.get("loaded_models") or [] if isinstance(entry, dict)
              for key in ("name", "backend_model")}
    if _plain(model) not in loaded:
        return "loading"
    for name, waiters in (runtime.get("slot_waiters") or {}).items():
        if _plain(name) == _plain(model) and (waiters or {}).get("total"):
            return "line"
    return None


async def ask_why(model: str) -> str | None:
    """The reason right now; None also when the server does not say (a cloud provider, an older proxy)."""
    from services.gateway.main import shared_http_client
    from services.gateway.orchestrator import get_llm_settings

    settings = await get_llm_settings()
    url = str(settings.get("llm_local_url") or "").rstrip("/")
    if not url or settings.get("active_llm_provider", "ollama") != "ollama":
        return None
    async with shared_http_client() as client:
        resp = await client.get(f"{url}/admin/runtime", timeout=aiohttp.ClientTimeout(total=5.0),
                                headers={"X-Request-Source": "shared-llm/admin"})
        if resp.status != 200:
            return None
        return why_it_waits(await resp.json(), model)


async def _report(emit: Emit, model: str, begun: float, heard: asyncio.Event) -> None:
    """Say why the turn waits until the model is heard. Never fails the turn."""
    told = False
    await asyncio.sleep(PATIENCE_S)
    while not heard.is_set():
        reason = None
        with contextlib.suppress(Exception):
            reason = await ask_why(model)
        if heard.is_set():
            return
        if reason or told:
            await emit({"type": "waiting", "reason": reason, "seconds": int(time.monotonic() - begun)})
            told = bool(reason)
        await asyncio.sleep(LOOK_EVERY_S)


async def wait_in_line(
    call: Callable[[Callable[[Any], Awaitable[None]] | None], Awaitable[dict[str, Any]]],
    *,
    emit: Emit,
    model: str,
    on_chunk: Callable[[Any], Awaitable[None]] | None,
    refused: Callable[[Exception], bool],
) -> dict[str, Any]:
    """``call(on_chunk)``, asked again while the server is full, for at most ``WAIT_LIMIT_S``.

    ``refused`` tells a full server from a real failure, which is raised at once.
    """
    begun, heard = time.monotonic(), asyncio.Event()

    async def listening(chunk: Any) -> None:
        heard.set()
        if on_chunk:
            await on_chunk(chunk)

    reporter = asyncio.create_task(_report(emit, model, begun, heard))
    try:
        while True:
            try:
                return await call(listening)
            except Exception as exc:
                if not refused(exc) or heard.is_set() or time.monotonic() - begun > WAIT_LIMIT_S:
                    raise
                log.info("the model server is full; the turn stays in line (%.0f s so far)", time.monotonic() - begun)
                await asyncio.sleep(LOOK_EVERY_S)
    finally:
        heard.set()
        reporter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reporter

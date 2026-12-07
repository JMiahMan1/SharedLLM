# services/telemetry/alpaca.py
"""Alpaca admission control.

Report runs must not disturb whatever Alpaca is already doing (voice, chat,
Raven). Two layers:

1. Pre-check ``/admin/slots`` before starting a run. If every slot is busy the
   run is deferred without consuming an attempt.
2. When the run does start, pass ``queue_timeout`` so Alpaca's own shared slot
   queue holds the request instead of rejecting it; that covers the race where
   a slot frees up right after the pre-check.
"""
from __future__ import annotations

import logging
import os
import time

import aiohttp

from services.telemetry.config import INTERNAL_SECRET

log = logging.getLogger("telemetry.alpaca")

_client: aiohttp.ClientSession | None = None
_url_cache: tuple[float, str] | None = None
_URL_CACHE_SECONDS = 60.0


def _get_client() -> aiohttp.ClientSession:
    global _client
    if _client is None or _client.closed:
        _client = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10.0))
    return _client


def base_url() -> str:
    url = (
        os.getenv("LLM_URL")
        or os.getenv("LLM_LOCAL_URL")
        or "http://localhost:11434"
    ).rstrip("/")
    return url


async def _resolve_base_url(client: aiohttp.ClientSession) -> str:
    """Resolve llm_local_url from Identity settings (cached 60s), falling back to env."""
    global _url_cache
    if _url_cache and _url_cache[0] > time.monotonic():
        return _url_cache[1]
    resolved = ""
    try:
        from services.telemetry import notices

        found = await notices.identity_settings(client, ("llm_local_url",))
        resolved = str((found or {}).get("llm_local_url") or "").strip().rstrip("/")
    except Exception:
        resolved = ""
    if not resolved:
        resolved = base_url()
    _url_cache = (time.monotonic() + _URL_CACHE_SECONDS, resolved)
    return resolved


def _slots_from_payload(payload) -> list[dict]:
    if isinstance(payload, dict):
        for key in ("slots", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [s for s in value if isinstance(s, dict)]
            if isinstance(value, dict):
                return [s for s in value.values() if isinstance(s, dict)]
        if "available" in payload or "total" in payload:
            return [payload]
    if isinstance(payload, list):
        return [s for s in payload if isinstance(s, dict)]
    return []


def _slot_is_busy(slot: dict) -> bool:
    if isinstance(slot.get("is_processing"), bool):
        return slot["is_processing"]
    state = slot.get("state")
    if isinstance(state, bool):
        return state
    if isinstance(state, int):
        return state != 0
    if isinstance(state, str):
        return state.lower() not in ("idle", "available", "ready")
    return False


def evaluate_slots(payload) -> tuple[bool, str]:
    """Return (busy, reason) for an /admin/slots or /slots payload."""
    if isinstance(payload, dict):
        slots_obj = payload.get("slots")
        if isinstance(slots_obj, dict) and "available" in slots_obj:
            try:
                avail = int(slots_obj["available"])
                total = int(slots_obj.get("total") or 0)
                if avail > 0:
                    return False, f"{avail}/{total} slots free" if total else "slots idle"
                return True, f"0/{total} slots free" if total else "no slots available"
            except (TypeError, ValueError):
                pass
    slots = _slots_from_payload(payload)
    if not slots:
        # Unknown/absent slot info: treat as busy so we defer rather than
        # risk contending with a live task.
        return True, "no slot information available"
    if any(_slot_is_busy(s) for s in slots):
        return True, f"{sum(1 for s in slots if _slot_is_busy(s))}/{len(slots)} slots busy"
    return False, "slots idle"


async def is_busy(model: str | None = None) -> tuple[bool, str]:
    """Ask Alpaca whether it can accept work right now."""
    client = _get_client()
    base = await _resolve_base_url(client)
    from services import config as cfg

    headers: dict[str, str] = {"X-Internal-Secret": INTERNAL_SECRET}
    api_key = cfg.runtime_value("ALPACA_API_KEY", "ALPACA_API_KEY", "")
    if api_key:
        headers["X-API-Key"] = api_key
    try:
        try:
            async with client.get(
                f"{base}/admin/benchmark/active",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=3.0),
            ) as bench_resp:
                if bench_resp.status == 200:
                    bench = await bench_resp.json(content_type=None)
                    state = bench.get("benchmark") if isinstance(bench, dict) else None
                    if isinstance(state, dict) and state.get("active"):
                        return True, "benchmark active"
        except Exception:
            pass

        url = f"{base}/admin/slots"
        if model:
            url = f"{url}?model={model}"
        async with client.get(
            url,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as resp:
            if resp.status == 200:
                return evaluate_slots(await resp.json(content_type=None))
            if resp.status not in (401, 403, 404):
                return True, f"slots endpoint returned {resp.status}"

        # Fallback to /api/ps when /admin/slots is unavailable or protected.
        async with client.get(
            f"{base}/api/ps",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as ps_resp:
            if ps_resp.status != 200:
                return True, f"ps endpoint returned {ps_resp.status}"
            return evaluate_slots(await ps_resp.json(content_type=None))
    except Exception as e:
        return True, f"could not reach alpaca slots endpoint: {type(e).__name__}"

"""The ``/hub/devices/{id}/hassmic`` health and diagnostics admin API (``hassmic_health.py``).

| Route | What |
|---|---|
| ``GET /hub/devices/{id}/hassmic`` | One hassmic Echo's health snapshot: severity, reasons, reachability, firmware and OTA state, wake engine/models/sensitivity (with their reasons), arbitration and settings-API login, microphone, host, recent restarts and a bounded error list. ``supported: false`` when the device is not an Echo |
| ``GET /hub/hassmic/health`` | Every Echo's snapshot at once, for a page that lists them |
| ``POST /hub/devices/{id}/hassmic/refresh`` | Ask the Echo's manager to reconcile now (the reconcile loop's own work, in the background) and answer with the snapshot taken before it. Read-only: it changes no setting |

Admins only, like the rest of ``/hub/*``. Nothing here opens a connection per call: a snapshot is built from
state the hub already holds, so the page may poll it and ``refresh`` is the explicit opt-in for asking the
Echo again.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from services.homehub import hassmic_health
from services.homehub.auth import Auth, bearer

log = logging.getLogger("homehub.hassmic.health")


def build_router(runtime: Any, auth: Auth) -> APIRouter:
    router = APIRouter()
    hub = runtime.hub

    def admin(request: Request) -> None:
        tok = bearer(request.headers.get("authorization")) or request.headers.get("x-internal-secret")
        p = auth.authenticate(tok)
        if p is None or not p.is_admin:
            raise HTTPException(401, detail="Unauthorized")

    def device_or_404(device_id: str) -> Any:
        device = hub.devices.get(device_id)
        if device is None:
            raise HTTPException(404, detail="Device not found")
        return device

    @router.get("/hub/hassmic/health")
    async def health_all(request: Request) -> dict[str, Any]:
        admin(request)
        return hassmic_health.list_snapshots(hub)

    @router.get("/hub/devices/{device_id}/hassmic")
    async def health(device_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        device = device_or_404(device_id)
        snap = hassmic_health.snapshot(hub, device)
        if snap is None:
            return {"supported": False, "device_id": device_id}
        await hassmic_health.maybe_notify(hub, snap)
        return snap

    @router.post("/hub/devices/{device_id}/hassmic/refresh")
    async def refresh(device_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        device = device_or_404(device_id)
        found = hassmic_health._manager_for(hub, device)
        if found is None:
            return {"supported": False, "device_id": device_id}
        driver, manager = found
        snap = hassmic_health.build(hub, device, driver, manager)
        # The Echo is asked again by the manager's own loop, never here: a poll must not cost it a round trip.
        if getattr(driver, "connected", False) and getattr(manager, "logged_in", False):
            loop = asyncio.get_running_loop()
            task = loop.create_task(_bring_up(manager), name=f"hassmic-health-refresh:{device_id}")
            task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
        return {**snap, "refreshing": bool(getattr(driver, "connected", False)
                                           and getattr(manager, "logged_in", False))}

    async def _bring_up(manager: Any) -> None:
        try:
            await manager.bring_up()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the reason lands on its management entity for the next snapshot
            log.warning("hassmic health: a refresh of %s failed: %s", getattr(manager, "name", "an Echo"), exc)

    return router

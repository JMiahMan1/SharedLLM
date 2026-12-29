"""The ``/hub/bluetooth`` admin API: scanners, devices heard, and the room map.

| Route | What |
|---|---|
| ``GET /hub/bluetooth`` | The host adapter (configured, resolved, scan mode and why, or why it is off), every scanner (area, ``ref_power``, ``rssi_offset``, online, advertisements and rate per minute, last seen, error), trackers, parser libraries |
| ``GET /hub/bluetooth/devices?seconds=300`` | Devices heard recently: address, name, RSSI per scanner, parser match, iBeacon id, entry |
| ``PATCH /hub/bluetooth/scanners/{id}`` | ``{"area_id"?, "ref_power"?, "rssi_offset"?}``; ``null`` clears one |
| ``POST /hub/bluetooth/map/sessions`` | ``{"area_id", "tracker", "duration_s"? (30-300, default 60)}`` -> ``{session_id, area_id, tracker, ends_at}``; waits up to 20 s for a tracker heard before but quiet now, then 409 if it is still not heard; 404 for an unknown area or tracker |
| ``GET /hub/bluetooth/map/sessions/{id}`` | ``{status: recording|done|failed, samples, scanners_heard, seconds_left, error?}`` |
| ``DELETE /hub/bluetooth/map/sessions/{id}`` | Cancel; nothing of it is kept |
| ``GET /hub/bluetooth/map`` | ``{method, areas: [{area_id, name, samples, sessions, last_recorded, accuracy}], scanners, confusion, overall_accuracy, stale_reason}`` |
| ``DELETE /hub/bluetooth/map/{area_id}`` | Clear one room's fingerprints |
| ``DELETE /hub/bluetooth/map?confirm=1`` | Clear every room's fingerprints |
| ``POST /hub/bluetooth/family-relay/push`` | ``{"items": [sealed MeshRules items], "key"?}``; keep each unexpired sealed item once (by id) for blind store-and-forward. The optional ``key`` is the household chat key: it only opens ``cache``/``rq``/``rs`` Jarvis data (a sensor snapshot, an offline request), never ``chat``/``own`` |
| ``GET /hub/bluetooth/family-relay/pending`` | ``{items, count, snapshot?}``: the unexpired sealed items (ciphertext and blind headers only, never plaintext) the house's BLE relays broadcast to nearby family devices; ``?key=`` adds a freshly sealed ``T_CACHE`` Jarvis sensor snapshot when one is known |

Admins only (the internal secret or an HA admin token), as the rest of ``/hub/*``.
The manager is ``hub.bluetooth`` (set by main.py).
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from services.homehub import ble_family_relay
from services.homehub.auth import Auth, bearer
from services.homehub.bluetooth import HEARD_WAIT_S, BluetoothError


def build_router(runtime: Any, auth: Auth) -> APIRouter:
    router = APIRouter()

    def admin(request: Request) -> None:
        token = bearer(request.headers.get("authorization")) or request.headers.get("x-internal-secret")
        p = auth.authenticate(token)
        if p is None or not p.is_admin:
            raise HTTPException(401, detail="Unauthorized")

    def manager() -> Any:
        mgr = getattr(runtime.hub, "bluetooth", None)
        if mgr is None:
            raise HTTPException(503, detail="The hub's Bluetooth platform is not running")
        return mgr

    async def body_of(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, detail="The body must be a JSON object")
        return body

    def failed(exc: BluetoothError) -> JSONResponse:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=exc.status)

    @router.get("/hub/bluetooth")
    async def status(request: Request) -> dict[str, Any]:
        admin(request)
        return manager().status()

    @router.get("/hub/bluetooth/devices")
    async def devices(request: Request, seconds: float = 300.0) -> dict[str, Any]:
        admin(request)
        if not 1 <= seconds <= 3600:
            raise HTTPException(400, detail="seconds must be 1 to 3600")
        return {"devices": manager().devices_view(seconds)}

    @router.patch("/hub/bluetooth/scanners/{scanner_id}")
    async def patch_scanner(scanner_id: str, request: Request) -> Any:
        admin(request)
        body = await body_of(request)
        try:
            return manager().set_scanner(scanner_id, body)
        except BluetoothError as exc:
            return failed(exc)

    @router.post("/hub/bluetooth/map/sessions")
    async def start_session(request: Request) -> Any:
        admin(request)
        body = await body_of(request)
        tracker = body.get("tracker")
        try:
            mgr = manager()
            # A phone's beacon goes quiet when Android pauses the radio, and a tap made in that
            # gap used to be refused outright. A tracker the hub has heard before is waited for
            # instead of making the person tap again; one it has never heard is still refused at
            # once, because there is nothing to wait for.
            if mgr.has_ever_been_heard(tracker):
                deadline = time.monotonic() + HEARD_WAIT_S
                while not mgr.heard_recently(tracker) and time.monotonic() < deadline:
                    await asyncio.sleep(0.5)
            return mgr.start_session(body.get("area_id"), tracker, body.get("duration_s"))
        except BluetoothError as exc:
            return failed(exc)

    @router.get("/hub/bluetooth/map/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> Any:
        admin(request)
        try:
            return manager().session(session_id)
        except BluetoothError as exc:
            return failed(exc)

    @router.delete("/hub/bluetooth/map/sessions/{session_id}")
    async def cancel_session(session_id: str, request: Request) -> Any:
        admin(request)
        try:
            manager().cancel_session(session_id)
        except BluetoothError as exc:
            return failed(exc)
        return {"status": "cancelled", "session_id": session_id}

    @router.get("/hub/bluetooth/map")
    async def get_map(request: Request) -> dict[str, Any]:
        admin(request)
        return manager().map_view()

    @router.delete("/hub/bluetooth/map/{area_id}")
    async def clear_area(area_id: str, request: Request) -> Any:
        admin(request)
        try:
            return {"status": "cleared", "area_id": area_id, "sessions": manager().clear_map(area_id)}
        except BluetoothError as exc:
            return failed(exc)

    @router.delete("/hub/bluetooth/map")
    async def clear_all(request: Request, confirm: str | None = None) -> Any:
        admin(request)
        if str(confirm or "").lower() not in ("1", "true", "yes"):
            return JSONResponse({"status": "error", "message": "Clearing every room's fingerprints needs ?confirm=1"},
                                status_code=400)
        return {"status": "cleared", "sessions": manager().clear_map()}

    # -- the family BLE relay bridge (MeshRules sealed items, services/homehub/ble_family_relay.py)

    @router.post("/hub/bluetooth/family-relay/push")
    async def family_relay_push(request: Request) -> dict[str, Any]:
        admin(request)
        body = await body_of(request)
        items = body.get("items")
        if not isinstance(items, list):
            raise HTTPException(422, detail="items must be a list")
        # The key (admin-supplied, household chat key) is used only to open the Jarvis-data
        # types for the live snapshot; it is never stored and never logged.
        results = ble_family_relay.get_relay_store().ingest(items, key_b64=body.get("key"))
        return {"results": results}

    @router.get("/hub/bluetooth/family-relay/pending")
    async def family_relay_pending(request: Request, limit: int = 200, include_snapshot: int = 0,
                                   key: str | None = None) -> dict[str, Any]:
        admin(request)
        return ble_family_relay.get_relay_store().pending(
            limit=limit, key_b64=key if include_snapshot else None)

    return router

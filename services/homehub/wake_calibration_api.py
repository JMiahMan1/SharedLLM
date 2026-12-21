"""The ``/hub/echoes`` admin API: wake word calibration for hassmic Echos (``wake_calibration.py``).

| Route | What |
|---|---|
| ``GET /hub/echoes/{entry_id}/wake_calibration`` | ``calibration``: the Echo's name/title/engine, its sensitivity (``level``, ``label``, ``managed``, ``options``), one row per wanted or installed model (``current`` pair, ``published`` pair, per-level ``previews``, ``installed``/``wanted``), ``missing``, the recent ``detections`` (newest first, with probability), a passive ``recommendation`` and the running or last ``test`` |
| ``POST /hub/echoes/{entry_id}/wake_calibration/test`` | ``{"seconds"?: number}``: start a bounded calibration test (5-120 s, 30 by default); ``session``: its public view. 409 when one is already running, 503 when the Echo is not reachable |
| ``GET /hub/echoes/{entry_id}/wake_calibration/test`` | ``session``: the running or last test's public view (status, remaining seconds, what it heard, recommendation once done), or null |
| ``POST /hub/echoes/{entry_id}/wake_calibration/test/stop`` | End a running test at once (idempotent); ``session`` |
| ``POST /hub/echoes/{entry_id}/wake_calibration/apply`` | ``{"sensitivity"?: "Standard"\\|"More sensitive"\\|"Most sensitive", "models"?: [id, ...]}``: apply through the device page's own paths and answer ``applied`` plus a fresh ``readback``. 400 on a bad choice, 503 when the Echo refuses |

Admins only, like the rest of ``/hub/*``. Nothing here writes to an Echo without going through the paths the
device page uses, and no route polls or subscribes: a test is a bounded session the caller asks about.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from services.homehub import hassmic, wake_calibration
from services.homehub.auth import Auth, bearer
from services.homehub.core import HubError


def build_router(runtime: Any, auth: Auth) -> APIRouter:
    router = APIRouter()
    hub = runtime.hub

    def admin(request: Request) -> None:
        tok = bearer(request.headers.get("authorization")) or request.headers.get("x-internal-secret")
        p = auth.authenticate(tok)
        if p is None or not p.is_admin:
            raise HTTPException(401, detail="Unauthorized")

    def mgr(entry_id: str) -> Any:
        """The Hassmic manager for one entry, or a clear 404 when there is none."""
        if hub.config_entries.get(entry_id) is None:
            raise HTTPException(404, detail=f"No config entry {entry_id}")
        driver = hub.drivers.get(entry_id)
        manager = getattr(driver, "hassmic", None) if driver is not None else None
        if manager is None:
            raise HTTPException(404, detail=f"Entry {entry_id} is not a Hassmic Echo")
        return manager

    async def body_of(request: Request) -> dict[str, Any]:
        try:
            doc = await request.json()
        except Exception:
            doc = {}
        if not isinstance(doc, dict):
            raise HTTPException(400, detail="the body must be a JSON object")
        return doc

    @router.get("/hub/echoes/{entry_id}/wake_calibration")
    async def get_calibration(entry_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        manager = mgr(entry_id)
        try:
            return {"calibration": await wake_calibration.snapshot(manager)}
        except hassmic.HassmicError as exc:
            raise HTTPException(503, detail=str(exc)) from exc

    @router.post("/hub/echoes/{entry_id}/wake_calibration/test")
    async def start_test(entry_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        manager = mgr(entry_id)
        body = await body_of(request)
        try:
            session = await wake_calibration.start(manager, body.get("seconds"))
        except wake_calibration.CalibrationBusy as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except hassmic.HassmicError as exc:
            raise HTTPException(503, detail=str(exc)) from exc
        except HubError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        return {"session": session.public()}

    @router.get("/hub/echoes/{entry_id}/wake_calibration/test")
    async def get_test(entry_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        manager = mgr(entry_id)
        return {"session": wake_calibration.status(manager)}

    @router.post("/hub/echoes/{entry_id}/wake_calibration/test/stop")
    async def stop_test(entry_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        manager = mgr(entry_id)
        session = wake_calibration.stop(manager)
        return {"session": session.public() if session is not None else None}

    @router.post("/hub/echoes/{entry_id}/wake_calibration/apply")
    async def apply_calibration(entry_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        manager = mgr(entry_id)
        body = await body_of(request)
        try:
            return await wake_calibration.apply(manager, sensitivity=body.get("sensitivity"),
                                                models=body.get("models"))
        except wake_calibration.CalibrationBusy as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except hassmic.HassmicError as exc:
            raise HTTPException(503, detail=str(exc)) from exc
        except HubError as exc:
            raise HTTPException(400, detail=str(exc)) from exc

    return router

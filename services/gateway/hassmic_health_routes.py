"""Gateway routes for an Echo's health: the HomeHub snapshot, proxied unchanged (admins only).

The hub owns the snapshot (``services/homehub/hassmic_health.py``); this proxies it at the same shape the
Devices page already calls under ``/api/homehub/``. Reads go to ``HOMEHUB_URL`` with the stack's internal
secret as every other admin read does; the gateway's own admin check is what decides who may see a device's
health.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request

from services.gateway import automation_routes

log = logging.getLogger("gateway.hassmic_health")

router = APIRouter(prefix="/api/homehub")


@router.get("/hassmic/health")
async def hassmic_health_all(request: Request) -> Any:
    await automation_routes._admin(request)
    status, body = await automation_routes._hub("GET", "/hub/hassmic/health")
    return automation_routes._answer(status, body)


@router.get("/devices/{device_id}/hassmic")
async def hassmic_device_health(device_id: str, request: Request) -> Any:
    await automation_routes._admin(request)
    status, body = await automation_routes._hub("GET", f"/hub/devices/{device_id}/hassmic")
    return automation_routes._answer(status, body)


@router.post("/devices/{device_id}/hassmic/refresh")
async def hassmic_device_health_refresh(device_id: str, request: Request) -> Any:
    await automation_routes._admin(request)
    status, body = await automation_routes._hub("POST", f"/hub/devices/{device_id}/hassmic/refresh")
    return automation_routes._answer(status, body)

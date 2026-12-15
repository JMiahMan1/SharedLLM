"""Gateway proxy for HomeHub's vacuum room mapping (``/hub/vacuum/rooms``).

| Route | What |
|---|---|
| ``GET /api/homehub/vacuum`` | All vacuum room maps and the areas (`_require_authenticated`) |
| ``GET /api/homehub/vacuum/{entity_id}`` | One vacuum's room map (`_require_authenticated`) |
| ``PUT /api/homehub/vacuum/{entity_id}`` | Update a vacuum's room map (`automation_routes._admin`) |
| ``POST /api/homehub/vacuum/{entity_id}/test_segment`` | Clean one segment (`automation_routes._admin`) |

The hub is the source of truth; this router only forwards and shapes the call.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from services.gateway import automation_routes

router = APIRouter(prefix="/api/homehub/vacuum")


async def _authenticated(request: Request) -> str:
    from services.gateway import main as gateway

    return await gateway._require_authenticated(request)


@router.get("")
async def list_vacuum_rooms(request: Request) -> Any:
    await _authenticated(request)
    return automation_routes._answer(
        *await automation_routes._hub("GET", "/hub/vacuum/rooms", request=request)
    )


@router.get("/{entity_id}")
async def get_vacuum_room(entity_id: str, request: Request) -> Any:
    await _authenticated(request)
    return automation_routes._answer(
        *await automation_routes._hub(
            "GET", f"/hub/vacuum/rooms/{entity_id}", request=request
        )
    )


@router.put("/{entity_id}")
async def update_vacuum_room(entity_id: str, request: Request) -> Any:
    await automation_routes._admin(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="The body must be a JSON object")
    return automation_routes._answer(
        *await automation_routes._hub(
            "PUT", f"/hub/vacuum/rooms/{entity_id}", json=body, request=request
        )
    )


@router.post("/{entity_id}/test_segment")
async def test_vacuum_segment(entity_id: str, request: Request) -> Any:
    await automation_routes._admin(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="The body must be a JSON object")
    return automation_routes._answer(
        *await automation_routes._hub(
            "POST", f"/hub/vacuum/rooms/{entity_id}/test_segment",
            json=body, request=request,
        )
    )

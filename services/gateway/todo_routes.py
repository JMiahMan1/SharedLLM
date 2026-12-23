"""The Lists page: homehub's to-do lists (HA's ``todo`` services) for every household member.

Reads and writes go to the hub at the caller's own Home Assistant URL with
their own token, as the Rooms and History pages do (dashboard_routes.py); the
token never reaches the browser. The calls are HA's own: ``todo.get_items``,
``add_item``, ``update_item``, ``remove_item``, ``remove_completed_items``,
and the hub's ``todo.move_item`` (HA's WebSocket ``todo/item/move``).

Who may use a list: a to-do list is household data, like the whole-house
energy totals, so every signed-in member reads and writes every list without a
device assignment. Protection wins, as everywhere: a list an admin has locked
is only for its permit list and answers 404 to anyone else, as if it did not
exist. The rule is ``list_visible`` in the assistant's own list tool
(services/execution/handlers/todo_list.py), so the page and Jarvis agree.

Beyond HA's own to-do (which is household-level with no owner), items carry an
optional per-person assignee. Assignments live in Redis (shared across gateway
instances, survives restarts) keyed per list, and ticking an assigned item off
pushes a completion notice to its assignee.
"""

from __future__ import annotations

import logging
import re
from typing import Any, cast

import aiohttp
from fastapi import APIRouter, HTTPException, Request

from services.common import notify
from services.execution.handlers.todo_list import COMPLETED, NEEDS_ACTION, list_visible, lists_from_states
from services.gateway import dashboard_routes as dash
from services.gateway.cache import get_redis

log = logging.getLogger("gateway.lists")

router = APIRouter(prefix="/api/lists")

_TODO_ID = re.compile(r"^todo\.[a-z0-9_]+$")
MAX_SUMMARY = 255
MAX_DESCRIPTION = 2000

#: Redis hash per list: item uid -> assignee username (a household member).
_ASSIGN_PREFIX = "lists:assignee:"


async def _hub_post(creds: dict[str, Any], path: str, body: dict[str, Any], *, response: bool = False, request: Request | None = None) -> Any:
    """A service call to the hub with the caller's own HA login, else the hub's; the hub's refusal passes through.

    Every route checks the list is one the caller may use (``_visible_lists``)
    before it calls this, so the hub's login widens nothing.
    """
    from services.gateway.client_origin import hub_origin_headers
    from services.gateway.main import shared_http_client

    base, token = dash._hub_login(creds, personal=False)
    headers = {"Authorization": f"Bearer {token}", **hub_origin_headers(request, creds)}
    try:
        async with (
            shared_http_client() as client,
            client.post(
                f"{base}{path}",
                params={"return_response": ""} if response else None,
                json=body,
                headers=headers,
                timeout=dash._TIMEOUT,
            ) as resp,
        ):
            status = resp.status
            try:
                payload = await resp.json(content_type=None)
            except Exception:
                payload = None
    except (TimeoutError, aiohttp.ClientError) as exc:
        log.warning("[lists] hub %s: %s", path, type(exc).__name__)
        raise HTTPException(status_code=502, detail="The home hub did not answer") from exc
    if status == 200:
        return payload
    if status in (400, 404):
        message = str(payload.get("message") or payload.get("detail") or "") if isinstance(payload, dict) else ""
        raise HTTPException(status_code=400, detail=message or "The home hub refused that")
    log.warning("[lists] hub %s answered HTTP %s", path, status)
    raise HTTPException(status_code=502, detail="The home hub did not answer")


async def _visible_lists(creds: dict[str, Any], *, request: Request | None = None) -> list[dict[str, Any]]:
    states = await dash._hub_get(creds, "/api/states", request=request)
    return lists_from_states(states, await dash._permissions(creds))


async def _items(creds: dict[str, Any], entity_ids: list[str], *, request: Request | None = None) -> dict[str, list[dict[str, Any]]]:
    if not entity_ids:
        return {}
    data = await _hub_post(creds, "/api/services/todo/get_items", {"entity_id": entity_ids}, response=True, request=request)
    body = data.get("service_response") if isinstance(data, dict) else None
    out = {}
    for eid in entity_ids:
        items = ((body or {}).get(eid) or {}).get("items")
        if not isinstance(items, list):
            raise HTTPException(status_code=502, detail="The home hub sent no items for a list")
        assignees = await _read_assignees(eid)
        out[eid] = [_item(i, assignees.get(str(i.get("uid") or ""))) for i in items if isinstance(i, dict)]
    return out


def _item(raw: dict[str, Any], assignee: str | None = None) -> dict[str, Any]:
    return {
        "uid": str(raw.get("uid") or ""),
        "summary": str(raw.get("summary") or ""),
        "status": COMPLETED if raw.get("status") == COMPLETED else NEEDS_ACTION,
        "due": raw.get("due"),
        "description": raw.get("description"),
        "assignee": assignee,
    }


def _assignment_key(entity_id: str) -> str:
    return f"{_ASSIGN_PREFIX}{entity_id}"


async def _read_assignees(entity_id: str) -> dict[str, str | None]:
    """Every item's assignee on one list, from Redis (uid -> username).

    Redis being down must never break the lists page: a failure is logged and
    treated as nobody assigned.
    """
    try:
        raw = cast("dict[str, str]", get_redis().hgetall(_assignment_key(entity_id)))
    except Exception as exc:  # pragma: no cover - Redis outage path
        log.warning("[lists] reading assignments for %s failed: %s", entity_id, type(exc).__name__)
        return {}
    return {uid: (name or None) for uid, name in raw.items()}


async def _store_assignee(entity_id: str, uid: str, assignee: str | None) -> None:
    """Remember (or drop) one item's assignee. Best-effort: Redis down is logged."""
    try:
        r = get_redis()
        key = _assignment_key(entity_id)
        if assignee:
            r.hset(key, uid, assignee)
        else:
            r.hdel(key, uid)
    except Exception as exc:  # pragma: no cover - Redis outage path
        log.warning("[lists] storing assignment for %s/%s failed: %s", entity_id, uid, type(exc).__name__)


async def _one(creds: dict[str, Any], entity_id: str, *, request: Request | None = None) -> dict[str, Any]:
    """The list, with its items, when the caller may use it; 404 otherwise."""
    if not _TODO_ID.match(entity_id or ""):
        raise HTTPException(status_code=404, detail="List not found")
    perms = await dash._permissions(creds)
    if not list_visible(perms, entity_id):
        raise HTTPException(status_code=404, detail="List not found")
    found = next((x for x in await _visible_lists(creds, request=request) if x["entity_id"] == entity_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail="List not found")
    items = (await _items(creds, [entity_id], request=request))[entity_id] if found["available"] else []
    return {**found, "items": items}


async def _run(creds: dict[str, Any], entity_id: str, service: str, data: dict[str, Any], *, request: Request | None = None) -> dict[str, Any]:
    """Run a todo service on a list the caller was already checked for, and answer with the list as it now is."""
    await _hub_post(creds, f"/api/services/todo/{service}", {"entity_id": entity_id, **data}, request=request)
    return await _one(creds, entity_id, request=request)


def _assignee_value(body: dict[str, Any]) -> str | None:
    """The assignee from a request body (only called when ``assignee`` is present):
    a username, or None to unassign."""
    value = body["assignee"]
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="assignee must be text")
    value = value.strip()
    return value or None


async def _valid_assignee(assignee: str | None) -> str | None:
    """An assignee must be a household member, when the roster can be read.

    Identity being down does not block the household's lists: an unreadable
    roster is accepted as-is (assignments are display metadata, not access
    control).
    """
    if not assignee:
        return None
    members = await notify.family_or_none()
    if members is not None and assignee not in members:
        raise HTTPException(status_code=400, detail="That person is not in the household")
    return assignee


async def _push_completion(entity_id: str, uid: str, summary: str, assignee: str, list_name: str) -> None:
    """Tell the assignee their item was ticked off (a completion push).

    Best-effort: a push failure never fails the list update itself.
    """
    try:
        payload = notify.notice(
            assignee,
            "lists",
            f"Done: {summary}",
            f"\u201c{summary}\u201d is marked done on {list_name}.",
            link=notify.link("lists", list=entity_id),
            kind="list_completed",
            data={"list": entity_id, "item": uid},
            sender="gateway.lists",
        )
    except Exception as exc:  # a bad link or a notice-build failure is a bug, not a reason to fail the update
        log.warning("[lists] building completion push for %s/%s failed: %s", entity_id, uid, type(exc).__name__)
        return
    await notify.send(payload)


def _text(body: dict[str, Any], key: str, limit: int, *, required: bool = False) -> str | None:
    if key not in body or body[key] is None:
        if required:
            raise HTTPException(status_code=400, detail=f"{key} is required")
        return None
    value = body[key]
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"{key} must be text")
    value = value.strip()
    if required and not value:
        raise HTTPException(status_code=400, detail=f"{key} cannot be empty")
    if len(value) > limit:
        raise HTTPException(status_code=400, detail=f"{key} is longer than {limit} characters")
    return value


def _due_fields(body: dict[str, Any], features: dict[str, bool]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, feature in (("due_date", "due_date"), ("due_datetime", "due_datetime")):
        if key in body:
            if not features.get(feature):
                raise HTTPException(status_code=400, detail="This list has no due dates")
            value = body[key]
            if value is not None and not isinstance(value, str):
                raise HTTPException(status_code=400, detail=f"{key} must be an ISO date")
            out[key] = value or None
    if "description" in body:
        if not features.get("description"):
            raise HTTPException(status_code=400, detail="This list has no descriptions")
        out["description"] = _text(body, "description", MAX_DESCRIPTION) or None
    return out


@router.get("")
async def all_lists(request: Request):
    """Every list the caller may use, with its items: ``{lists: [{entity_id, name, open, features, items}]}``."""
    creds = await dash._caller(request)
    lists = await _visible_lists(creds, request=request)
    items = await _items(creds, [x["entity_id"] for x in lists if x["available"]])
    return {"lists": [{**x, "items": items.get(x["entity_id"], [])} for x in lists]}


@router.get("/{entity_id}")
async def one_list(entity_id: str, request: Request):
    return await _one(await dash._caller(request), entity_id)


@router.post("/{entity_id}/items")
async def add_item(entity_id: str, request: Request):
    creds = await dash._caller(request)
    body = await dash._json(request)
    summary = _text(body, "summary", MAX_SUMMARY, required=True)
    current = await _one(creds, entity_id)
    return await _run(creds, entity_id, "add_item", {"item": summary, **_due_fields(body, current["features"])})


@router.patch("/{entity_id}/items/{uid}")
async def update_item(entity_id: str, uid: str, request: Request):
    """Rename, tick off or back on, or change the due date or notes of one item.

    Also assigns (or unassigns) the item to a household member. Ticking an
    assigned item off pushes a completion notice to its assignee.
    """
    creds = await dash._caller(request)
    body = await dash._json(request)
    current = await _one(creds, entity_id)
    data: dict[str, Any] = {}
    if "summary" in body:
        data["rename"] = _text(body, "summary", MAX_SUMMARY, required=True)
    if "status" in body:
        if body["status"] not in (NEEDS_ACTION, COMPLETED):
            raise HTTPException(status_code=400, detail="status is needs_action or completed")
        data["status"] = body["status"]
    data.update(_due_fields(body, current["features"]))
    assignee_changed = "assignee" in body
    if assignee_changed:
        new_assignee = await _valid_assignee(_assignee_value(body))
    else:
        new_assignee = None  # only meaningful when assignee_changed
    if not data and not assignee_changed:
        raise HTTPException(status_code=400, detail="Nothing to change")
    _known(current, uid)
    previous = next((i for i in current["items"] if i["uid"] == uid), None)
    if assignee_changed:
        await _store_assignee(entity_id, uid, new_assignee)
    if data:
        result = await _run(creds, entity_id, "update_item", {"item": uid, **data})
    else:
        # Only the assignment changed: reflect it without another hub round-trip.
        result = {**current, "items": [{**i, "assignee": new_assignee if i["uid"] == uid else i.get("assignee")} for i in current["items"]]}
    effective_assignee = new_assignee if assignee_changed else (previous.get("assignee") if previous else None)
    if data.get("status") == COMPLETED and previous and previous.get("status") != COMPLETED and effective_assignee:
        caller = str(creds.get("user") or "")
        if effective_assignee != caller:
            await _push_completion(entity_id, uid, previous.get("summary") or "", effective_assignee, current.get("name") or entity_id)
    return result


@router.delete("/{entity_id}/items/{uid}")
async def remove_item(entity_id: str, uid: str, request: Request):
    creds = await dash._caller(request)
    _known(await _one(creds, entity_id), uid)
    return await _run(creds, entity_id, "remove_item", {"item": uid})


@router.post("/{entity_id}/items/{uid}/move")
async def move_item(entity_id: str, uid: str, request: Request):
    """Put an item right after ``previous_uid``, or at the top when it is null (HA's ``todo/item/move``)."""
    creds = await dash._caller(request)
    body = await dash._json(request)
    current = await _one(creds, entity_id)
    if not current["features"].get("move"):
        raise HTTPException(status_code=400, detail="This list cannot be reordered")
    previous = body.get("previous_uid")
    if previous is not None and not isinstance(previous, str):
        raise HTTPException(status_code=400, detail="previous_uid must be an item id or null")
    _known(current, uid)
    if previous:
        _known(current, previous)
    return await _run(creds, entity_id, "move_item", {"item": uid, "previous_uid": previous or None})


@router.post("/{entity_id}/clear_completed")
async def clear_completed(entity_id: str, request: Request):
    creds = await dash._caller(request)
    await _one(creds, entity_id)
    return await _run(creds, entity_id, "remove_completed_items", {})


def _known(current: dict[str, Any], uid: str) -> None:
    """The hub also finds items by their words; the page only ever names one by its id."""
    if not any(i["uid"] == uid for i in current["items"]):
        raise HTTPException(status_code=404, detail="That item is no longer on the list")

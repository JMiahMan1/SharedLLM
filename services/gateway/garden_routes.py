"""Garden proxy for the Gateway.

Mirrors ``services/gateway/weather_routes.py``: every call carries
``X-Internal-Secret`` and is forwarded to the Garden service
(``services/garden``, port 8012, container `sharedllm_garden`).  The Gateway
resolves the authenticated user/role exclusively from ``gateway._acting_identity``
(Bearer token), never from client-supplied headers, so clients cannot spoof
admin or role claims.  User/role/permission headers are forwarded so the Garden
service can enforce Phase 1 permissions ("open care, guarded structure").
"""
from __future__ import annotations

import json as _json
import logging
from contextlib import suppress
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request, Response

from services.gateway import garden_assist
from services.gateway.config import EXECUTION_SVC, GARDEN_SVC, IDENTITY_SVC, INTERNAL_SECRET

log = logging.getLogger("gateway.garden_routes")

router = APIRouter(prefix="/api/garden")

_HEADERS = {"X-Internal-Secret": INTERNAL_SECRET}
_TIMEOUT = aiohttp.ClientTimeout(total=25)


def seg(value: Any) -> str:
    """A client-supplied id as one encoded path segment (400 when it is unusable)."""
    try:
        return garden_assist.seg(value)
    except ValueError:
        raise HTTPException(status_code=400, detail="That id is not valid.") from None


def checked_path(path: str) -> str:
    """A Garden path that cannot leave its route (400 otherwise)."""
    try:
        return garden_assist.checked_path(path)
    except ValueError:
        log.warning("[Garden] refused a path built from client input: %r", path)
        raise HTTPException(status_code=400, detail="That id is not valid.") from None


async def _call(
    method: str,
    path: str,
    *,
    params: dict | None = None,
    json: Any = None,
    headers: dict | None = None,
) -> Any:
    from services.gateway.main import shared_http_client

    path = checked_path(path)
    merged = dict(_HEADERS)
    if headers:
        merged.update(headers)
    async with shared_http_client() as client, client.request(
        method,
        f"{GARDEN_SVC.rstrip('/')}{path}",
        params=params,
        json=json,
        headers=merged,
        timeout=_TIMEOUT,
    ) as resp:
        # Any 2xx is a success: return a Response with the original status
        # code so 201/204/etc. pass through instead of being collapsed to 200.
        if 200 <= resp.status < 300:
            if resp.status == 204:
                return Response(status_code=204)
            body = await resp.json(content_type=None)
            return Response(
                content=_json.dumps(body),
                status_code=resp.status,
                media_type="application/json",
            )
        # Pass through client-error and server-error status codes instead of
        # collapsing everything to 502.
        detail = "The garden service did not answer"
        with suppress(Exception):
            detail = (await resp.json(content_type=None)).get("detail") or detail
        return Response(
            content=_json.dumps({"detail": detail}),
            status_code=resp.status,
            media_type="application/json",
        )



async def _verified_headers(request: Request) -> dict:
    """Resolve identity asynchronously and return forwardable headers.
    Raises 401 if the caller is not authenticated."""
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    out: dict[str, str] = {}
    out["X-User-Id"] = ident["user"]
    if ident.get("is_admin"):
        out["X-Is-Admin"] = "true"
    family_role = ident.get("family_role")
    if family_role:
        out["X-User-Role"] = family_role
        if family_role in ("mother", "father"):
            out["X-Family-Manage"] = "true"
    return out


@router.get("/health")
async def garden_health():
    return await _call("GET", "/health")


@router.get("/species/search")
async def garden_species_search(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/species/search",
        params={
            k: v
            for k, v in request.query_params.items()
            if k in ("q", "category", "usda_zone", "limit")
        },
        headers=headers,
    )


@router.get("/species/{key}")
async def garden_species_get(key: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET", f"/species/{seg(key)}", headers=headers
    )


@router.get("/species")
async def garden_species_list(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/species",
        params={
            k: v
            for k, v in request.query_params.items()
            if k in ("category", "usda_zone", "limit")
        },
        headers=headers,
    )


@router.post("/species/lookup")
async def garden_species_lookup(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/species/lookup", json=body, headers=headers)


@router.post("/species/custom")
async def garden_species_custom(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/species/custom", json=body, headers=headers)


@router.delete("/species/custom/{key}")
async def garden_species_custom_delete(key: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "DELETE", f"/species/custom/{seg(key)}", headers=headers
    )


@router.post("/hooks/weather")
async def garden_hooks_weather(request: Request):
    """A weather event re-evaluates care: for a trusted service or a parent.

    Anyone could POST this and make the garden re-run its frost/rain pass, so it
    takes the internal secret (weather service, other containers) or an
    authenticated parent/admin -- never an anonymous caller.
    """
    from services.common.secrets import secret_matches

    if secret_matches(request.headers.get("X-Internal-Secret"), INTERNAL_SECRET):
        headers = dict(_HEADERS)
        return await _call("POST", "/hooks/weather", headers=headers)

    ident = await _verified_headers(request)  # 401 for anyone not signed in
    role = str(ident.get("X-User-Role") or "").lower()
    if role not in ("mother", "father", "admin") and ident.get("X-Is-Admin") != "true":
        raise HTTPException(
            status_code=403, detail="Only parents and admins may re-run the garden weather check"
        )
    return await _call("POST", "/hooks/weather", headers={**ident, **dict(_HEADERS)})


@router.get("/profile")
async def garden_profile(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/profile", headers=headers)


@router.put("/profile")
async def garden_put_profile(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PUT", "/profile", json=body, headers=headers)


@router.get("/locations")
async def garden_list_locations(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/locations", headers=headers)


@router.post("/locations")
async def garden_create_location(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/locations", json=body, headers=headers)


@router.patch("/locations/{loc_id}")
async def garden_patch_location(loc_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "PATCH", f"/locations/{seg(loc_id)}", json=body, headers=headers
    )


@router.delete("/locations/{loc_id}")
async def garden_delete_location(loc_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "DELETE", f"/locations/{seg(loc_id)}", headers=headers
    )


@router.get("/plants")
async def garden_list_plants(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/plants", headers=headers)


@router.post("/plants")
async def garden_create_plant(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/plants", json=body, headers=headers)


@router.get("/plants/{plant_id}")
async def garden_get_plant(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plants/{seg(plant_id)}", headers=headers)


@router.patch("/plants/{plant_id}")
async def garden_patch_plant(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "PATCH", f"/plants/{seg(plant_id)}", json=body, headers=headers
    )


@router.delete("/plants/{plant_id}")
async def garden_delete_plant(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "DELETE", f"/plants/{seg(plant_id)}", headers=headers
    )


@router.get("/today")
async def garden_today(request: Request):
    headers = await _verified_headers(request)
    # ``mine``/``assigned_to`` are the caller's own filter; dropping them made
    # "Mine" fetch everything and filter in the browser.
    return await _call(
        "GET",
        "/today",
        params={k: v for k, v in request.query_params.items() if k in ("mine", "assigned_to")},
        headers=headers,
    )


@router.post("/plants/{plant_id}/care")
async def garden_log_care(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "POST", f"/plants/{seg(plant_id)}/care", json=body, headers=headers
    )


@router.post("/plants/{plant_id}/snooze")
async def garden_snooze(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call(
        "POST",
        f"/plants/{seg(plant_id)}/snooze",
        params={
            k: v
            for k, v in request.query_params.items()
            if k in ("still_damp", "postpone_days")
        },
        json=body,
        headers=headers,
    )


@router.post("/plants/{plant_id}/harvest")
async def garden_harvest(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "POST", f"/plants/{seg(plant_id)}/harvest", json=body, headers=headers
    )


@router.get("/harvests")
async def garden_harvests(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/harvests",
        params={
            k: v
            for k, v in request.query_params.items()
            if k in ("plant_id", "days", "disposition")
        },
        headers=headers,
    )


@router.delete("/harvests/{harvest_id}")
async def garden_delete_harvest(harvest_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "DELETE", f"/harvests/{seg(harvest_id)}", headers=headers
    )


@router.get("/harvest/ready")
async def garden_harvest_ready(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/harvest/ready", headers=headers)


@router.post("/locations/{loc_id}/water-all")
async def garden_water_all(
    loc_id: str,
    request: Request,
    due_only: bool | None = None,
    source: str | None = None,
):
    """Water a room, forwarding which plants to take and where it came from."""
    headers = await _verified_headers(request)
    params: dict[str, str] = {}
    if due_only is not None:
        params["due_only"] = "true" if due_only else "false"
    if source:
        params["source"] = source
    return await _call(
        "POST", f"/locations/{seg(loc_id)}/water-all", params=params or None, headers=headers
    )


@router.get("/plants/{plant_id}/logs")
async def garden_plant_logs(plant_id: str, request: Request, limit: int | None = None):
    """A plant's care history, newest first (``limit`` forwarded when asked)."""
    headers = await _verified_headers(request)
    return await _call(
        "GET", f"/plants/{seg(plant_id)}/logs", params={"limit": limit} if limit else None, headers=headers
    )


@router.get("/plants/{plant_id}/care-rules")
async def garden_list_care_rules(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET", f"/plants/{seg(plant_id)}/care-rules", headers=headers
    )


@router.post("/plants/{plant_id}/care-rules")
async def garden_create_care_rule(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "POST",
        f"/plants/{seg(plant_id)}/care-rules",
        json=body,
        headers=headers,
    )


@router.patch("/plants/{plant_id}/care-rules/{rule_id}")
async def garden_patch_care_rule(plant_id: str, rule_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "PATCH",
        f"/plants/{seg(plant_id)}/care-rules/{seg(rule_id)}",
        json=body,
        headers=headers,
    )


@router.patch("/locations/{loc_id}/assign")
async def garden_assign_location(loc_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "PATCH", f"/locations/{seg(loc_id)}/assign", json=body, headers=headers
    )


#: The plant fields only the Skylight chore routes below may set.
_SKYLIGHT_FIELDS = frozenset({"skylight_sync_enabled", "skylight_chore_id", "skylight_assignee"})
#: Tells Garden a chore link went through those routes' rules (services/garden).
_SKYLIGHT_LINK = {"X-Garden-Skylight-Link": "chore-link"}


@router.patch("/plants/{plant_id}/assign")
async def garden_assign_plant(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    if _SKYLIGHT_FIELDS & set(body):
        # Setting these directly skipped every rule of the chore chart (who a
        # chore may go to, that they are on it, that the chore exists).
        raise HTTPException(
            status_code=400,
            detail="Link or unlink a Skylight chore with /plants/{id}/skylight-chore, not here.",
        )
    return await _call(
        "PATCH", f"/plants/{seg(plant_id)}/assign", json=body, headers=headers
    )


@router.get("/streaks")
async def garden_streaks(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/streaks", headers=headers)


@router.post("/notices/test")
async def garden_notices_test(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("POST", "/notices/test", json=body, headers=headers)


@router.delete("/plants/{plant_id}/care-rules/{rule_id}")
async def garden_delete_care_rule(plant_id: str, rule_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "DELETE",
        f"/plants/{seg(plant_id)}/care-rules/{seg(rule_id)}",
        headers=headers,
    )


# --------------------------------------------------------------------------- recipes bridge (Phase 4)


@router.get("/recipes/matches")
async def garden_recipes_matches(request: Request):
    """Match harvest-ready garden produce against the family cookbook."""
    from services.gateway.garden_recipes import recipe_matches
    from services.gateway.main import _cookbook_caller, _cookbook_run

    caller = await _cookbook_caller(request)
    return await recipe_matches(_cookbook_run, caller)


@router.post("/recipes/draft")
async def garden_recipes_draft(request: Request):
    """Draft a new family-sized recipe from surplus garden produce."""
    from services.gateway.garden_recipes import recipe_draft
    from services.gateway.main import _cookbook_caller, _cookbook_run

    caller = await _cookbook_caller(request)
    body = await _json_body(request)
    return await recipe_draft(_cookbook_run, caller, body, request)


# --------------------------------------------------------------------------- garden planner proxy (Phase 5)


@router.post("/profile/detect-zone")
async def garden_detect_zone(request: Request):
    headers = await _verified_headers(request)
    return await _call("POST", "/profile/detect-zone", headers=headers)


@router.get("/pantry-goals")
async def garden_list_pantry_goals(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/pantry-goals",
        params={k: v for k, v in request.query_params.items() if k in ("season_year",)},
        headers=headers,
    )


@router.post("/pantry-goals")
async def garden_create_pantry_goal(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/pantry-goals", json=body, headers=headers)


@router.patch("/pantry-goals/{goal_id}")
async def garden_patch_pantry_goal(goal_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("PATCH", f"/pantry-goals/{seg(goal_id)}", json=body, headers=headers)


@router.delete("/pantry-goals/{goal_id}")
async def garden_delete_pantry_goal(goal_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/pantry-goals/{seg(goal_id)}", headers=headers)


@router.get("/pantry-goals/calculate")
async def garden_calculate_pantry_goal(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/pantry-goals/calculate",
        params={k: v for k, v in request.query_params.items() if k in ("item", "crop_refs", "target_qty", "unit", "method")},
        headers=headers,
    )


@router.get("/plans")
async def garden_list_plans(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/plans",
        params={k: v for k, v in request.query_params.items() if k in ("status", "season")},
        headers=headers,
    )


@router.post("/plans")
async def garden_create_plan(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/plans", json=body, headers=headers)


@router.get("/plans/{plan_id}")
async def garden_get_plan(plan_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plans/{seg(plan_id)}", headers=headers)


@router.patch("/plans/{plan_id}")
async def garden_patch_plan(plan_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("PATCH", f"/plans/{seg(plan_id)}", json=body, headers=headers)


@router.delete("/plans/{plan_id}")
async def garden_delete_plan(plan_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/plans/{seg(plan_id)}", headers=headers)


@router.get("/plans/{plan_id}/beds/{bed_id}/cells")
async def garden_list_plan_cells(plan_id: str, bed_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plans/{seg(plan_id)}/beds/{seg(bed_id)}/cells", headers=headers)


@router.put("/plans/{plan_id}/beds/{bed_id}/cells")
async def garden_upsert_plan_cells(plan_id: str, bed_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, any_json=True)  # a list of cells
    return await _call("PUT", f"/plans/{seg(plan_id)}/beds/{seg(bed_id)}/cells", json=body, headers=headers)


@router.post("/plans/{plan_id}/beds/{bed_id}/auto-arrange")
async def garden_auto_arrange(plan_id: str, bed_id: str, request: Request):
    headers = await _verified_headers(request)
    # The body carries the arrangement the person is looking at
    # ({species_refs, apply}); dropping it arranged only what was last saved.
    # No body at all arranges what was last saved.
    body = await _json_body(request, required=False)
    return await _call(
        "POST",
        f"/plans/{seg(plan_id)}/beds/{seg(bed_id)}/auto-arrange",
        json=body,
        headers=headers,
    )


@router.get("/plans/{plan_id}/checks")
async def garden_plan_checks(plan_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plans/{seg(plan_id)}/checks", headers=headers)


@router.get("/plans/{plan_id}/timeline")
async def garden_plan_timeline(plan_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plans/{seg(plan_id)}/timeline", headers=headers)


@router.get("/planner/sizing")
async def garden_planner_sizing(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/planner/sizing",
        params={k: v for k, v in request.query_params.items() if k in ("mode", "family_size", "species_refs")},
        headers=headers,
    )


# --------------------------------------------------------------------------- Skylight plant chores
#
# A plant's watering can live on the family's Skylight chore chart. The chore is
# created through Execution (which owns the Skylight session) and linked on the
# plant in Garden; ticking it off there logs the watering back in Garden (see
# ``services/garden/main.py`` POST /hooks/skylight-chore-completed).
#
# Who may do it: parents/admins, or an ``adult_child`` the plant is assigned to
# (they look after it). An adult child may only put the chore on themselves or a
# child/teen -- never on a parent or another adult, and never with admin reach.

_SKYLIGHT_EXCLUDED = frozenset({"default", "anonymous", "household"})
_PARENT_ROLES = frozenset({"mother", "father", "admin"})
_CHILD_ROLES = frozenset({"child", "teen"})
_SKYLIGHT_TIMEOUT = aiohttp.ClientTimeout(total=15)


async def _json_body(request: Request, *, required: bool = True, any_json: bool = False) -> Any:
    """The request's JSON body; 422 when it is malformed or the wrong shape.

    ``required=False`` lets an empty body stand for ``{}`` (routes whose body is
    optional). A body that is present but not JSON is always a 422: it used to
    reach ``request.json()`` and come back as a 500, or be read as ``{}`` and
    act as if the caller had sent nothing.
    """
    raw = await request.body()
    if not raw.strip():
        if required:
            raise HTTPException(status_code=422, detail="A JSON body is required.")
        return {}
    try:
        body = _json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="The request body is not valid JSON.") from None
    if not any_json and not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The request body must be a JSON object.")
    return body


def _decode(response) -> dict:
    """A proxied Garden answer as a dict (an empty one when there is no body)."""
    try:
        body = _json.loads(getattr(response, "body", b"{}") or b"{}")
    except Exception:
        return {}
    return body if isinstance(body, dict) else {"locations": body} if isinstance(body, list) else {}


async def _garden_json(
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    params: dict | None = None,
    json: Any = None,
) -> tuple[int, Any]:
    """Call Garden and return ``(status, parsed body)`` for logic that needs it.

    Through ``_call`` like every other Garden route, so the timeout, the merged
    headers and any patched client apply here too -- this used to open its own
    session, which meant a test (or a proxy tweak) covered every route but these.
    """
    response = await _call(method, path, params=params, json=json, headers=headers)
    return int(getattr(response, "status_code", 200) or 200), _decode(response)


async def _plant_or_404(plant_id: str, headers: dict) -> dict:
    status, plant = await _garden_json("GET", f"/plants/{seg(plant_id)}", headers=headers)
    if status == 404:
        raise HTTPException(status_code=404, detail="Plant not found")
    if status != 200 or not isinstance(plant, dict):
        raise HTTPException(status_code=502, detail="The garden service did not answer")
    return plant


def _same_person(a: str, b: str) -> bool:
    """The chore chart's matching rule: the same name, ignoring case and spacing.

    Never by containment: "Ann" is not "Anna", and a chore given to the wrong
    person is a chore the right one never sees.
    """
    x, y = " ".join(a.split()).lower(), " ".join(b.split()).lower()
    return bool(x) and x == y


def _may_link_skylight(ident: dict, plant: dict) -> bool:
    role = str(ident.get("family_role") or "").lower()
    if ident.get("is_admin") or role in _PARENT_ROLES:
        return True
    return role == "adult_child" and str(plant.get("assigned_to") or "").lower() == str(ident["user"]).lower()


def _assignees_for(ident: dict, members: list[dict]) -> list[dict]:
    """Who this caller may give the chore to, from the real household roster."""
    role = str(ident.get("family_role") or "").lower()
    parent = bool(ident.get("is_admin")) or role in _PARENT_ROLES
    people = [m for m in members if str(m.get("username") or "").lower() not in _SKYLIGHT_EXCLUDED]
    if parent:
        return people
    me = str(ident["user"]).lower()
    return [
        m
        for m in people
        if str(m.get("username") or "").lower() == me
        or str(m.get("family_role") or "").lower() in _CHILD_ROLES
    ]


def _skylight_member_name(member: dict, skylight_members: list[dict]) -> str | None:
    """The chore chart's label for a household member, if the chart has them."""
    names = [str(member.get("display_name") or ""), str(member.get("username") or "")]
    for candidate in names:
        if not candidate:
            continue
        for chart in skylight_members:
            if _same_person(candidate, str(chart.get("label") or "")):
                return str(chart.get("label"))
    return None



async def _household(request: Request) -> list[dict]:
    """The real household roster, from Identity (the caller's own credentials).

    Failure is loud: a chore assigned to a name we invented would be a chore
    nobody can tick off.
    """
    from services.gateway.main import shared_http_client

    auth = request.headers.get("Authorization")
    headers = {"Authorization": auth} if auth else {}
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC.rstrip('/')}/api/users/family-directory",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=8.0),
            )
            if resp.status != 200:
                raise ValueError(f"Identity answered {resp.status}")
            members = await resp.json(content_type=None)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Could not read the household from Identity ({exc}).",
        ) from exc
    if not isinstance(members, list):
        raise HTTPException(status_code=502, detail="Identity returned no household roster.")
    return [m for m in members if isinstance(m, dict) and m.get("username")]


async def _skylight_chart() -> list[dict] | None:
    """The Skylight chore chart's members, or ``None`` when Skylight is not set up."""
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{EXECUTION_SVC.rstrip('/')}/api/integrations/skylight/members",
                headers=_HEADERS,
                timeout=_SKYLIGHT_TIMEOUT,
            )
            data = await resp.json(content_type=None)
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("status") != "SUCCESS":
        return None
    members = data.get("members")
    return [m for m in members if isinstance(m, dict)] if isinstance(members, list) else None


async def _skylight_state(request: Request, plant_id: str) -> tuple[dict, dict, list[dict], list[dict] | None]:
    """Shared gate for the three routes: (ident, plant, household, chart)."""
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    plant = await _plant_or_404(plant_id, await _verified_headers(request))
    if not _may_link_skylight(ident, plant):
        raise HTTPException(
            status_code=403,
            detail="Only parents, admins, or the adult this plant is assigned to may link its Skylight chore.",
        )
    return ident, plant, await _household(request), await _skylight_chart()


@router.get("/plants/{plant_id}/skylight-options")
async def garden_skylight_options(plant_id: str, request: Request):
    """Who this plant's Skylight chore may be assigned to, and what is linked now."""
    ident, plant, household, chart = await _skylight_state(request, plant_id)
    chart = chart or []
    eligible = []
    for member in _assignees_for(ident, household):
        eligible.append({
            "username": str(member["username"]),
            "display_name": str(member.get("display_name") or member["username"]),
            "family_role": member.get("family_role") or None,
            "skylight_name": _skylight_member_name(member, chart),
            "is_self": str(member["username"]).lower() == str(ident["user"]).lower(),
        })
    return {
        "can_assign_skylight": True,
        "skylight_configured": bool(chart),
        "eligible_assignees": eligible,
        "current_chore_id": plant.get("skylight_chore_id"),
        "current_assignee": plant.get("skylight_assignee"),
        "skylight_sync_enabled": bool(plant.get("skylight_sync_enabled")),
    }



def _watering_repeat(plant: dict) -> str:
    """The chore's repeat, from the plant's watering cadence ("weekly" when 7 days)."""
    species = plant.get("species") or {}
    try:
        days = float(species.get("watering_interval_days") or 0)
    except (TypeError, ValueError):
        days = 0
    if days <= 0:
        return "weekly"
    rounded = max(1, round(days))
    return "weekly" if rounded == 7 else f"FREQ=DAILY;INTERVAL={rounded}"


def _chore_defaults(plant: dict, body: dict) -> dict:
    """The chore body: the person's choices, else the plant's own cadence/cue."""
    title = str(body.get("title") or "").strip()
    if not title:
        name = plant.get("nickname") or (plant.get("species") or {}).get("common_name") or "plant"
        title = f"Water {name}"
    species = plant.get("species") or {}
    out: dict[str, Any] = {
        "title": title[:120],
        "emoji": "🪴",
        "repeat": str(body.get("repeat") or "").strip() or _watering_repeat(plant),
        "note": str(body.get("note") or "").strip() or str(species.get("dryness_cue") or "").replace("_", " "),
    }
    if body.get("time"):
        out["time"] = str(body["time"])
    if body.get("stars") not in (None, ""):
        out["stars"] = str(body["stars"])
    return out


@router.post("/plants/{plant_id}/skylight-chore")
async def garden_create_skylight_chore(plant_id: str, request: Request):
    """Put this plant's watering on the Skylight chore chart, for one person.

    The same eligibility rules as the options route are enforced here (the
    browser is not the authority): an adult child looking after the plant may
    pick themselves or a child/teen, and nothing else.
    """
    from services.gateway.main import shared_http_client

    ident, plant, household, chart = await _skylight_state(request, plant_id)
    body = await _json_body(request)
    assignee = str(body.get("assignee_username") or "").strip().lower()
    if not assignee:
        raise HTTPException(status_code=422, detail="assignee_username is required")

    allowed = {str(m["username"]).lower(): m for m in _assignees_for(ident, household)}
    if assignee not in allowed:
        raise HTTPException(status_code=403, detail="That person cannot be given this chore.")
    if not chart:
        raise HTTPException(
            status_code=400,
            detail="Skylight is not connected, so no chore can be added. Connect it on Devices > Integrations first.",
        )
    member = allowed[assignee]
    skylight_name = _skylight_member_name(member, chart)
    if not skylight_name:
        raise HTTPException(
            status_code=400,
            detail=f"{member.get('display_name') or assignee} is not on the Skylight chore chart; add them there first.",
        )

    spec = {**_chore_defaults(plant, body), "assignees": [skylight_name]}
    try:
        async with shared_http_client() as client:
            resp = await client.post(
                f"{EXECUTION_SVC.rstrip('/')}/api/integrations/skylight/chores",
                json=spec,
                headers=_HEADERS,
                timeout=_SKYLIGHT_TIMEOUT,
            )
            created = await resp.json(content_type=None)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Skylight did not answer ({exc}).") from exc
    if not isinstance(created, dict) or created.get("status") != "SUCCESS":
        message = (created or {}).get("message") if isinstance(created, dict) else None
        raise HTTPException(status_code=400, detail=message or "Skylight did not accept the chore.")
    chore_ids = created.get("chore_ids") or []
    if not chore_ids:
        raise HTTPException(
            status_code=502,
            detail="Skylight added the chore but returned no id, so it cannot be linked to the plant.",
        )

    previous = str(plant.get("skylight_chore_id") or "") or None
    status, updated = await _garden_json(
        "PATCH",
        f"/plants/{seg(plant_id)}/assign",
        headers={**await _verified_headers(request), **_SKYLIGHT_LINK},
        json={
            "skylight_sync_enabled": True,
            "skylight_chore_id": str(chore_ids[0]),
            "skylight_assignee": assignee,
        },
    )
    if status != 200 or not isinstance(updated, dict):
        raise HTTPException(
            status_code=502,
            detail="The Skylight chore was added but could not be saved on the plant; remove it in Skylight if you try again.",
        )
    answer: dict[str, Any] = {
        "plant": updated,
        "chore": {
            "id": str(chore_ids[0]),
            "assignee": assignee,
            "skylight_name": skylight_name,
            "repeat": spec["repeat"],
            "title": spec["title"],
        },
    }
    if previous and previous != str(chore_ids[0]):
        # A relink replaces the chore: the old one must not stay on the chart,
        # where someone would keep ticking off a chore nothing listens to.
        removed, problem = await _remove_skylight_chore(previous)
        answer["replaced_chore_id"] = previous
        answer["replaced_chore_removed"] = removed
        if problem:
            answer["warning"] = f"The previous chore ({previous}) is still on the Skylight chart: {problem}"
    return answer


async def _remove_skylight_chore(chore_id: str) -> tuple[bool, str | None]:
    """Remove a whole chore series from Skylight. ``(removed, why not)``.

    Execution answers ``{"status": "SUCCESS"|"FAILURE", "message"}``; anything
    but SUCCESS is a failure and is reported, never treated as removed.
    """
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client:
            resp = await client.delete(
                f"{EXECUTION_SVC.rstrip('/')}/api/integrations/skylight/chores/{seg(chore_id)}",
                params={"apply_to": "all"},
                headers=_HEADERS,
                timeout=_SKYLIGHT_TIMEOUT,
            )
            status = resp.status
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as exc:
        log.warning("[Garden] removing Skylight chore %s failed: %s", chore_id, exc)
        return False, f"Skylight did not answer ({exc})."
    if status == 200 and isinstance(data, dict) and data.get("status") == "SUCCESS":
        return True, None
    message = (data or {}).get("message") if isinstance(data, dict) else None
    log.warning("[Garden] Skylight did not remove chore %s: HTTP %s %s", chore_id, status, message)
    return False, message or f"Skylight answered HTTP {status}."



@router.delete("/plants/{plant_id}/skylight-chore")
async def garden_delete_skylight_chore(plant_id: str, request: Request):
    """Unlink this plant's Skylight chore and remove it from the chart.

    The plant is unlinked even when Skylight cannot remove the chore (so the
    garden stops following a chore it cannot reach), but the answer says so:
    ``removed_chore_id`` is set only when Skylight confirmed the removal, and
    ``chore_left_on_chart`` + ``warning`` name a chore that is still there.
    """
    _, plant, _members, _chart = await _skylight_state(request, plant_id)
    chore_id = str(plant.get("skylight_chore_id") or "") or None
    removed, problem = (await _remove_skylight_chore(chore_id)) if chore_id else (False, None)
    status, updated = await _garden_json(
        "PATCH",
        f"/plants/{seg(plant_id)}/assign",
        headers={**await _verified_headers(request), **_SKYLIGHT_LINK},
        json={"skylight_sync_enabled": False, "skylight_chore_id": None, "skylight_assignee": None},
    )
    if status != 200 or not isinstance(updated, dict):
        raise HTTPException(status_code=502, detail="Could not unlink the Skylight chore from the plant.")
    answer: dict[str, Any] = {"plant": updated, "removed_chore_id": chore_id if removed else None}
    if chore_id and not removed:
        answer["chore_left_on_chart"] = chore_id
        answer["warning"] = f"The plant is unlinked, but the chore is still on the Skylight chart: {problem}"
    return answer



# --------------------------------------------------------------------------- Flavor & Health Integration proxy (Phase 9)


@router.get("/flavor/health-summary")
async def garden_flavor_health_summary(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/flavor/health-summary", headers=headers)


@router.get("/flavor/meal-plan-feedback")
async def garden_flavor_meal_plan_feedback(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/flavor/meal-plan-feedback", headers=headers)


@router.get("/flavor/nutrient-mapping")
async def garden_flavor_nutrient_mapping(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/flavor/nutrient-mapping", headers=headers)


# --------------------------------------------------------------------------- harvest, preservation & pantry proxy (Phase 6)


@router.get("/harvest/forecast")
async def garden_harvest_forecast(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/harvest/forecast",
        params={k: v for k, v in request.query_params.items() if k in ("days",)},
        headers=headers,
    )


@router.get("/preservation/advice")
async def garden_preservation_advice(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/preservation/advice",
        params={k: v for k, v in request.query_params.items() if k in ("days",)},
        headers=headers,
    )


# --------------------------------------------------------------------------- preservation tools proxy (Phase 9)


@router.post("/preservation/canning/altitude-adjusted")
async def garden_canning_altitude_adjusted(request: Request):
    """Calculate altitude-adjusted canning processing time."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/canning/altitude-adjusted", json=body, headers=headers)


@router.post("/preservation/canning/rule-of-thumb")
async def garden_canning_rule_of_thumb(request: Request):
    """Rule-of-thumb altitude adjustment for a high-acid-kind BW recipe NOT in the table."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/canning/rule-of-thumb", json=body, headers=headers)


@router.post("/preservation/canning/acidification")
async def garden_canning_acidification(request: Request):
    """Calculate batch acidification amounts."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/canning/acidification", json=body, headers=headers)


@router.post("/preservation/canning/checklist")
async def garden_canning_checklist(request: Request):
    """The canning steps for one food, jar and altitude."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/canning/checklist", json=body, headers=headers)


@router.post("/preservation/canning/checklist/start-timer")
async def garden_canning_start_timer(request: Request):
    """Start the timer of one canning step; Garden looks the minutes up itself."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/canning/checklist/start-timer", json=body, headers=headers)


@router.post("/preservation/canning/seal-check")
async def garden_canning_seal_check(request: Request):
    """Remind the caller in 24 hours to check the jar seals."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/canning/seal-check", json=body, headers=headers)


@router.get("/preservation/altitude")
async def garden_preservation_altitude(request: Request):
    """The household's altitude, or a suggestion from the weather location."""
    headers = await _verified_headers(request)
    return await _call("GET", "/preservation/altitude", headers=headers)


@router.post("/preservation/tincture")
async def garden_tincture_ratio(request: Request):
    """Calculate tincture ratios (dried 1:5, fresh 1:2)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/tincture", json=body, headers=headers)


@router.post("/preservation/oxymel")
async def garden_oxymel_ratio(request: Request):
    """Calculate oxymel ratios (honey : vinegar = 1:1)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/oxymel", json=body, headers=headers)


@router.post("/preservation/glycerite")
async def garden_glycerite_ratio(request: Request):
    """Calculate glycerite ratios (herb : glycerin : water)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/glycerite", json=body, headers=headers)


@router.post("/preservation/infused-oil")
async def garden_infused_oil_ratio(request: Request):
    """Calculate infused oil ratios (herb : oil = 1:1)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/infused-oil", json=body, headers=headers)


@router.post("/preservation/salve")
async def garden_salve_ratio(request: Request):
    """Calculate salve ratios (oil : beeswax = 4:1)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/salve", json=body, headers=headers)


@router.post("/preservation/strain-reminder")
async def garden_strain_reminder(request: Request):
    """Remind the caller when a herb jar is ready to strain."""
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("POST", "/preservation/strain-reminder", json=body, headers=headers)


@router.post("/preservation/brine")
async def garden_brine_calculator(request: Request):
    """Calculate lacto-fermentation brine amounts."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/brine", json=body, headers=headers)


@router.post("/preservation/dehydration")
async def garden_dehydration_guide(request: Request):
    """Get dehydration temperature and conditioning guide."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/dehydration", json=body, headers=headers)


@router.post("/preservation/shelf-life")
async def garden_preservation_shelf_life(request: Request):
    """Shelf-life window and optional use-by date for a preservation method."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/shelf-life", json=body, headers=headers)


@router.post("/preservation/jars-needed")
async def garden_preservation_jars_needed(request: Request):
    """Estimate jars needed for a harvest weight."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/jars-needed", json=body, headers=headers)


@router.post("/preservation/blanching")
async def garden_preservation_blanching(request: Request):
    """Blanching time and prep for freezing a vegetable."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/blanching", json=body, headers=headers)


@router.post("/preservation/blanching/start-timer")
async def garden_preservation_blanching_start_timer(request: Request):
    """Start a blanching timer for a vegetable (minutes looked up server-side)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/preservation/blanching/start-timer", json=body, headers=headers)


@router.get("/preservation/supplies")
async def garden_preservation_supplies(request: Request):
    """Export supplies and tools from the preservation catalog."""
    headers = await _verified_headers(request)
    return await _call("GET", "/preservation/supplies", headers=headers)


@router.get("/pantry-batches")
async def garden_list_pantry_batches(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/pantry-batches",
        params={k: v for k, v in request.query_params.items() if k in ("goal_id", "include_empty")},
        headers=headers,
    )


@router.post("/pantry-batches")
async def garden_create_pantry_batch(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/pantry-batches", json=body, headers=headers)


@router.patch("/pantry-batches/{batch_id}")
async def garden_patch_pantry_batch(batch_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("PATCH", f"/pantry-batches/{seg(batch_id)}", json=body, headers=headers)


@router.post("/pantry-batches/{batch_id}/use")
async def garden_use_pantry_batch(batch_id: str, request: Request):
    # Every family role may take something out of the pantry, children included.
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("POST", f"/pantry-batches/{seg(batch_id)}/use", json=body, headers=headers)


@router.delete("/pantry-batches/{batch_id}")
async def garden_delete_pantry_batch(batch_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/pantry-batches/{seg(batch_id)}", headers=headers)


# --------------------------------------------------------------------------- Root-cellar curing tracker (Preserving tools, part 2)


@router.get("/curing")
async def garden_list_curing_entries(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/curing",
        params={k: v for k, v in request.query_params.items() if k in ("include_done",)},
        headers=headers,
    )


@router.get("/curing/profiles")
async def garden_list_curing_profiles(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/curing/profiles", headers=headers)


@router.post("/curing")
async def garden_create_curing_entry(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/curing", json=body, headers=headers)


@router.patch("/curing/{entry_id}")
async def garden_patch_curing_entry(entry_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("PATCH", f"/curing/{seg(entry_id)}", json=body, headers=headers)


@router.delete("/curing/{entry_id}")
async def garden_delete_curing_entry(entry_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/curing/{seg(entry_id)}", headers=headers)


# --------------------------------------------------------------------------- Herbal Batches


@router.get("/herbal-batches")
async def garden_list_herbal_batches(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/herbal-batches",
        params={k: v for k, v in request.query_params.items() if k in ("herb_key", "include_empty")},
        headers=headers,
    )


@router.post("/herbal-batches")
async def garden_create_herbal_batch(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/herbal-batches", json=body, headers=headers)


@router.patch("/herbal-batches/{batch_id}")
async def garden_patch_herbal_batch(batch_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("PATCH", f"/herbal-batches/{seg(batch_id)}", json=body, headers=headers)


@router.post("/herbal-batches/{batch_id}/use")
async def garden_use_herbal_batch(batch_id: str, request: Request):
    # Every family role may use a herbal batch, children included.
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("POST", f"/herbal-batches/{seg(batch_id)}/use", json=body, headers=headers)


@router.delete("/herbal-batches/{batch_id}")
async def garden_delete_herbal_batch(batch_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/herbal-batches/{seg(batch_id)}", headers=headers)


# --------------------------------------------------------------------------- Herbal Guide (catalog, harvest windows, remedy suggestions)


@router.get("/herbal/catalog")
async def garden_herbal_catalog(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/herbal/catalog", headers=headers)


@router.get("/herbal/herbs/{key}")
async def garden_herbal_herb_get(key: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/herbal/herbs/{seg(key)}", headers=headers)


@router.get("/herbal/harvest-windows")
async def garden_herbal_harvest_windows(request: Request):
    headers = await _verified_headers(request)
    herb_keys = request.query_params.getlist("herb_keys")
    params = {"herb_keys": herb_keys} if herb_keys else {}
    return await _call(
        "GET",
        "/herbal/harvest-windows",
        params=params,
        headers=headers,
    )


@router.get("/herbal/seed-suggestions")
async def garden_herbal_seed_suggestions(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/herbal/seed-suggestions", headers=headers)


@router.get("/herbal/preparation-methods")
async def garden_herbal_preparation_methods(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/herbal/preparation-methods", headers=headers)


@router.get("/herbal/remedies/suggest")
async def garden_herbal_remedies_suggest(request: Request):
    headers = await _verified_headers(request)
    return await _call(
        "GET",
        "/herbal/remedies/suggest",
        params={k: v for k, v in request.query_params.items() if k in ("max_results", "include_stored")},
        headers=headers,
    )


# --------------------------------------------------------------------------- assistant: one answer any surface can use (Phase 7)

#: Roles that may add plants from a photo (the same rule as adding one in the UI).
_ADULT_ROLES = frozenset({"adult_child", "mother", "father", "admin"})


async def _acting(request: Request) -> dict:
    """The verified caller, with the credentials their own uploads will use.

    The photo store needs the caller's Nextcloud account (``nextcloud_url``,
    ``nextcloud_user``, ``nextcloud_pass``), so this is the full resolved
    identity -- the same one the recipe photo import uses -- not the trimmed
    ``{user, is_admin, family_role}``. Anyone not signed in is a 401.
    """
    from services.gateway import main as gateway

    await _verified_headers(request)  # 401 for anyone not signed in
    # `_acting_identity` is the authority on *who* (and their role); the resolved
    # credentials add the Nextcloud account the photo is stored in.
    trimmed = dict(await gateway._acting_identity(request) or {})
    try:
        full = gateway._identity_cred_dict(await gateway._resolve_acting_identity(request))
    except HTTPException:
        raise
    except Exception as exc:
        # Without the full identity the photo would be stored with no Nextcloud
        # account and the person told nothing about why: say it instead.
        log.warning("[garden] resolving the caller's identity failed: %s: %s", type(exc).__name__, exc)
        raise HTTPException(
            status_code=503,
            detail="Your account details could not be read from Identity just now. Try again shortly.",
        ) from exc
    return {**full, **trimmed}


@router.get("/assistant/summary")
async def garden_assistant_summary(request: Request):
    """Today's care, harvest-ready plants, pantry progress -- one grounded answer."""
    from services.gateway import garden_assist

    creds = await _acting(request)
    return await garden_assist.summarize(creds)


@router.post("/assistant/log-care")
async def garden_assistant_log_care(request: Request):
    """Log care for whatever the body names (a plant, a species, or a room)."""
    from services.gateway import garden_assist

    creds = await _acting(request)
    body = await _json_body(request)
    target = str(body.get("target") or "").strip()
    if not target:
        raise HTTPException(status_code=422, detail="Name a plant, a species or a room.")
    return await garden_assist.log_care(
        creds,
        target,
        action=str(body.get("action") or "water"),
        still_damp=bool(body.get("still_damp")),
        source=str(body.get("source") or "voice"),
        postpone_days=body.get("postpone_days"),
    )


@router.post("/assistant/log-harvest")
async def garden_assistant_log_harvest(request: Request):
    """Log a harvest against whatever the body names."""
    from services.gateway import garden_assist

    creds = await _acting(request)
    body = await _json_body(request)
    target = str(body.get("target") or "").strip()
    try:
        quantity = float(body.get("quantity"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="A harvest needs a quantity.") from None
    if not target:
        raise HTTPException(status_code=422, detail="Name the plant you picked.")
    return await garden_assist.log_harvest(
        creds,
        target,
        quantity=quantity,
        unit=str(body.get("unit") or "lb"),
        disposition=str(body.get("disposition") or "fresh"),
        notes=body.get("notes"),
    )


@router.get("/assistant/plan-context")
async def garden_assistant_plan_context(request: Request):
    """The real yard and family the planner should reason from.

    Every part must be read: a planner told "no beds, no goals" because the
    Garden answered 500 would plan for an empty yard. A failed read is a 502
    naming which part and why.
    """
    headers = await _verified_headers(request)
    parts = {}
    for name, path in (("profile", "/profile"), ("locations", "/locations"),
                       ("pantry goals", "/pantry-goals"), ("plans", "/plans")):
        status, body = await _garden_json("GET", path, headers=headers)
        if status >= 400:
            detail = body.get("detail") if isinstance(body, dict) else None
            raise HTTPException(
                status_code=502,
                detail=f"The garden could not read its {name} (HTTP {status})" + (f": {detail}" if detail else "."),
            )
        parts[name] = body

    def listed(body: dict, key: str) -> list:
        # ``_decode`` wraps a bare list (GET /locations) as {"locations": [...]}.
        value = body.get(key) if isinstance(body, dict) else None
        return value if isinstance(value, list) else []

    beds = [
        loc for loc in listed(parts["locations"], "locations")
        if isinstance(loc, dict) and loc.get("kind") not in ("indoor_room",)
    ]
    return {
        "profile": parts["profile"],
        "beds": beds,
        "pantry_goals": listed(parts["pantry goals"], "goals"),
        "plans": listed(parts["plans"], "plans"),
    }


# --------------------------------------------------------------------------- Alpaca Vision: Plant ID, Plant Doctor, journal


async def _garden_json_body(
    method: str, path: str, *, headers: dict, params: dict | None = None, json: Any = None
) -> dict:
    """A Garden answer as just its body, for routes that need nothing else."""
    _, body = await _garden_json(method, path, headers=headers, params=params, json=json)
    return body


def _detail_of(body: dict, fallback: str) -> str:
    """A Garden refusal's message, so the caller hears the real reason."""
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str) and detail:
        return detail
    if isinstance(detail, list) and detail:
        first = detail[0]
        if isinstance(first, dict) and first.get("msg"):
            return str(first["msg"])
    return fallback


async def _read_upload(request: Request, field: str = "image") -> bytes:
    """The uploaded photo, refusing the two cases that cannot be vision'd.

    Duck-typed on purpose: Starlette's form parser returns its own ``UploadFile``,
    which is not an instance of ``fastapi.UploadFile`` on every version.
    """
    form = await request.form()
    upload = form.get(field)
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(status_code=422, detail=f"Attach the photo as '{field}'")
    raw = await upload.read()
    if not raw:
        raise HTTPException(status_code=422, detail="The photo is empty")
    return raw


@router.post("/vision/identify")
async def garden_vision_identify(request: Request):
    """Snap-to-add: identify a plant (or seed packet) and offer catalog matches."""
    from services.gateway import garden_vision

    ident = await _acting(request)
    role = str(ident.get("family_role") or "").lower()
    if not (ident.get("is_admin") or role in _ADULT_ROLES):
        raise HTTPException(status_code=403, detail="Adults and admins only: add a plant from a photo.")
    raw = await _read_upload(request)
    headers = await _verified_headers(request)

    async def search(query: str, category: str | None) -> dict:
        params: dict = {"q": query, "limit": 5}
        if category:
            params["category"] = category
        return await _garden_json_body("GET", "/species/search", headers=headers, params=params)

    try:
        return await garden_vision.identify(raw, creds=ident, search=search)
    except garden_vision.VisionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except garden_vision.VisionFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/plants/{plant_id}/diagnose")
async def garden_diagnose_plant(plant_id: str, request: Request):
    """Plant Doctor: a diagnosis from a leaf photo plus this plant's own history.

    The diagnosis is saved as a ``diagnosis`` photo on the plant's timeline, so
    the answer is still there next week (with the photo, when Nextcloud is set).
    """
    from services.gateway import garden_vision

    creds = await _acting(request)
    raw = await _read_upload(request)
    headers = await _verified_headers(request)
    form = await request.form()
    symptoms = form.get("symptoms")

    plant_status, plant = await _garden_json("GET", f"/plants/{seg(plant_id)}", headers=headers)
    if plant_status == 404 or not plant or plant.get("detail"):
        raise HTTPException(status_code=404, detail="Plant not found")
    _, logs = await _garden_json("GET", f"/plants/{seg(plant_id)}/logs", headers=headers, params={"limit": 10})
    _, today = await _garden_json("GET", "/today", headers=headers)

    try:
        diagnosis = await garden_vision.diagnose(
            raw,
            creds=creds,
            plant=plant,
            logs=logs.get("logs") or [],
            weather=today.get("weather"),
            symptoms=str(symptoms) if symptoms else None,
        )
    except garden_vision.VisionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except garden_vision.VisionFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    stored = await garden_vision.upload_photo(raw, creds=creds, plant_id=plant_id)
    photo_status, photo = await _garden_json(
        "POST",
        f"/plants/{seg(plant_id)}/photos",
        headers=headers,
        json={
            "kind": "diagnosis",
            "notes": str(symptoms) if symptoms else None,
            "nextcloud_path": stored.get("nextcloud_path"),
            "thumb_base64": stored.get("thumb_base64"),
            "ai_summary_json": garden_vision.as_summary_json(diagnosis),
        },
    )
    if photo_status >= 400:
        raise HTTPException(status_code=photo_status, detail=_detail_of(photo, "The diagnosis could not be saved"))
    return {
        "diagnosis": diagnosis,
        "photo": photo,
        "nextcloud_warning": stored.get("warning"),
    }


@router.post("/plants/{plant_id}/photos", status_code=201)
async def garden_add_plant_photo(plant_id: str, request: Request):
    """Add a growth-journal photo (every family role; it is the family's journal)."""
    from services.gateway import garden_vision

    creds = await _acting(request)
    raw = await _read_upload(request)
    headers = await _verified_headers(request)
    form = await request.form()
    kind = str(form.get("kind") or "progress")

    # A photo for a plant that does not exist must not reach Nextcloud: the
    # upload happens first otherwise, and the file is orphaned.
    plant_status, _plant = await _garden_json("GET", f"/plants/{seg(plant_id)}", headers=headers)
    if plant_status == 404:
        raise HTTPException(status_code=404, detail="Plant not found")
    notes = form.get("notes")

    stored = await garden_vision.upload_photo(raw, creds=creds, plant_id=plant_id)
    photo_status, photo = await _garden_json(
        "POST",
        f"/plants/{seg(plant_id)}/photos",
        headers=headers,
        json={
            "kind": kind,
            "notes": str(notes) if notes else None,
            "nextcloud_path": stored.get("nextcloud_path"),
            "thumb_base64": stored.get("thumb_base64"),
        },
    )
    if photo_status >= 400:
        raise HTTPException(status_code=photo_status, detail=_detail_of(photo, "The photo could not be saved"))
    return {"photo": photo, "nextcloud_warning": stored.get("warning")}


@router.get("/plants/{plant_id}/photos")
async def garden_list_plant_photos(plant_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plants/{seg(plant_id)}/photos", headers=headers)


@router.get("/plants/{plant_id}/photos/{photo_id}/thumb")
async def garden_plant_photo_thumb(plant_id: str, photo_id: str, request: Request):
    """The local thumbnail, streamed straight through (the UI loads these fast).

    A browser ``<img>`` cannot send a Bearer header, so this also accepts the
    signed media token the rest of the app uses for images (``?user=&mt=``) --
    and, like those, a bad token is a 403 rather than a silent fallback.
    """
    from services.gateway import main as gateway
    from services.gateway.config import GARDEN_SVC
    from services.gateway.main import shared_http_client

    media_ident = await gateway._resolve_identity_from_media_token(request)
    headers = await _verified_headers(request) if media_ident is None else {
        "X-User-Id": str(media_ident.get("user") if isinstance(media_ident, dict) else ""),
    }
    merged = dict(_HEADERS)
    merged.update(headers)
    path = checked_path(f"/plants/{seg(plant_id)}/photos/{seg(photo_id)}/thumb")
    async with shared_http_client() as client, client.get(
        f"{GARDEN_SVC.rstrip('/')}{path}",
        headers=merged,
        timeout=_TIMEOUT,
    ) as resp:
        if resp.status == 404:
            raise HTTPException(status_code=404, detail="No thumbnail for this photo")
        if resp.status != 200:
            # A refusal or a Garden failure is not "no thumbnail": say what happened.
            detail = "The garden service could not serve the thumbnail"
            with suppress(ValueError, aiohttp.ContentTypeError):
                body = await resp.json(content_type=None)
                if isinstance(body, dict) and body.get("detail"):
                    detail = str(body["detail"])
            raise HTTPException(status_code=resp.status if resp.status < 500 else 502, detail=detail)
        return Response(
            content=await resp.read(),
            media_type=resp.headers.get("Content-Type") or "image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )


@router.delete("/plants/{plant_id}/photos/{photo_id}")
async def garden_delete_plant_photo(plant_id: str, photo_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/plants/{seg(plant_id)}/photos/{seg(photo_id)}", headers=headers)


# --------------------------------------------------------------------------- Home Hub hardware (Phase 8)


@router.get("/hardware/discover")
async def garden_hardware_discover(request: Request, fresh: bool = False):
    """What garden hardware Home Hub has (drives whether the UI shows any)."""
    headers = await _verified_headers(request)
    return await _call(
        "GET", "/hardware/discover", params={"fresh": "true" if fresh else "false"}, headers=headers
    )


@router.get("/bindings")
async def garden_list_bindings(
    request: Request,
    plant_id: str | None = None,
    location_id: str | None = None,
):
    """Bindings for a plant, a bed, or the whole house, with live readings."""
    headers = await _verified_headers(request)
    params = {key: value for key, value in (("plant_id", plant_id), ("location_id", location_id)) if value}
    return await _call("GET", "/bindings", params=params, headers=headers)


@router.put("/bindings/{target_kind}/{target_id}")
async def garden_upsert_binding(target_kind: str, target_id: str, request: Request):
    """Create or update a plant's or bed's hardware binding (parents/admins)."""
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call(
        "PUT", f"/bindings/{seg(target_kind)}/{seg(target_id)}", json=body, headers=headers
    )


@router.delete("/bindings/{target_kind}/{target_id}")
async def garden_delete_binding(target_kind: str, target_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/bindings/{seg(target_kind)}/{seg(target_id)}", headers=headers)


@router.post("/bindings/{binding_id}/valve/run")
async def garden_run_valve(binding_id: str, request: Request):
    """Open a guarded irrigation valve (parents/admins)."""
    headers = await _verified_headers(request)
    body = await _json_body(request, required=False)
    return await _call("POST", f"/bindings/{seg(binding_id)}/valve/run", json=body, headers=headers)


@router.post("/bindings/{binding_id}/valve/stop")
async def garden_stop_valve(binding_id: str, request: Request):
    """Close an irrigation valve now (parents/admins)."""
    headers = await _verified_headers(request)
    return await _call("POST", f"/bindings/{seg(binding_id)}/valve/stop", headers=headers)


@router.get("/tags/{tag_id}")
async def garden_scan_tag(tag_id: str, request: Request):
    """Scan an NFC/QR tag: which plant or bed, and what is owed (every role)."""
    headers = await _verified_headers(request)
    return await _call("GET", f"/tags/{seg(tag_id)}", headers=headers)



# ========================= Phase 9: Seed Packet Vault, Reviews & Prices =========================


@router.post("/seed-packets/import/url")
async def garden_seed_packet_import_url(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-packets/import/url", json=body, headers=headers)


@router.post("/seed-packets/import/paste")
async def garden_seed_packet_import_paste(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-packets/import/paste", json=body, headers=headers)


@router.get("/seed-packets")
async def garden_list_seed_packets(request: Request):
    headers = await _verified_headers(request)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k in ("species_ref", "retailer", "wishlisted", "source")
    }
    return await _call("GET", "/seed-packets", params=params, headers=headers)


@router.post("/seed-packets")
async def garden_create_seed_packet(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-packets", json=body, headers=headers)


@router.get("/seed-packets/{packet_id}")
async def garden_get_seed_packet(packet_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/seed-packets/{seg(packet_id)}", headers=headers)


@router.patch("/seed-packets/{packet_id}")
async def garden_patch_seed_packet(packet_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PATCH", f"/seed-packets/{seg(packet_id)}", json=body, headers=headers)


@router.delete("/seed-packets/{packet_id}")
async def garden_delete_seed_packet(packet_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/seed-packets/{seg(packet_id)}", headers=headers)


@router.get("/seed-reviews/species/{species_key}")
async def garden_species_seed_reviews(species_key: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/seed-reviews/species/{seg(species_key)}", headers=headers)


@router.get("/seed-reviews")
async def garden_list_seed_reviews(request: Request):
    headers = await _verified_headers(request)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k in ("species_key", "zone", "min_rating", "would_buy_again", "limit")
    }
    return await _call("GET", "/seed-reviews", params=params, headers=headers)


@router.post("/seed-reviews")
async def garden_create_seed_review(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-reviews", json=body, headers=headers)


@router.get("/seed-reviews/{review_id}")
async def garden_get_seed_review(review_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/seed-reviews/{seg(review_id)}", headers=headers)


@router.patch("/seed-reviews/{review_id}")
async def garden_patch_seed_review(review_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PATCH", f"/seed-reviews/{seg(review_id)}", json=body, headers=headers)


@router.delete("/seed-reviews/{review_id}")
async def garden_delete_seed_review(review_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/seed-reviews/{seg(review_id)}", headers=headers)


@router.post("/seed-prices/optimize-cart")
async def garden_optimize_seed_cart(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-prices/optimize-cart", json=body, headers=headers)


@router.get("/seed-prices/parity/{species_key}")
async def garden_seed_price_parity(species_key: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/seed-prices/parity/{seg(species_key)}", headers=headers)


@router.get("/seed-prices")
async def garden_list_seed_prices(request: Request):
    headers = await _verified_headers(request)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k in ("species_key", "retailer", "kind", "status", "limit")
    }
    return await _call("GET", "/seed-prices", params=params, headers=headers)


@router.post("/seed-prices")
async def garden_create_seed_price(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-prices", json=body, headers=headers)


@router.get("/seed-prices/{check_id}")
async def garden_get_seed_price(check_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/seed-prices/{seg(check_id)}", headers=headers)


@router.patch("/seed-prices/{check_id}")
async def garden_patch_seed_price(check_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PATCH", f"/seed-prices/{seg(check_id)}", json=body, headers=headers)


@router.delete("/seed-prices/{check_id}")
async def garden_delete_seed_price(check_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/seed-prices/{seg(check_id)}", headers=headers)


# ========================= Phase 9: Plant Experiments & Journal =========================


@router.get("/plant-experiments")
async def garden_list_plant_experiments(request: Request):
    headers = await _verified_headers(request)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k in ("experiment_type", "status", "limit")
    }
    return await _call("GET", "/plant-experiments", params=params, headers=headers)


@router.post("/plant-experiments")
async def garden_create_plant_experiment(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/plant-experiments", json=body, headers=headers)


@router.get("/plant-experiments/{experiment_id}")
async def garden_get_plant_experiment(experiment_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plant-experiments/{seg(experiment_id)}", headers=headers)


@router.patch("/plant-experiments/{experiment_id}")
async def garden_patch_plant_experiment(experiment_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PATCH", f"/plant-experiments/{seg(experiment_id)}", json=body, headers=headers)


@router.delete("/plant-experiments/{experiment_id}")
async def garden_delete_plant_experiment(experiment_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/plant-experiments/{seg(experiment_id)}", headers=headers)


@router.get("/plant-journal-entries")
async def garden_list_plant_journal_entries(request: Request):
    headers = await _verified_headers(request)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k in ("entry_type", "plant_id", "experiment_id", "limit")
    }
    return await _call("GET", "/plant-journal-entries", params=params, headers=headers)


@router.post("/plant-journal-entries")
async def garden_create_plant_journal_entry(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/plant-journal-entries", json=body, headers=headers)


@router.get("/plant-journal-entries/{entry_id}")
async def garden_get_plant_journal_entry(entry_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/plant-journal-entries/{seg(entry_id)}", headers=headers)


@router.patch("/plant-journal-entries/{entry_id}")
async def garden_patch_plant_journal_entry(entry_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PATCH", f"/plant-journal-entries/{seg(entry_id)}", json=body, headers=headers)


@router.delete("/plant-journal-entries/{entry_id}")
async def garden_delete_plant_journal_entry(entry_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/plant-journal-entries/{seg(entry_id)}", headers=headers)


# --- Planted Seed/Seedling Batch Tracker (seed_starts) ---


@router.get("/seed-starts")
async def garden_list_seed_starts(request: Request):
    headers = await _verified_headers(request)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k in ("seed_packet_id", "location_id", "stage")
    }
    return await _call("GET", "/seed-starts", params=params, headers=headers)


@router.post("/seed-starts")
async def garden_create_seed_start(request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", "/seed-starts", json=body, headers=headers)


@router.get("/seed-starts/{start_id}")
async def garden_get_seed_start(start_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", f"/seed-starts/{seg(start_id)}", headers=headers)


@router.patch("/seed-starts/{start_id}")
async def garden_patch_seed_start(start_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("PATCH", f"/seed-starts/{seg(start_id)}", json=body, headers=headers)


@router.post("/seed-starts/{start_id}/advance-stage")
async def garden_advance_seed_start_stage(start_id: str, request: Request):
    headers = await _verified_headers(request)
    params = dict(request.query_params)
    return await _call("POST", f"/seed-starts/{seg(start_id)}/advance-stage", params=params, headers=headers)


@router.post("/seed-starts/{start_id}/promote")
async def garden_promote_seed_start(start_id: str, request: Request):
    headers = await _verified_headers(request)
    body = await _json_body(request)
    return await _call("POST", f"/seed-starts/{seg(start_id)}/promote", json=body, headers=headers)


@router.delete("/seed-starts/{start_id}")
async def garden_delete_seed_start(start_id: str, request: Request):
    headers = await _verified_headers(request)
    return await _call("DELETE", f"/seed-starts/{seg(start_id)}", headers=headers)


# --- Zone-Aware Seed Advisor ---


@router.get("/seed-advisor/summary")
async def garden_seed_advisor_summary(request: Request):
    headers = await _verified_headers(request)
    return await _call("GET", "/seed-advisor/summary", headers=headers)


@router.get("/seed-advisor/sow-now")
async def garden_seed_advisor_sow_now(request: Request):
    headers = await _verified_headers(request)
    params = {k: v for k, v in request.query_params.items() if k in ("limit",)}
    return await _call("GET", "/seed-advisor/sow-now", params=params, headers=headers)


@router.get("/seed-advisor/sow-next")
async def garden_seed_advisor_sow_next(request: Request):
    headers = await _verified_headers(request)
    params = {k: v for k, v in request.query_params.items() if k in ("weeks_ahead", "limit")}
    return await _call("GET", "/seed-advisor/sow-next", params=params, headers=headers)


@router.get("/seed-advisor/new-cultivars")
async def garden_seed_advisor_new_cultivars(request: Request):
    headers = await _verified_headers(request)
    params = {k: v for k, v in request.query_params.items() if k in ("limit",)}
    return await _call("GET", "/seed-advisor/new-cultivars", params=params, headers=headers)

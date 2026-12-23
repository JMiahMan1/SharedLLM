"""Family safety from the app: "On my way", SOS, and important places.

* ``POST /api/family/on-my-way`` tells the rest of the family you are heading
  home, with the drive time by road when geo can give one.
* ``POST /api/family/sos`` with ``{"confirm": true}`` is an urgent (priority 5)
  ``family_safety`` notice to everyone else, with your last known position.
  Telemetry delivers priority 5 family_safety notices even to people who
  switched the category off.
* Each person may send one SOS a minute and one On my way every five
  minutes; sooner is answered 429 with when it can be sent again.
* ``PUT /api/geo/places/{zone_id}`` marks a place important and chooses who
  hears about arrivals and departures there (geo sends those notices). Only
  an admin may.
* ``/api/geo/saved-places`` lists, adds, changes and removes the places people
  save from Wander. Every place is a HomeHub zone (HomeHub is the only store of
  places); with no HomeHub these answer 503 and nothing is kept anywhere else.

The other family_safety notices come from identity (low phone battery) and
geo (important places, long stops). See docs/FAMILY_HUB.md.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request

from services.common import device_noun, notify
from services.common.http import get_client
from services.gateway import notices
from services.gateway.config import GEO_SVC, IDENTITY_SVC, INTERNAL_SECRET

log = logging.getLogger("gateway.family_safety")

router = APIRouter()

_HEADERS = {"X-Internal-Secret": INTERNAL_SECRET}
_TIMEOUT = aiohttp.ClientTimeout(total=10)
#: A last position older than this is said to be old in the SOS notice.
STALE_FIX_S = 15 * 60
#: Seconds before the same person can send another SOS or On my way.
SOS_COOLDOWN_S = 60
ON_MY_WAY_COOLDOWN_S = 5 * 60
#: Seconds before the same member's phone can be rung again.
FIND_PHONE_COOLDOWN_S = 30


async def _caller(request: Request) -> str:
    from services.gateway.main import _require_authenticated

    return await _require_authenticated(request)


async def _get_json(url: str, **params) -> Any:
    try:
        async with get_client().get(url, params=params or None, headers=_HEADERS, timeout=_TIMEOUT) as resp:
            return await resp.json(content_type=None) if resp.status == 200 else None
    except Exception as e:
        log.warning(f"[family-safety] {url}: {type(e).__name__}: {e}")
        return None


async def _device(user: str) -> str:
    """What ``user`` carries: "phone", "tablet", "phone or tablet" or "device"."""
    return await device_noun.noun_for(user, client=get_client(), identity=IDENTITY_SVC, secret=INTERNAL_SECRET)


def _ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min ago" if rest else f"{hours} h ago"


def _wait_text(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} s"
    return f"{-(-seconds // 60)} min"


async def _start_cooldown(kind: str, user: str, seconds: int, sent_already: str) -> str | None:
    """Claim ``user``'s cooldown for ``kind`` (Redis SET NX EX); its key, or
    None when Redis cannot be reached. Already running: 429 saying when it
    can be sent again. A Redis failure lets the notice through, because a
    missed cooldown is better than a lost SOS."""
    from services.gateway.notices import _redis

    key = f"family_safety:cooldown:{kind}:{user}"
    try:
        async with _redis() as conn:
            if await conn.set(key, "1", nx=True, ex=seconds):
                return key
            left = max(1, int(await conn.ttl(key)))
    except Exception as e:
        log.warning(f"[family-safety] cooldown for {kind} unavailable: {type(e).__name__}: {e}")
        return None
    raise HTTPException(status_code=429, headers={"Retry-After": str(left)},
                        detail=f"{sent_already} You can send it again in {_wait_text(left)}.")


async def _end_cooldown(key: str | None) -> None:
    """Nobody was told, so the person may try again at once."""
    if key is None:
        return
    from services.gateway.notices import _redis

    try:
        async with _redis() as conn:
            await conn.delete(key)
    except Exception as e:
        log.warning(f"[family-safety] could not clear {key}: {type(e).__name__}: {e}")


def on_my_way_text(name: str, eta: dict | None) -> tuple[str, str]:
    if eta and eta.get("arrived"):
        return f"{name} is on the way", "Already at home."
    if eta and eta.get("duration_s") is not None:
        minutes = max(1, round(eta["duration_s"] / 60))
        return f"{name} is on the way home", f"Home in about {minutes} min by road."
    return f"{name} is on the way home", "No drive time yet."


def sos_text(name: str, location: dict | None, now: float) -> tuple[str, str, str | None]:
    """(title, body, map link) for an SOS; the link is None with no position."""
    title = f"SOS from {name}"
    if not location or location.get("latitude") is None:
        return title, f"{name} needs help. No position is known.", None
    lat, lon = float(location["latitude"]), float(location["longitude"])
    stamp = location.get("timestamp")
    if stamp is None:
        stamp = location.get("updated_at")
    seen = float(stamp) if stamp is not None else now
    when = _ago(max(0.0, now - seen))
    old = " (may be out of date)" if now - seen > STALE_FIX_S else ""
    link = f"https://www.openstreetmap.org/?mlat={lat:.5f}&mlon={lon:.5f}#map=17/{lat:.5f}/{lon:.5f}"
    return title, f"{name} needs help. Last seen {when}{old} at {lat:.5f}, {lon:.5f}.", link


@router.post("/api/family/on-my-way")
async def on_my_way(request: Request):
    user = await _caller(request)
    cooldown = await _start_cooldown("on_my_way", user, ON_MY_WAY_COOLDOWN_S,
                                     "Your family was already told you are on the way.")
    eta = await _get_json(f"{GEO_SVC}/people/{user}/eta", to="home", viewer=user)
    title, body = on_my_way_text(user.title(), eta)
    url = notify.link("wander", person=user)
    sent = await notify.send_many(
        [u for u in await notify.family() if u != user],
        lambda viewer: notify.notice(
            viewer, "family_safety", title, body, link=url, priority=3, tag=f"on_my_way:{user}",
            data={"person": user, "eta": (eta or {}).get("eta")}, actions=[notify.view_action(url, "Map")]),
    )
    if not sent:
        await _end_cooldown(cooldown)
    return {"status": "SUCCESS", "sent": sent, "eta_s": (eta or {}).get("duration_s")}


#: A position the phone took this recently is used as is for an SOS or a
#: check-in; older, the stored last fix is no worse.
FRESH_POSITION_S = 5 * 60
CHECK_IN_COOLDOWN_S = 2 * 60


def fresh_position(body: Any, now: float) -> dict | None:
    """The position the phone sent with the request, in the stored location's
    shape, when it is real and fresh; None otherwise."""
    pos = body.get("position") if isinstance(body, dict) else None
    if not isinstance(pos, dict):
        return None
    try:
        lat, lon = float(pos["lat"]), float(pos["lon"])
        at = float(pos.get("at") or now * 1000) / 1000
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    if now - at > FRESH_POSITION_S or at - now > 60:
        return None
    return {"latitude": lat, "longitude": lon, "timestamp": at, "accuracy": pos.get("accuracy")}


@router.post("/api/family/sos")
async def sos(request: Request):
    user = await _caller(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict) or body.get("confirm") is not True:
        raise HTTPException(status_code=422, detail="An SOS must be confirmed")
    cooldown = await _start_cooldown("sos", user, SOS_COOLDOWN_S, "Your SOS went out less than a minute ago.")
    now = time.time()
    # Where the phone is right now when it could tell (it asks for a fix as
    # the SOS is sent); the last stored fix only when it could not.
    location = fresh_position(body, now) or await _get_json(f"{IDENTITY_SVC}/api/users/{user}/location")
    title, text, link = sos_text(user.title(), location, now)
    url = notify.link("wander", person=user)
    actions = [notify.view_action(url, "Map")]
    if link:
        actions.append(notify.view_action(link, "Directions"))
    # SOS alerts only go to parents (parent-only visibility)
    from services.gateway.main import _my_parents
    parents, _ = await _my_parents(user)
    sent = await notify.send_many(
        parents,
        lambda viewer: notify.notice(
            viewer, "family_safety", title, text, link=url, priority=5, tag=f"sos:{user}",
            once=f"sos:{user}:{int(now)}", data={"person": user, "sos": True, "map": link}, actions=actions,
            audience="parents"),
    )
    log.warning(f"[family-safety] SOS from {user}: {sent} of {len(parents)} parent notices accepted")
    if not sent:
        await _end_cooldown(cooldown)

    return {"status": "SUCCESS", "sent": sent, "parents": len(parents), "located": link is not None}


CRASH_COOLDOWN_S = 2 * 60

#: Every crash alert, "I'm OK" and hard hit the phone let go, newest first,
#: with what the phone decided on (the hit, any fall before it, the GPS before
#: and after, the device), so a false alarm can be worked out afterwards.
CRASH_REPORTS_KEY = "family_safety:crash_reports"
CRASH_REPORTS_KEEP = 500
#: A report bigger than this keeps its summary and drops the raw traces.
CRASH_REPORT_MAX_BYTES = 64_000
CRASH_REPORT_KINDS = {"sent": "sent", "crash_false_alarm": "false_alarm", "crash_candidate_ignored": "ignored"}
_TRACES = ("accel_before", "accel_after", "fixes_before", "fixes_after")


def crash_summary(user: str, kind: str, detail: dict) -> str:
    """One log line: what decided it, how hard, the GPS, any fall, the device."""
    d = detail.get("diagnostics") if isinstance(detail.get("diagnostics"), dict) else {}
    dev = d.get("device") if isinstance(d.get("device"), dict) else {}
    parts = [
        f"confirmed_by={d.get('confirmed_by')}", f"ignored={d.get('ignored') or detail.get('reason')}",
        f"first_g={d.get('first_g')}", f"peak_g={d.get('peak_g', detail.get('peak_g'))}",
        f"speed_mph={d.get('speed_before_mph', detail.get('speed_before_mph'))}",
        f"gps_steady={d.get('gps_steady')}", f"fall_ms={d.get('fall_ms')}",
        f"device={dev.get('kind')}/{dev.get('model')}/build {dev.get('app_build')}",
    ]
    if detail.get("answered_after_s") is not None or d.get("answered_after_s") is not None:
        parts.append(f"answered_after_s={detail.get('answered_after_s', d.get('answered_after_s'))}")
    return f"[family-safety] crash report {kind} for {user}: " + " ".join(parts)


async def record_crash_report(user: str, kind: str, detail: dict) -> None:
    """Keep one report (best effort: a lost report never holds up an alert)."""
    from services.gateway.notices import _redis

    entry = {"user": user, "kind": kind, "received_at": time.time(), **detail}
    raw = json.dumps(entry, default=str)
    if len(raw) > CRASH_REPORT_MAX_BYTES and isinstance(entry.get("diagnostics"), dict):
        entry["diagnostics"] = {k: v for k, v in entry["diagnostics"].items() if k not in _TRACES}
        entry["traces_dropped"] = True
        raw = json.dumps(entry, default=str)
    log.warning(crash_summary(user, kind, detail))
    try:
        async with _redis() as conn:
            await conn.lpush(CRASH_REPORTS_KEY, raw)
            await conn.ltrim(CRASH_REPORTS_KEY, 0, CRASH_REPORTS_KEEP - 1)
    except Exception as e:
        log.warning(f"[family-safety] crash report not kept: {type(e).__name__}: {e}")


@router.get("/api/family/crash-reports")
async def crash_reports(request: Request, user: str | None = None, kind: str | None = None, limit: int = 50):
    """Admin only: the crash reports (newest first), optionally one person's
    or one kind's ("sent", "false_alarm", "ignored")."""
    from services.gateway.main import _require_admin
    from services.gateway.notices import _redis

    await _require_admin(request)
    limit = max(1, min(int(limit), CRASH_REPORTS_KEEP))
    try:
        async with _redis() as conn:
            rows = await conn.lrange(CRASH_REPORTS_KEY, 0, CRASH_REPORTS_KEEP - 1)
    except Exception as e:
        raise HTTPException(status_code=503, detail="Crash reports are unavailable") from e
    out = []
    for raw in rows:
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if user and entry.get("user") != user.lower():
            continue
        if kind and entry.get("kind") != kind:
            continue
        out.append(entry)
        if len(out) >= limit:
            break
    return {"reports": out}


def crash_text(name: str, auto: bool, speed_mph: float | None, location: dict | None, now: float,
               device: str = "phone") -> tuple[str, str, str | None]:
    """(title, body, map link) for a crash alert from the phone (``device``: what they carry)."""
    _, where, link = sos_text(name, location, now)
    where = where.replace(f"{name} needs help. ", "")
    how = f" at about {round(speed_mph)} mph" if speed_mph and speed_mph > 0 else ""
    if auto:
        body = f"{name}'s {device} detected a possible crash{how} and they did not answer for a minute. {where}"
    else:
        body = f"{name} asked for help after a possible crash{how}. {where}"
    return f"Possible crash: {name}", body, link


@router.post("/api/family/crash")
async def crash(request: Request):
    """A crash the phone detected (an impact while driving, then the car
    stopped): sent after a minute nobody cancelled, or at once when the person
    tapped Get help. The most urgent notice there is, to everyone else, with
    where the phone was."""
    user = await _caller(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    try:
        cooldown = await _start_cooldown("crash", user, CRASH_COOLDOWN_S, "This crash alert already went out.")
    except HTTPException as e:
        if e.status_code != 429:
            raise
        # The phone retries until it hears back; a retry of an alert that
        # already went out (its answer was lost) is a success, not "try
        # again", or the person would be told their family was not reached.
        return {"status": "SUCCESS", "already_sent": True}
    now = time.time()
    location = fresh_position(body, now) or await _get_json(f"{IDENTITY_SVC}/api/users/{user}/location")
    try:
        speed = float(body.get("speed_before_mph")) if body.get("speed_before_mph") is not None else None
    except (TypeError, ValueError):
        speed = None
    auto = body.get("auto") is not False
    device = await _device(user)
    title, text, link = crash_text(user.title(), auto, speed, location, now, device)
    url = notify.link("wander", person=user)
    actions = [notify.view_action(url, "Map")]
    if link:
        actions.append(notify.view_action(link, "Directions"))
    family = [u for u in await notify.family() if u != user]
    sent = await notify.send_many(
        family,
        lambda viewer: notify.notice(
            viewer, "family_safety", title, text, link=url, priority=5, tag=f"crash:{user}",
            once=f"crash:{user}:{int(now)}", data={"person": user, "crash": True, "auto": auto, "map": link},
            actions=actions),
    )
    log.warning(f"[family-safety] crash alert for {user} (auto={auto}): {sent} of {len(family)} notices accepted")
    await record_crash_report(user, "sent", {
        "auto": auto, "peak_g": body.get("peak_g"), "speed_before_mph": speed, "detected_at": body.get("detected_at"),
        "position": body.get("position"), "notices": sent,
        "diagnostics": body.get("diagnostics") if isinstance(body.get("diagnostics"), dict) else None,
    })
    if not sent:
        await _end_cooldown(cooldown)
        raise HTTPException(status_code=503, detail=f"No one could be told; the {device} will try again")
    return {"status": "SUCCESS", "sent": sent, "family": len(family), "located": link is not None}


def check_in_text(name: str, place: str | None) -> tuple[str, str]:
    if place:
        return f"{name} checked in", f"{name} is at {place}."
    return f"{name} checked in", f"{name} shared where they are."


@router.post("/api/family/check-in")
async def check_in(request: Request):
    """"I'm here": tell the family where you are now, with the place named.
    Needs the phone's own fresh position: a check-in is about now."""
    user = await _caller(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    now = time.time()
    position = fresh_position(body, now)
    if position is None:
        raise HTTPException(
            status_code=422, detail=f"Your {await _device(user)} could not tell where you are, so nothing was sent"
        )
    cooldown = await _start_cooldown("check_in", user, CHECK_IN_COOLDOWN_S, "You checked in a moment ago.")
    lat, lon = position["latitude"], position["longitude"]
    named = await _get_json(f"{GEO_SVC}/place-name", lat=lat, lon=lon) or {}
    title, text = check_in_text(user.title(), named.get("name"))
    url = notify.link("wander", person=user)
    link = f"https://www.openstreetmap.org/?mlat={lat:.5f}&mlon={lon:.5f}#map=17/{lat:.5f}/{lon:.5f}"
    sent = await notify.send_many(
        [u for u in await notify.family() if u != user],
        lambda viewer: notify.notice(
            viewer, "family_presence", title, text, link=url, priority=3, tag=f"check_in:{user}",
            data={"person": user, "lat": lat, "lon": lon, "place": named.get("name")},
            actions=[notify.view_action(url, "Map"), notify.view_action(link, "Directions")]),
    )
    if not sent:
        await _end_cooldown(cooldown)
    return {"status": "SUCCESS", "sent": sent, "place": named.get("name")}


@router.post("/api/phone/find")
async def find_phone(request: Request):
    """Ring the caller's phone. The watch's Find my phone button calls this."""
    user = await _caller(request)
    device = await _device(user)
    if not await notices.find_phone(user, device):
        raise HTTPException(status_code=502, detail=f"Could not reach your {device}")
    return {"status": "SUCCESS", "message": f"Your {device} is ringing."}


@router.post("/api/guardian/find-phone/{user}")
async def ring_member_phone(request: Request, user: str):
    """Ring another member's phone: a parent's Find my phone for a child.

    Only someone the visibility rule allows - a minor's parent, or the person
    themselves - may ring a phone (identity's ``may-view-raw``). It sends the
    same notice the watch's button does, so the phone answers it the same way,
    and a short cooldown per person keeps it from nagging.
    """
    from services.gateway.main import _raw_data_access

    subject = user.strip().lower()
    if not subject:
        raise HTTPException(status_code=422, detail="A member is required")
    await _raw_data_access(request, subject)  # 401/403 unless the caller may see this member
    device = await _device(subject)
    cooldown = await _start_cooldown(
        "find_phone", subject, FIND_PHONE_COOLDOWN_S, f"That {device} is already ringing."
    )
    if not await notices.find_phone(subject, device):
        await _end_cooldown(cooldown)
        raise HTTPException(status_code=502, detail=f"Could not reach that {device}")
    return {"status": "SUCCESS", "message": f"The {device} is ringing."}


def place_payload(body: Any, family: list[str]) -> dict[str, Any]:
    """The validated ``{"important", "notify"}`` for geo. Raises 422 unless
    ``important`` is a boolean and ``notify`` (optional) a list of family
    usernames."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    important = body.get("important")
    if not isinstance(important, bool):
        raise HTTPException(status_code=422, detail="important must be true or false")
    notify_list = body.get("notify", [])
    if not isinstance(notify_list, list) or not all(isinstance(u, str) for u in notify_list):
        raise HTTPException(status_code=422, detail="notify must be a list of usernames")
    names = [u.strip().lower() for u in notify_list]
    unknown = sorted(set(names) - set(family))
    if unknown:
        raise HTTPException(status_code=422, detail=f"Not in the family: {', '.join(unknown)}")
    out = {"important": important, "notify": list(dict.fromkeys(names))}
    if "icon" in body:
        # Checked against geo's list of icons there (422 for anything else).
        out["icon"] = body["icon"] if isinstance(body["icon"], str) else ""
    return out


async def _hub_places(method: str, path: str, *, params: dict[str, str] | None = None, json: Any = None) -> Any:
    """One call to HomeHub's places (``/hub/zones``) with the internal secret; its refusals keep their
    words. A 400 (a bad field) is a 422 here, as the places routes always answered."""
    from services.gateway import discovery_routes as hub

    status, body = await hub._hub(method, path, params=params, json=json)
    if status == 200:
        return body
    message = (body.get("message") or body.get("detail")) if isinstance(body, dict) else None
    code = {400: 422}.get(status, status if status in (403, 404, 409, 503) else 502)
    raise HTTPException(status_code=code, detail=str(message or "The home hub refused that"))


async def places_changed() -> None:
    """Tell geo a place changed, so arrivals and reminders use it at once (best effort)."""
    try:
        async with get_client().post(f"{GEO_SVC}/zones/refresh", headers=_HEADERS, timeout=_TIMEOUT) as resp:
            if resp.status != 200:
                log.info("[family-safety] geo did not refresh its places: HTTP %s", resp.status)
    except Exception as e:
        log.info(f"[family-safety] geo did not refresh its places: {type(e).__name__}: {e}")


@router.put("/api/geo/places/{zone_id}")
async def put_place(request: Request, zone_id: str):
    """Mark a place important and pick who hears about it (empty: everyone).
    Admins only. ``zone_id`` is the place's entity id (``zone.home``, ``zone.school``)."""
    from services.gateway.main import _resolve_identity_from_request

    creds = await _resolve_identity_from_request(request)
    if not creds.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only an admin can change the family's places")
    try:
        body = await request.json()
    except Exception:
        body = None
    family = await notify.family()
    if not family:
        raise HTTPException(status_code=503, detail="Could not read the family list")
    payload = place_payload(body, family)
    viewer = {"viewer": str(creds.get("user") or "").strip().lower()}
    zones = (await _hub_places("GET", "/hub/zones", params=viewer)).get("zones") or []
    zone = next((z for z in zones if z.get("entity_id") == zone_id), None)
    if zone is None:
        raise HTTPException(status_code=404, detail="No such place")
    change = {"important": payload["important"], "notify": payload["notify"]}
    if "icon" in payload:
        change["pin"] = payload["icon"]
    saved = await _hub_places("PATCH", f"/hub/zones/{zone['id']}", params=viewer, json=change)
    await places_changed()
    return {"zone": zone_id, "important": saved.get("important"), "notify": saved.get("notify") or [],
            "icon": saved.get("pin") or ""}


# Place reminders ("remind me when I get home"): personal, so geo is always
# asked for the caller's own reminders; a body can never name someone else.

async def _geo_call(method: str, path: str, params: dict[str, Any] | None = None, json: Any = None) -> Any:
    """Call geo with the internal secret; turn its refusals into the same
    status the browser should see."""
    try:
        async with get_client().request(method, f"{GEO_SVC}{path}", params=params or {}, json=json,
                                         headers=_HEADERS, timeout=_TIMEOUT) as resp:
            answer = await resp.json(content_type=None)
            status = resp.status
    except Exception as e:
        log.warning(f"[family-safety] geo {method} {path}: {type(e).__name__}: {e}")
        raise HTTPException(status_code=502, detail="Could not reach the places service") from None
    if status != 200:
        detail = (answer or {}).get("detail") if isinstance(answer, dict) else None
        raise HTTPException(status_code=status if status in (404, 422, 503) else 502,
                            detail=str(detail or "The places service refused that"))
    return answer


async def _geo_answer(method: str, path: str, user: str, json: Any = None) -> Any:
    return await _geo_call(method, path, {"user": user}, json=json)


@router.get("/api/geo/place-reminders")
async def list_place_reminders(request: Request):
    """The caller's waiting place reminders."""
    return await _geo_answer("GET", "/place-reminders", await _caller(request))


@router.post("/api/geo/place-reminders")
async def add_place_reminder(request: Request):
    """Remind the caller when they arrive at or leave one of the family's
    places: ``{zone, on: arrive|leave, title, url?}``."""
    user = await _caller(request)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    payload = {k: body.get(k) for k in ("zone", "on", "title", "url")}
    return await _geo_answer("POST", "/place-reminders", user, json=payload)


@router.delete("/api/geo/place-reminders/{reminder_id}")
async def remove_place_reminder(request: Request, reminder_id: str):
    """Cancel one of the caller's place reminders (404 once it went off)."""
    return await _geo_answer("DELETE", f"/place-reminders/{reminder_id}", await _caller(request))


# Person watches ("tell me when Ava gets home"): the caller may only watch
# people they are allowed to see, so the person named in the body is all geo
# gets; the watcher is always the caller.

@router.get("/api/geo/person-watches")
async def list_person_watches(request: Request):
    """The caller's waiting person watches."""
    return await _geo_answer("GET", "/person-watches", await _caller(request))


@router.post("/api/geo/person-watches")
async def add_person_watch(request: Request):
    """Watch a person: ``{person, zone, on: arrive|leave|not_there_by, by?}``.
    ``by`` is a 24-hour ``HH:MM`` household time, required for not_there_by only."""
    user = await _caller(request)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    payload = {k: body.get(k) for k in ("person", "zone", "on", "by")}
    return await _geo_answer("POST", "/person-watches", user, json=payload)


@router.delete("/api/geo/person-watches/{watch_id}")
async def remove_person_watch(request: Request, watch_id: str):
    """Cancel one of the caller's person watches (404 once it went off)."""
    return await _geo_answer("DELETE", f"/person-watches/{watch_id}", await _caller(request))


# Saved places made from Wander: one shared family list plus each person's own.
# Whoever adds a place owns it; only the owner or an admin may change or remove
# one, and nobody (an admin included) sees someone else's private place. They
# are HomeHub zones: the gateway names the person (their Jarvis username) and
# HomeHub matches it to its own user. Arriving at or leaving an important place
# sends a family_safety notice.

#: The radius a saved place gets, and the range it is kept in (metres).
DEFAULT_RADIUS_M = 150.0
MIN_RADIUS_M = 50.0
MAX_RADIUS_M = 5000.0


def saved_place_payload(body: Any, family: list[str], *, creating: bool = False) -> dict[str, Any]:
    """The HomeHub fields for a place from Wander's ``{name, lat, lon, radius, scope, important, notify,
    icon}``. Only the keys sent are forwarded, so a change never blanks a field it did not mention."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    out: dict[str, Any] = {}
    if "name" in body or creating:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=422, detail="name is required")
        out["name"] = name.strip()[:80]
    for key, field, low, high in (("lat", "latitude", -90.0, 90.0), ("lon", "longitude", -180.0, 180.0)):
        if key in body or creating:
            value = body.get(key)
            if isinstance(value, bool) or not isinstance(value, int | float) or not low <= float(value) <= high:
                raise HTTPException(status_code=422, detail=f"{key} must be a number between {low:g} and {high:g}")
            out[field] = float(value)
    if "radius" in body or creating:
        value = body.get("radius")
        radius = float(value) if isinstance(value, int | float) and not isinstance(value, bool) else DEFAULT_RADIUS_M
        out["radius"] = min(max(radius, MIN_RADIUS_M), MAX_RADIUS_M)
    if "scope" in body or creating:
        scope = body.get("scope") or "user"
        if scope not in ("family", "user"):
            raise HTTPException(status_code=422, detail="scope must be 'family' or 'user'")
        out["visibility"] = "family" if scope == "family" else "private"
    if "icon" in body:
        out["pin"] = body["icon"] if isinstance(body["icon"], str) else ""
    if "important" in body:
        if not isinstance(body["important"], bool):
            raise HTTPException(status_code=422, detail="important must be true or false")
        out["important"] = body["important"]
    elif creating:
        out["important"] = False
    if "notify" in body:
        notify_list = body["notify"]
        if not isinstance(notify_list, list) or not all(isinstance(u, str) for u in notify_list):
            raise HTTPException(status_code=422, detail="notify must be a list of usernames")
        names = [u.strip().lower() for u in notify_list]
        unknown = sorted(set(names) - set(family))
        if unknown:
            raise HTTPException(status_code=422, detail=f"Not in the family: {', '.join(unknown)}")
        out["notify"] = list(dict.fromkeys(names))
    return out


def saved_place(zone: dict[str, Any]) -> dict[str, Any]:
    """A HomeHub zone in the shape Wander has always used for a saved place."""
    return {"id": zone.get("id"), "entity_id": zone.get("entity_id"), "name": zone.get("name"),
            "lat": zone.get("latitude"), "lon": zone.get("longitude"), "radius": zone.get("radius"),
            "scope": "user" if zone.get("visibility") == "private" else "family",
            "owner": zone.get("owner_name") or "", "important": bool(zone.get("important")),
            "notify": list(zone.get("notify") or []), "icon": zone.get("pin") or "",
            **({"created_at": zone["created_at"]} if zone.get("created_at") is not None else {})}


async def _viewer(request: Request) -> tuple[str, bool]:
    from services.gateway.main import _resolve_identity_from_request

    creds = await _resolve_identity_from_request(request)
    return str(creds.get("user") or "").strip().lower(), bool(creds.get("is_admin"))


async def _may_change_place(request: Request, place_id: str) -> str:
    """The caller's username once they may change this place: its owner, or an admin for any place they
    can see (someone else's private place is not there for them at all: 404)."""
    user, is_admin = await _viewer(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", place_id or "") or place_id == "home":
        raise HTTPException(status_code=404, detail="No such place")
    place = await _hub_places("GET", f"/hub/zones/{place_id}", params={"viewer": user})
    if not is_admin and str(place.get("owner_name") or "").lower() != user:
        raise HTTPException(status_code=403, detail="Only the person who added a place can change it")
    return user


async def _family_or_503() -> list[str]:
    family = await notify.family()
    if not family:
        raise HTTPException(status_code=503, detail="Could not read the family list")
    return family


@router.get("/api/geo/saved-places")
async def list_saved_places(request: Request):
    """The saved places the caller may see: the family's plus their own private ones."""
    user = await _caller(request)
    zones = (await _hub_places("GET", "/hub/zones", params={"viewer": user.strip().lower()})).get("zones") or []
    return {"places": [saved_place(z) for z in zones if z.get("source") != "home" and z.get("owner_name")]}


@router.post("/api/geo/saved-places")
async def add_saved_place(request: Request):
    """Add a place the caller owns:
    ``{name, lat, lon, radius?, scope?, important?, notify?, icon?}``."""
    user = (await _caller(request)).strip().lower()
    try:
        body = await request.json()
    except Exception:
        body = None
    payload = saved_place_payload(body, await _family_or_503(), creating=True)
    zone = await _hub_places("POST", "/hub/zones", params={"viewer": user}, json={**payload, "owner": user})
    await places_changed()
    return {"place": saved_place(zone)}


@router.put("/api/geo/saved-places/{place_id}")
async def update_saved_place(request: Request, place_id: str):
    """Change a saved place the caller added (or any they can see, as an admin)."""
    user = await _may_change_place(request, place_id)
    try:
        body = await request.json()
    except Exception:
        body = None
    payload = saved_place_payload(body, await _family_or_503())
    zone = await _hub_places("PATCH", f"/hub/zones/{place_id}", params={"viewer": user}, json=payload)
    await places_changed()
    return {"place": saved_place(zone)}


@router.delete("/api/geo/saved-places/{place_id}")
async def remove_saved_place(request: Request, place_id: str):
    """Remove a saved place the caller added (or any they can see, as an admin)."""
    user = await _may_change_place(request, place_id)
    await _hub_places("DELETE", f"/hub/zones/{place_id}", params={"viewer": user})
    await places_changed()
    return {"removed": place_id}


@router.get("/api/geo/visit-suggestions")
async def visit_suggestions(request: Request):
    """Spots the caller keeps spending time at, worth saving as a place."""
    return await _geo_call("GET", "/visit-suggestions", {"user": await _caller(request)})


@router.post("/api/geo/visit-suggestions/dismiss")
async def dismiss_visit_suggestion(request: Request):
    """Stop suggesting a spot: ``{lat, lon}``."""
    user = await _caller(request)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    payload = {k: body.get(k) for k in ("lat", "lon")}
    return await _geo_call("POST", "/visit-suggestions/dismiss", {"user": user}, json=payload)

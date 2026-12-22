"""Notification buttons the phone answers: the fixed ``PUSH_CALLBACKS`` list.

A notice's ``callback`` action (docs/PUSH.md) makes the phone call
``POST /api/push/action`` with ``{"callback", "params", "reply"?}`` and the
person's own API key. Only names registered here are accepted. A callback is

    async def handler(request: Request, params: dict, reply: str | None) -> dict | Response

and acts as the caller (``request`` carries their key), never as the service.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException, Request

from services.common.alarm import SNOOZE_DEFAULT_MINUTES

log = logging.getLogger("gateway.push_callbacks")

PushCallback = Callable[[Request, dict, str | None], Awaitable[Any]]
PUSH_CALLBACKS: dict[str, PushCallback] = {}


def push_callback(name: str):
    """Register ``handler`` under ``name``."""
    def register(handler: PushCallback) -> PushCallback:
        PUSH_CALLBACKS[name] = handler
        return handler
    return register


# Chat (chat_notify sends Reply on a new message)


@push_callback("chat_reply")
async def chat_reply(request: Request, params: dict, reply: str | None):
    """Inline reply: post the text into Talk conversation ``params.token`` as
    the person who typed it, through the same send as the chat page."""
    from services.gateway.main import _proxy_execution_with_identity

    token = str(params.get("token") or "").strip()
    text = (reply or "").strip()
    if not token or not text:
        raise HTTPException(status_code=422, detail="params.token and reply text are required")
    from services.gateway import private_chat

    # A private chat only takes messages encrypted on the device: an inline
    # reply would post readable text into it (chat_notify offers no Reply there).
    private_chat.guard_talk(token, "send", text)
    return await _proxy_execution_with_identity(
        request, "/execute/talk", {"action": "send", "token": token, "message": text}
    )


# Timers (execution handlers/timer.py notify_timer_done sends these buttons)

#: A snooze or an extra minute is a new timer with the same name, speakers,
#: sound, emoji and link (a snoozed note reminder still opens the note).
_AGAIN_FIELDS = (
    "title",
    "target_device",
    "target_devices",
    "emoji",
    "sound",
    "esphome_script",
    "flash_screen",
    "scope",
    "tts_enabled",
    "url",
    # The fired timer: if it rang on a voice satellite, the satellite stops it and shows the new one.
    "again_of",
    # Whose device the alarm was for: a snoozed parent alarm stays the child's.
    "target_user",
    # A rich alarm's content sequence, so the snooze resumes the full experience.
    "alarm_content",
    # The alarm's own snooze length, when it has one (else Execution uses the person's default).
    "snooze_minutes",
)


async def _execute_timer(request: Request, payload: dict) -> dict:
    """``/execute/timer`` as the caller, the same route the Communication page uses."""
    from services.gateway.main import _proxy_execution_with_identity

    resp = await _proxy_execution_with_identity(request, "/execute/timer", payload)
    try:
        return json.loads(resp.body)
    except ValueError:
        return {"status": "FAILURE", "message": "Execution gave no answer"}


async def _again(request: Request, params: dict, duration: str, occurrence: str | None = None) -> dict:
    kind = params.get("type") if params.get("type") in ("alarm", "reminder") else "timer"
    payload = {"action": "add", "type": kind, "duration_str": duration}
    payload.update({k: params[k] for k in _AGAIN_FIELDS if params.get(k) is not None and params.get(k) != ""})
    if occurrence:
        payload["occurrence"] = occurrence
    return await _execute_timer(request, payload)


def _stop_payload(action: str, id: str | None = None, device: str | None = None, occurrence: str | None = None) -> dict:
    """Build stop/snooze payload, only including occurrence when provided."""
    payload = {"action": action}
    if id:
        payload["id"] = id
    if device:
        payload["target_device"] = device
    if occurrence:
        payload["occurrence"] = occurrence
    return payload


@push_callback("timer_stop")
async def timer_stop(request: Request, params: dict, reply: str | None) -> dict:
    """Stop ringing. Always call "stop" with id and occurrence. Execution decides:
    - recurring alarm: keep scheduled, silence this occurrence
    - one-off alarm: remove it
    Notices already on phones (id, no occurrence) keep working and must not
    delete a recurring alarm either.
    """
    occurrence = params.get("occurrence")
    if params.get("device"):
        return await _execute_timer(
            request,
            _stop_payload("stop", params.get("id"), params.get("device"), occurrence),
        )
    # Always call stop with id and occurrence. Execution decides delete vs keep.
    return await _execute_timer(
        request,
        _stop_payload("stop", params.get("id"), occurrence=occurrence),
    )


@push_callback("timer_snooze")
async def timer_snooze(request: Request, params: dict, reply: str | None) -> dict:
    """Snooze for the person's configured duration.

    The notice names the length it will use (``snooze_minutes``: the alarm's own
    override or the person's default from Identity, resolved when the alarm rang),
    so the button and the countdown agree. Without it (an older notice) fall back
    to the product default (9 minutes) - the same default used by Execution.

    The phone may send its own ``snooze_minutes`` (1-120) which overrides the
    notice's value. A repeated snooze for the same occurrence (a queued retry)
    is idempotent and must not create two timers.
    """
    occurrence = params.get("occurrence")
    minutes = params.get("snooze_minutes")
    if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and 1 <= minutes <= 120:
        return await _again(request, params, f"{int(round(minutes))}m", occurrence)  # noqa: RUF046 (round() is a float)
    return await _again(request, params, f"{SNOOZE_DEFAULT_MINUTES}m", occurrence)


@push_callback("timer_add_minute")
async def timer_add_minute(request: Request, params: dict, reply: str | None) -> dict:
    occurrence = params.get("occurrence")
    return await _again(request, params, "1m", occurrence)


# Home (the device hub's notify.mobile_app_* sends these when a phone has no companion app push channel)

#: Home Assistant's event for a tapped notification button; automations and blueprints
#: (confirmable_notification) wait for it with the action id they sent.
HOME_ACTION_EVENT = "mobile_app_notification_action"
_HOME_ACTION_MAX = 255


@push_callback("home_notification_action")
async def home_notification_action(request: Request, params: dict, reply: str | None) -> dict:
    """Fire ``mobile_app_notification_action`` in the device hub with the button's action id, the
    notice's tag and, for a reply button, ``reply_text``, as the companion app does in Home
    Assistant. ``params`` is ``{"action", "tag"?, "exp", "sig"}`` (services/homehub/drivers/mobile_app.py).

    The event can answer an automation (a lock's confirmation), so only the person the hub sent the
    notice to may press its buttons, and only the buttons it carried: the hub signs each one for its
    recipient (services/common/home_action_sign.py). Anything else is a 403.
    """
    import logging

    from services.common import home_action_sign
    from services.gateway.phone_routes import _hub
    from services.gateway.push_routes import _caller

    action = params.get("action")
    if not isinstance(action, str) or not action.strip() or len(action) > _HOME_ACTION_MAX:
        raise HTTPException(status_code=422, detail="params.action is required")
    data: dict[str, Any] = {"action": action}
    tag = params.get("tag")
    if tag is not None:
        if not isinstance(tag, str) or len(tag) > _HOME_ACTION_MAX:
            raise HTTPException(status_code=422, detail="params.tag must be text")
        data["tag"] = tag
    user = (await _caller(request))["user"]
    refused = home_action_sign.verify(user, params)
    if refused:
        logging.getLogger("gateway.push_callbacks").warning(
            "home_notification_action %r from %s refused: %s", action, user, refused)
        raise HTTPException(status_code=403, detail=f"This notification button cannot be used: {refused}")
    if reply is not None:
        data["reply_text"] = reply
    status, _body = await _hub("POST", f"/api/events/{HOME_ACTION_EVENT}", json=data)
    if status != 200:
        raise HTTPException(status_code=502, detail="The device hub did not take the answer")
    return {"status": "SUCCESS", "message": "Sent."}


# Weather reminders (execution sends an Acknowledge button on a rule that asks)


@push_callback("weather_ack")
async def weather_ack(request: Request, params: dict, reply: str | None) -> dict:
    """Acknowledge weather reminder ``params.rule`` (episode ``params.episode``).

    Stops the "did you handle it?" follow-up once everyone notified has
    acknowledged. Acts as the caller, never as the household.
    """
    from services.gateway.push_routes import _caller
    from services.gateway.weather_routes import _call

    rule = str(params.get("rule") or "").strip()
    if not rule:
        raise HTTPException(status_code=422, detail="params.rule is required")
    try:
        episode = int(params.get("episode") or 0)
    except (TypeError, ValueError):
        episode = 0
    user = (await _caller(request))["user"]
    return await _call("POST", "/ack", json={"rule": rule[:80], "episode": episode, "user": user})


# Raven (notices.mission_needs_approval sends these buttons)


async def _raven_creds(request: Request) -> dict:
    from services.gateway.main import _resolve_identity_from_request

    return await _resolve_identity_from_request(request)


@push_callback("raven_approve")
async def raven_approve(request: Request, params: dict, reply: str | None) -> dict:
    """Run a mission waiting in Raven Ops (admins only, as Execute there)."""
    from services.gateway import raven_approval

    return await raven_approval.approve(await _raven_creds(request), params)


@push_callback("raven_reject")
async def raven_reject(request: Request, params: dict, reply: str | None) -> dict:
    """Drop a mission waiting in Raven Ops (admins only, as Delete there)."""
    from services.gateway import raven_approval

    return await raven_approval.reject(await _raven_creds(request), params)


# Family guard (the phone's "... is blocked" notice: Ask a parent)


@push_callback("guard_ask")
async def guard_ask(request: Request, params: dict, reply: str | None) -> dict:
    """A child asks a parent first from a notification, through the same path
    as ``POST /api/guard/requests``: ``params`` is ``{"kind", "target"}``."""
    from services.gateway.main import ask_a_parent

    status, body = await ask_a_parent(request, {"kind": params.get("kind"), "target": params.get("target")})
    if status != 200:
        raise HTTPException(status_code=status, detail=body.get("detail") or "Could not ask")
    return body


@push_callback("guard_decide")
async def guard_decide(request: Request, params: dict, reply: str | None) -> dict:
    """A parent taps Approve / Disapprove on a child's request, through the
    same path as ``POST /api/guard/requests/{id}``, as the caller: ``params``
    is ``{"id", "approve"}``. A parent who is not this child's parent gets
    identity's own refusal."""
    from services.gateway.main import decide_guard_request

    try:
        request_id = int(params.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="params.id is required") from None
    status, body = await decide_guard_request(request, request_id, {"approve": bool(params.get("approve"))})
    if status != 200:
        raise HTTPException(status_code=status, detail=body.get("detail") or "Could not answer")
    return body


@push_callback("guard_unlock_decide")
async def guard_unlock_decide(request: Request, params: dict, reply: str | None) -> dict:
    """A parent taps Approve (for the minutes asked) or Deny on a locked
    device's unlock request, through the same path as
    ``POST /api/guard/unlock-requests/{id}``, as the caller: ``params`` is
    ``{"id", "approve", "minutes"?}``. Identity refuses anyone who is not
    this child's parent, and any device key."""
    from services.gateway.main import decide_unlock_request

    try:
        request_id = int(params.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="params.id is required") from None
    approve = params.get("approve")
    if not isinstance(approve, bool):
        raise HTTPException(status_code=422, detail="params.approve must be true or false")
    payload: dict = {"approve": approve}
    if approve and params.get("minutes") is not None:
        payload["minutes"] = params.get("minutes")
    status, body = await decide_unlock_request(request, request_id, payload)
    if status != 200:
        raise HTTPException(status_code=status, detail=body.get("detail") or "Could not answer")
    return body


@push_callback("more_time_decide")
async def more_time_decide(request: Request, params: dict, reply: str | None) -> dict:
    """A parent taps Approve / Disapprove on a request for more screen time,
    through the same path as ``POST /api/screen-time/requests/{id}``, as the
    caller: ``params`` is ``{"id", "grant"}`` (the notification's one-tap
    Approve gives the full amount asked) with an optional ``minutes`` to give a
    different amount. Identity checks that the caller may answer, and the
    amount (5 to 240)."""
    from services.gateway.main import decide_more_time

    try:
        request_id = int(params.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="params.id is required") from None
    payload: dict = {"grant": bool(params.get("grant"))}
    if "minutes" in params:
        payload["minutes"] = params["minutes"]
    status, body = await decide_more_time(request, request_id, payload)
    if status != 200:
        raise HTTPException(status_code=status, detail=body.get("detail") or "Could not answer")
    return body


@push_callback("chore_check_decide")
async def chore_check_decide(request: Request, params: dict, reply: str | None) -> dict:
    """A parent taps "Done right" / "Redo it" on a ticked-off chore, through the
    same path as ``POST /api/screen-time/chore-checks/{id}``, as the caller:
    ``params`` is ``{"id", "approve"}``. Identity checks that the caller may answer."""
    from services.gateway.main import decide_chore_check

    try:
        check_id = int(params.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="params.id is required") from None
    status, body = await decide_chore_check(request, check_id, {"approve": bool(params.get("approve"))})
    if status != 200:
        raise HTTPException(status_code=status, detail=body.get("detail") or "Could not answer")
    return body


@push_callback("game_night_rsvp")
async def game_night_rsvp(request: Request, params: dict, reply: str | None) -> dict:
    """A family member taps Join / Can't make it on a game-night notice, through
    the same path as the game's own buttons (as the caller, never spoofable):
    ``params`` is ``{"id", "response"}`` (``response`` is ``join`` or ``decline``).
    Acts as the invitee's own answer on the night it was sent for."""
    night_id = str(params.get("id") or "").strip()
    response = str(params.get("response") or "").strip().lower()
    if not night_id or response not in ("join", "decline"):
        raise HTTPException(status_code=422, detail="params.id and params.response (join or decline) are required")
    from services.gateway.main import _proxy_execution_with_identity

    resp = await _proxy_execution_with_identity(
        request, "/execute/game_nights", {"action": "rsvp", "night_id": night_id, "rsvp": response}
    )
    try:
        return json.loads(resp.body)
    except ValueError:
        return {"status": "FAILURE", "message": "Execution gave no answer"}


@push_callback("household_meeting_rsvp")
async def household_meeting_rsvp(request: Request, params: dict, reply: str | None) -> dict:
    """A family member taps Join / Can't make it on a household-meeting notice,
    as the authenticated caller (never spoofable)."""
    meeting_id = str(params.get("id") or "").strip()
    response = str(params.get("response") or "").strip().lower()
    if not meeting_id or response not in ("join", "decline"):
        raise HTTPException(status_code=422, detail="params.id and params.response (join or decline) are required")
    from services.gateway.main import _proxy_execution_with_identity

    resp = await _proxy_execution_with_identity(
        request, "/execute/household_meetings", {"action": "rsvp", "meeting_id": meeting_id, "rsvp": response}
    )
    try:
        return json.loads(resp.body)
    except ValueError:
        return {"status": "FAILURE", "message": "Execution gave no answer"}


# --------------------------------------------------------------------------- Garden push callbacks (Phase 2)
#
# The morning digest surfaces garden_done / garden_snooze inline buttons.  A tap
# calls these handlers as the person who tapped (never spoofable), proxying to
# the Garden service with their resolved identity headers.

async def _garden_proxy(
    request: Request,
    method: str,
    path: str,
    *,
    params: dict | None = None,
    json: dict | None = None,
) -> dict:
    """Proxy a Garden service call as the already-authenticated caller.

    Reuses ``garden_routes._verified_headers`` (resolves identity from Bearer
    token only, never spoofable client headers) and ``garden_routes._call``
    (passes through all status codes).
    """
    from services.gateway import garden_routes

    headers = await garden_routes._verified_headers(request)
    response = await garden_routes._call(method, path, params=params, json=json, headers=headers)
    # Decode here: the callers below build their own JSON answer, and a Starlette
    # ``Response`` inside it is not serializable -- every digest tap used to 500
    # with "Object of type Response is not JSON serializable".
    body = garden_routes._decode(response)
    status = int(getattr(response, "status_code", 200) or 200)
    if status >= 400:
        detail = body.get("detail") if isinstance(body, dict) else None
        raise HTTPException(status_code=status, detail=detail or "The garden service refused that")
    return body if isinstance(body, dict) else {"result": body}


def garden_seg(value: Any) -> str:
    """A client-supplied plant id as one encoded path segment (400 when unusable)."""
    from services.gateway import garden_routes

    return garden_routes.seg(value)


async def _garden_each(request: Request, plant_ids: Any, make: Callable[[str], tuple[str, dict]]) -> dict:
    """Run one Garden call per plant and say, per plant, what happened.

    A digest button for several plants must not answer "done" when some of them
    failed: every failure carries its status and the Garden's reason, and the
    totals say how many went through.
    """
    if not isinstance(plant_ids, list) or not all(isinstance(pid, str) for pid in plant_ids):
        raise HTTPException(status_code=422, detail="params.plant_ids must be a list of plant ids")
    results: list[dict] = []
    for pid in plant_ids:
        try:
            path, kwargs = make(pid)
            body = await _garden_proxy(request, "POST", path, **kwargs)
            results.append({"plant_id": pid, "ok": True, **body})
        except HTTPException as exc:
            results.append({"plant_id": pid, "ok": False, "status": exc.status_code, "error": exc.detail})
    failed = [row for row in results if not row["ok"]]
    if failed:
        log.warning("[Garden] digest button: %d of %d plants failed: %s", len(failed), len(results), failed)
    return {"results": results, "done": len(results) - len(failed), "failed": len(failed)}


@push_callback("garden_done")
async def garden_done(request: Request, params: dict, reply: str | None) -> dict:
    """Inline "Watered" button from the morning digest: log care as the tapper.

    ``params`` is ``{"plant_id", "action"}`` or ``{"plant_ids": [...], "action": "..."}``.
    """
    plant_id = params.get("plant_id")
    plant_ids = params.get("plant_ids")
    action = params.get("action", "water")
    body = {"action": action, "source": "push_action"}
    if plant_ids:
        return await _garden_each(request, plant_ids, lambda pid: (f"/plants/{garden_seg(pid)}/care", {"json": body}))
    if not plant_id:
        raise HTTPException(status_code=422, detail="params.plant_id or params.plant_ids is required")
    return await _garden_proxy(request, "POST", f"/plants/{garden_seg(plant_id)}/care", json=body)


@push_callback("garden_snooze")
async def garden_snooze(request: Request, params: dict, reply: str | None) -> dict:
    """Inline "Still damp (+2d)" button from the morning digest: snooze as the tapper.

    ``params`` is ``{"plant_id", "postpone_days"?}`` or
    ``{"plant_ids": [...], "postpone_days"?}``.
    """
    plant_id = params.get("plant_id")
    plant_ids = params.get("plant_ids")
    query = {"still_damp": "true", "postpone_days": str(params.get("postpone_days", 2))}
    if plant_ids:
        return await _garden_each(
            request, plant_ids, lambda pid: (f"/plants/{garden_seg(pid)}/snooze", {"params": query})
        )
    if not plant_id:
        raise HTTPException(status_code=422, detail="params.plant_id or params.plant_ids is required")
    return await _garden_proxy(request, "POST", f"/plants/{garden_seg(plant_id)}/snooze", params=query)


# Voice teaching (gateway _ask_to_approve sends these buttons)


@push_callback("voice_pending_decide")
async def voice_pending_decide(request: Request, params: dict, reply: str | None) -> dict:
    """The owner of a voice satellite taps "It was me" / "Not me" on sentences
    taught there as their voice: ``params`` is ``{"id", "approve"}``. Calls
    identity as the caller, so only the person they were taught for can
    approve them (anyone else gets identity's 404)."""
    from services.gateway.main import _identity_as_caller

    pending_id = str(params.get("id") or "").strip()
    if not pending_id:
        raise HTTPException(status_code=422, detail="params.id is required")
    method = "POST" if params.get("approve") is True else "DELETE"
    status, body = await _identity_as_caller(request, method, f"/api/users/me/voice/pending/{pending_id}")
    if status != 200:
        detail = body.get("detail") if isinstance(body, dict) else None
        raise HTTPException(status_code=status, detail=detail or "Could not answer")
    return body

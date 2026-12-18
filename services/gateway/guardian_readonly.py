"""Strictly read-only Guardian screen-time & Jarvis service-health lookups.

Designed for Family group chat (@Jarvis) and regular Jarvis chat/voice so family
members can ask:
  - "Why does my phone say downtime right now?"
  - "How much screen time do I have left / when is bedtime?"
  - "Is Jarvis having any service issues right now?"

Security & privacy invariants:
  - Strictly READ-ONLY: zero unlock, pause, bonus, or rule-mutation paths exist.
  - Enforces Identity's exact permission boundary: a member may read their own
    Guardian rules/status; only a parent/admin may read another member's.
  - Never returns offline unlock codes, device keys, SMS/call contents, or
    Guardian concerns/photos.
  - Always pairs Guardian status with live Jarvis service health (especially
    ``telemetry``): if ``telemetry`` is down, phones cannot refresh their status
    and can stay stuck on an earlier cached downtime/bedtime lock.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp

from services.common.screen_time import evaluate as evaluate_screen_time
from services.gateway import admin_alerts, readiness
from services.gateway.config import (
    CONTROL_PLANE_URL,
    IDENTITY_SVC,
    INTERNAL_SECRET,
    TELEMETRY_SVC,
)

log = logging.getLogger("gateway.guardian_readonly")

_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=4.0)
_ALERT_COOLDOWN_S = 1800.0
_last_alert_ts: dict[str, float] = {}

#: Human-readable impact map when a backend service is degraded or unreachable.
_SERVICE_IMPACTS: dict[str, str] = {
    "telemetry": "Guardian screen-time refreshes, usage uploads, and Jarvis notifications (phones can stay stuck on an earlier downtime/bedtime lock until telemetry is back)",
    "identity": "sign-in, family profiles, and Guardian rules",
    "homehub": "smart-home lights, locks, thermostats, and sensors",
    "execution": "web search, calendar, notes, and Nextcloud Talk actions",
    "rag": "library search and memory lookup",
    "storage": "file access and uploads",
    "automation": "scheduled routines and automations",
    "bible": "scripture study and Bible lookups",
    "geo": "location sharing and travel ETA",
    "health": "health tracking and step counts",
    "garden": "garden care and reminders",
    "workspace_runtime": "Workspace IDE and code tools",
    "esphome": "ESPHome devices and voice satellites",
}


def _household_now() -> datetime:
    tz_name = os.environ.get("HOUSEHOLD_TIMEZONE") or os.environ.get("TZ") or "America/Phoenix"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.now(tz)


def _internal_headers() -> dict[str, str]:
    return {"X-Internal-Secret": INTERNAL_SECRET} if INTERNAL_SECRET else {}


async def _fetch_service_health(client: aiohttp.ClientSession) -> tuple[dict[str, str], list[str]]:
    """Probe live Jarvis service health via control_plane + readiness."""
    try:
        statuses, _details, _inv = await readiness.collect(
            client,
            CONTROL_PLANE_URL or "",
            INTERNAL_SECRET or "",
            skip={"gateway", "redis"},
        )
    except Exception as exc:
        log.warning("[guardian_readonly] readiness probe failed: %s", exc)
        return {}, []
    down = sorted(name for name, st in statuses.items() if str(st).upper() != "OK")
    return statuses, down


async def _maybe_notify_admins_degraded(
    client: aiohttp.ClientSession,
    down_services: list[str],
    context_note: str,
) -> bool:
    """Best-effort, rate-limited alert to @admins when a family query hits a down service."""
    if not down_services:
        return False
    key = ",".join(sorted(down_services))
    now_mono = time.monotonic()
    # `None` means "never alerted", not "alerted at monotonic 0" (same trap as
    # logging_utils.warn_periodically): with a 0.0 sentinel a freshly booted
    # host -- a CI runner, a just-restarted box -- looked like it had already
    # alerted, so the first real outage alert was suppressed until the machine
    # had been up for the whole cooldown.
    last = _last_alert_ts.get(key)
    if last is not None and now_mono - last < _ALERT_COOLDOWN_S:
        return False
    _last_alert_ts[key] = now_mono
    label = ", ".join(s.replace("_", " ") for s in down_services)
    try:
        return await admin_alerts.notify_admins(
            client,
            {
                "title": f"Service issue noticed: {label}",
                "body": f"{context_note} Affected service(s): {label}.",
                "priority": 4,
                "tag": f"admin:chat-detected:{down_services[0]}",
            },
        )
    except Exception as exc:
        log.warning("[guardian_readonly] admin alert failed: %s", exc)
        return False


async def _fetch_readonly_rules(
    client: aiohttp.ClientSession,
    *,
    requester: str,
    subject: str,
    day: str,
) -> tuple[int, dict[str, Any]]:
    url = f"{IDENTITY_SVC}/api/internal/screen-time/readonly"
    params = {"requester": requester, "subject": subject, "day": day}
    try:
        async with client.get(url, params=params, headers=_internal_headers(), timeout=_HTTP_TIMEOUT) as resp:
            try:
                body = await resp.json()
            except Exception:
                body = {"detail": await resp.text()}
            return resp.status, body if isinstance(body, dict) else {}
    except Exception as exc:
        return 503, {"detail": f"Identity service unreachable: {type(exc).__name__}"}


async def _fetch_telemetry_usage(
    client: aiohttp.ClientSession,
    username: str,
) -> tuple[bool, list[dict[str, Any]], str]:
    url = f"{TELEMETRY_SVC}/api/telemetry/usage/{quote(username, safe='')}"
    try:
        async with client.get(url, params={"days": 7}, headers=_internal_headers(), timeout=_HTTP_TIMEOUT) as resp:
            if resp.status != 200:
                return False, [], f"HTTP {resp.status}"
            data = await resp.json()
            days = data.get("days") if isinstance(data, dict) else None
            if not isinstance(days, list):
                days = data.get("usage") if isinstance(data, dict) and isinstance(data.get("usage"), list) else []
            return True, days, ""
    except Exception as exc:
        return False, [], f"{type(exc).__name__}: {exc}"


async def _fetch_telemetry_device_health(
    client: aiohttp.ClientSession,
    username: str,
) -> list[str]:
    """Return short, privacy-safe device sync warnings (no keys/SMS/call content)."""
    url = f"{TELEMETRY_SVC}/api/telemetry/device_health/{quote(username, safe='')}"
    try:
        async with client.get(url, headers=_internal_headers(), timeout=_HTTP_TIMEOUT) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
    except Exception:
        return []
    notes: list[str] = []
    for dev in (data.get("devices") or [])[:4]:
        if not isinstance(dev, dict):
            continue
        name = str(dev.get("device_name") or "device")
        collectors = dev.get("collectors") if isinstance(dev.get("collectors"), dict) else {}
        usage_col = collectors.get("usage") if isinstance(collectors.get("usage"), dict) else {}
        if usage_col and usage_col.get("ok") is False:
            msg = str(usage_col.get("message") or usage_col.get("outcome") or "sync failed").strip()
            notes.append(f"{name}: usage sync issue ({msg})")
    return notes


def _format_window(start: Any, end: Any) -> str | None:
    s = str(start or "").strip()
    e = str(end or "").strip()
    if s and e:
        return f"{s}-{e}"
    return None


async def guardian_status(
    payload: dict[str, Any],
    *,
    requester: str,
    fallback_user: str = "",
) -> str:
    """Strictly read-only Guardian downtime/bedtime/screen-time + service-health check."""
    who_asks = (requester or fallback_user or "").strip()
    target = str(
        payload.get("member")
        or payload.get("username")
        or payload.get("user")
        or payload.get("person")
        or who_asks
    ).strip()

    if not who_asks:
        return (
            "I couldn't tell who is asking, so I can't look up Guardian settings right now. "
            "(Guardian lookups are strictly read-only and limited to your own account unless you are an admin.)"
        )

    now = _household_now()
    day = now.date().isoformat()

    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as client:
        rules_task = _fetch_readonly_rules(client, requester=who_asks, subject=target, day=day)
        health_task = _fetch_service_health(client)
        (rules_code, rules_body), (_statuses, down_services) = await asyncio.gather(rules_task, health_task)

        if rules_code == 403:
            return (
                f"I can't check {target}'s Guardian settings for {who_asks}: "
                "read-only Guardian checks are limited to your own account unless an admin asks."
            )
        if rules_code == 404:
            return f"I couldn't find a family member named '{target}' in Jarvis Identity."
        if rules_code != 200:
            detail = rules_body.get("detail") or f"HTTP {rules_code}"
            down_note = f" Down/degraded services: {', '.join(down_services)}." if down_services else ""
            await _maybe_notify_admins_degraded(
                client,
                down_services or ["identity"],
                f"{who_asks} asked about Guardian status for {target}, but Identity returned an error.",
            )
            return (
                f"I couldn't read Guardian rules right now ({detail}).{down_note} "
                "When Jarvis services are having trouble, a phone may stay stuck on an earlier downtime/bedtime lock "
                "until services recover. I've flagged this for the household admins."
            )

        canonical_user = str(rules_body.get("username") or target)
        display_name = str(rules_body.get("display_name") or canonical_user)
        rules = rules_body.get("rules") if isinstance(rules_body.get("rules"), dict) else {}

        usage_ok, usage_days, usage_err = await _fetch_telemetry_usage(client, canonical_user)
        device_notes = await _fetch_telemetry_device_health(client, canonical_user) if usage_ok else []

        today = next((d for d in usage_days if isinstance(d, dict) and d.get("day") == day), {})
        used_ms = int(today.get("millis") or 0)
        apps_ms = {
            str(a.get("package")): int(a.get("millis") or 0)
            for a in (today.get("apps") or [])
            if isinstance(a, dict) and a.get("package")
        }
        granted_until = None
        if rules_body.get("granted_until"):
            try:
                granted_until = datetime.fromisoformat(str(rules_body["granted_until"])).astimezone(now.tzinfo)
            except ValueError:
                granted_until = None

        state = evaluate_screen_time(
            rules,
            used_ms,
            int(rules_body.get("bonus_min") or 0),
            now,
            apps_ms,
            granted_until,
        )

        telemetry_down = (not usage_ok) or ("telemetry" in down_services)
        effective_down = sorted(set(down_services) | ({"telemetry"} if not usage_ok else set()))
        if effective_down:
            await _maybe_notify_admins_degraded(
                client,
                effective_down,
                f"{who_asks} asked about {display_name}'s Guardian/downtime status while services were degraded.",
            )

    lines: list[str] = [
        f"Guardian Read-Only Status for {display_name} (as of {now.strftime('%a %I:%M %p %Z')}):",
    ]
    if state.get("locked"):
        reason = state.get("reason") or "active rule"
        until = state.get("until")
        lines.append(f"- Current Guardian lock: LOCKED (reason: {reason}" + (f", until {until}" if until else "") + ").")
    else:
        lines.append("- Current Guardian lock: UNLOCKED (no active bedtime, school, pause, or daily-limit lock right now).")

    bedtime = _format_window(rules.get("bedtime_start"), rules.get("bedtime_end"))
    if bedtime:
        lines.append(f"- Bedtime / overnight downtime schedule: {bedtime} (active now: {'yes' if state.get('bedtime_active') else 'no'}).")
    school = _format_window(rules.get("school_start"), rules.get("school_end"))
    if school:
        lines.append(f"- School-hours schedule: {school} (active now: {'yes' if state.get('school_active') else 'no'}).")
    if rules.get("paused") or state.get("paused"):
        lines.append("- Parent manual pause: ACTIVE.")
    if state.get("limit_min") is not None:
        lines.append(
            f"- Daily screen-time limit: {state['limit_min']} min "
            f"(used: {state.get('used_min', 0)} min, bonus: {state.get('bonus_min', 0)} min, "
            f"remaining: {state.get('remaining_min')} min)."
        )
    elif usage_ok:
        lines.append(f"- Daily screen-time limit: none set (recorded use today: {state.get('used_min', 0)} min).")
    if state.get("next_lock_at"):
        lines.append(f"- Next scheduled lock: {state['next_lock_at']} ({state.get('next_lock_reason') or 'scheduled'}).")

    if device_notes:
        lines.append("- Recent device sync notes: " + "; ".join(device_notes) + ".")

    if telemetry_down:
        err_part = f" ({usage_err})" if usage_err else ""
        lines.append(
            f"- SERVICE ISSUE DETECTED: Jarvis telemetry is currently unreachable/down{err_part}. "
            "Phones rely on telemetry to refresh Guardian status; while it is down, a phone can stay stuck showing "
            "an earlier cached downtime/bedtime lock even after the schedule ended. Household admins have been alerted."
        )
    elif effective_down:
        lines.append(
            f"- Other degraded Jarvis services right now: {', '.join(effective_down)} "
            "(Guardian telemetry itself is up)."
        )
    elif not state.get("locked"):
        lines.append(
            "- Jarvis services health: Guardian & telemetry are healthy right now. "
            "If the phone still displays 'Downtime' or a stale lock, it may need a moment to poll again, "
            "or another parental control (like Google Family Link) may be showing its own Downtime screen."
        )

    lines.append(
        "- Note: Jarvis has strictly READ-ONLY access to Guardian and cannot unlock phones, grant extra minutes, "
        "or change rules. Only a parent can do that."
    )
    return "\n".join(lines)


async def jarvis_health(payload: dict[str, Any] | None = None, *, requester: str = "") -> str:
    """Strictly read-only summary of Jarvis backend service health and household impact."""
    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as client:
        statuses, down_services = await _fetch_service_health(client)
        if not statuses:
            return (
                "I couldn't reach Jarvis's Control Plane right now to check all services. "
                "Some Jarvis features may be temporarily degraded."
            )
        if down_services:
            await _maybe_notify_admins_degraded(
                client,
                down_services,
                f"{requester or 'A family member'} asked about Jarvis service health.",
            )

    total = len(statuses)
    healthy = total - len(down_services)
    if not down_services:
        return f"All {total} Jarvis services are currently healthy and online."

    lines = [f"Jarvis Service Health: {healthy}/{total} services OK; {len(down_services)} currently down or degraded:"]
    for svc in down_services:
        impact = _SERVICE_IMPACTS.get(svc, "related Jarvis features")
        lines.append(f"- {svc} ({statuses.get(svc, 'ERROR')}): affects {impact}.")
    lines.append("Household admins have been notified (rate-limited).")
    return "\n".join(lines)

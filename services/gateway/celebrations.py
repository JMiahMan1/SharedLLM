"""Household celebration cards (seasonal + calendar + announce + decoration scenes).

Extends the Beloved special-day / birthday-anniversary concept to a household-wide
celebration card that the gateway can surface and act on. Beloved special days are
end-to-end encrypted (the server cannot read names/dates), so household cards are
built from server-readable sources:

* configured seasonal/household celebrations (data/celebrations.json, or a local
  override file), and
* calendar events whose title matches celebration keywords.

A card bundles what the UI/gateway needs in one place: the occasion, when it is,
an announcement message (for TTS/announce), decoration scene actions (Home
Assistant scene/service calls), and a calendar event suggestion.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("gateway.celebrations")

router = APIRouter(prefix="/api/celebrations")

_CATALOG_PATH = Path(__file__).with_name("data") / "celebrations.json"
# Optional local override (not committed) for household-specific entries.
_OVERRIDE_ENV = "CELEBRATIONS_CONFIG_PATH"

KINDS = ("birthday", "anniversary", "seasonal", "holiday", "custom")
DEFAULT_DAYS_AHEAD = 30
MAX_DAYS_AHEAD = 366

# Kind-specific prompt templates. {name} and {occasion} are filled when known.
PROMPTS = {
    "birthday": "Celebrate {name}'s birthday with a warm, family-friendly message.",
    "anniversary": "Celebrate {name}'s anniversary with a kind, heartfelt message.",
    "seasonal": "Share a warm seasonal greeting for {name}.",
    "holiday": "Share a warm holiday greeting for {name}.",
    "custom": "Celebrate {name} with a warm household message.",
}
ANNOUNCEMENTS = {
    "birthday": "Happy Birthday{name_suffix}! Wishing you a wonderful day.",
    "anniversary": "Happy Anniversary{name_suffix}! Wishing you a beautiful day together.",
    "seasonal": "Happy {name}! Wishing the whole household a joyful day.",
    "holiday": "Happy {name}! Wishing the whole household a joyful day.",
    "custom": "Celebrating {name}! Wishing the whole household a joyful day.",
}

_CALENDAR_KEYWORDS = {
    "birthday": ["birthday", "bday", "born"],
    "anniversary": ["anniversary", "wedding anniversary"],
    "seasonal": ["christmas", "easter", "thanksgiving", "new year", "valentine", "halloween"],
    "holiday": ["holiday"],
}


def _data_path() -> Path:
    override = (os.getenv(_OVERRIDE_ENV) or "").strip()
    if override:
        return Path(override)
    return _CATALOG_PATH


def _load_json(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"Celebrations config not found: {path}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Celebrations config is not valid JSON ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Celebrations config must be a JSON object: {path}")
    return data


def _clean_text(value: Any, field: str, *, max_len: int = 240, required: bool = False) -> str:
    if value is None:
        if required:
            raise ValueError(f"{field} is required")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    text = " ".join(value.strip().split())
    if required and not text:
        raise ValueError(f"{field} is required")
    if len(text) > max_len:
        raise ValueError(f"{field} is too long (max {max_len})")
    return text


def _clean_id(value: Any, field: str) -> str:
    text = _clean_text(value, field, max_len=80, required=True)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", text):
        raise ValueError(f"{field} must use lowercase letters, numbers, '-' or '_'")
    return text


def _clean_kind(value: Any) -> str:
    kind = _clean_text(value, "kind", max_len=32, required=True).lower()
    if kind not in KINDS:
        raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
    return kind


def _clean_month_day(month: Any, day: Any, *, required: bool) -> tuple[int | None, int | None]:
    if month is None and day is None:
        if required:
            raise ValueError("month and day are required")
        return None, None
    if not isinstance(month, int) or isinstance(month, bool) or not (1 <= month <= 12):
        raise ValueError("month must be an integer from 1 to 12")
    if day is None:
        if required:
            raise ValueError("day is required when month is set")
        return month, None
    if not isinstance(day, int) or isinstance(day, bool) or not (1 <= day <= 31):
        raise ValueError("day must be an integer from 1 to 31")
    # Validate the date using a leap year so Feb 29 is allowed.
    try:
        date(2024, month, day)
    except ValueError as exc:
        raise ValueError(f"month/day is not a valid calendar date: {month}-{day}") from exc
    return month, day


def _clean_keywords(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("calendar_keywords must be a list of strings")
    out: list[str] = []
    for item in value:
        text = _clean_text(item, "calendar_keywords item", max_len=60)
        if text:
            out.append(text.lower())
    return out


def _clean_decoration_scenes(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("decoration_scenes must be a list")
    scenes: list[dict[str, Any]] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"decoration_scenes[{i}] must be an object")
        domain = _clean_text(item.get("domain"), f"decoration_scenes[{i}].domain", max_len=60, required=True).lower()
        service = _clean_text(item.get("service"), f"decoration_scenes[{i}].service", max_len=60, required=True).lower()
        service_data = item.get("service_data") or item.get("data") or {}
        if not isinstance(service_data, dict):
            raise ValueError(f"decoration_scenes[{i}].service_data must be an object")
        # Ensure JSON-serializable primitive values only (no secrets, no callables).
        json.loads(json.dumps(service_data))
        entity_id = _clean_text(
            item.get("entity_id") or service_data.get("entity_id"), f"decoration_scenes[{i}].entity_id", max_len=255, required=True,
        )
        entry: dict[str, Any] = {"domain": domain, "service": service, "entity_id": entity_id, "service_data": service_data}
        name = _clean_text(item.get("name"), f"decoration_scenes[{i}].name", max_len=120)
        if name:
            entry["name"] = name
        scenes.append(entry)
    return scenes


def normalize_celebration(raw: Any, *, source: str = "config") -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("celebration entry must be an object")
    kind = _clean_kind(raw.get("kind"))
    name = _clean_text(raw.get("name"), "name", max_len=120, required=True)
    month, day = _clean_month_day(raw.get("month"), raw.get("day"), required=False)
    item = {
        "id": _clean_id(raw.get("id"), "id"),
        "name": name,
        "kind": kind,
        "month": month,
        "day": day,
        "announcement_template": _clean_text(raw.get("announcement_template"), "announcement_template", max_len=300),
        "prompt": _clean_text(raw.get("prompt"), "prompt", max_len=300),
        "decoration_scenes": _clean_decoration_scenes(raw.get("decoration_scenes")),
        "calendar_keywords": _clean_keywords(raw.get("calendar_keywords")),
        "active": bool(raw.get("active", True)),
        "source": source,
    }
    note = _clean_text(raw.get("note"), "note", max_len=300)
    if note:
        item["note"] = note
    # Person/name label for birthday/anniversary entries (optional, never required).
    person = _clean_text(raw.get("person") or raw.get("for"), "person", max_len=120)
    if person:
        item["person"] = person
    return item


def load_celebrations(path: Path | None = None) -> list[dict[str, Any]]:
    """Load configured celebrations (seasonal + household) from JSON."""
    data = _load_json(path or _data_path())
    items: list[dict[str, Any]] = []
    for section in ("seasonal", "household", "celebrations"):
        raw = data.get(section) or []
        if not isinstance(raw, list):
            raise ValueError(f"Celebrations config '{section}' must be a list")
        for entry in raw:
            item = normalize_celebration(entry, source="config")
            items.append(item)
    # Deduplicate by id (first wins) to keep behavior deterministic.
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        if item["id"] in seen:
            raise ValueError(f"Duplicate celebration id: {item['id']}")
        seen.add(item["id"])
        out.append(item)
    return out


def next_occurrence(month: int, day: int, today: date) -> date:
    """Next occurrence of month/day on or after today (Feb 29 falls back to Feb 28 in non-leap years)."""
    def _safe(year: int) -> date:
        try:
            return date(year, month, day)
        except ValueError:
            # Only possible for Feb 29 on non-leap years.
            return date(year, 2, 28)

    candidate = _safe(today.year)
    if candidate < today:
        candidate = _safe(today.year + 1)
    return candidate


def days_until(target: date, today: date) -> int:
    return (target - today).days


def _name_suffix(card_name: str, kind: str) -> str:
    # For birthday/anniversary cards where the name is a person name, use ", Name".
    # For seasonal named events ("New Year"), no suffix.
    if kind in ("birthday", "anniversary"):
        return f", {card_name}"
    return ""


def announcement_text(item: dict[str, Any], *, person: str | None = None) -> str:
    template = (item.get("announcement_template") or "").strip()
    name = person or item.get("person") or item.get("name") or "Celebration"
    kind = item.get("kind") or "custom"
    if template:
        return template.format(name=name, person=name, occasion=name)
    base = ANNOUNCEMENTS.get(kind, ANNOUNCEMENTS["custom"])
    suffix = _name_suffix(name, kind) if not person else f", {person}"
    if kind in ("seasonal", "holiday", "custom") and "{name}" in base:
        return base.format(name=name)
    return base.format(name_suffix=suffix, name=name)


def prompt_text(item: dict[str, Any], *, person: str | None = None) -> str:
    explicit = (item.get("prompt") or "").strip()
    name = person or item.get("person") or item.get("name") or "this occasion"
    if explicit:
        return explicit.format(name=name, person=name, occasion=name)
    kind = item.get("kind") or "custom"
    template = PROMPTS.get(kind, PROMPTS["custom"])
    return template.format(name=name, occasion=name)


def build_card(item: dict[str, Any], today: date, *, source: str | None = None) -> dict[str, Any] | None:
    """Build a household celebration card for a config entry. Returns None if not date-based/active."""
    if not item.get("active", True):
        return None
    month = item.get("month")
    day = item.get("day")
    if not isinstance(month, int) or not isinstance(day, int):
        return None
    occ = next_occurrence(month, day, today)
    kind = item.get("kind") or "custom"
    name = item.get("name") or "Celebration"
    person = item.get("person")
    card_id = item.get("id") or _slugify(name)
    ann = announcement_text(item, person=person)
    prompt = prompt_text(item, person=person)
    scenes = list(item.get("decoration_scenes") or [])
    return {
        "id": card_id,
        "name": name,
        "kind": kind,
        "date": occ.isoformat(),
        "month": month,
        "day": day,
        "days_until": days_until(occ, today),
        "source": source or item.get("source") or "config",
        "person": person,
        "announcement": {
            "text": ann,
            "prompt": prompt,
        },
        "announce": {
            "text": ann,
        },
        "decoration_scenes": scenes,
        "calendar": {
            "suggested_event": {
                "summary": name,
                "start_time": f"{occ.isoformat()}T00:00:00",
                "end_time": f"{occ.isoformat()}T23:59:59",
                "all_day": True,
                "description": f"Household celebration: {name}",
            },
            "keywords": list(item.get("calendar_keywords") or []),
        },
        "note": item.get("note") or "",
    }


def upcoming_cards(celebrations: list[dict[str, Any]], today: date, *, days_ahead: int = DEFAULT_DAYS_AHEAD) -> list[dict[str, Any]]:
    if days_ahead < 0 or days_ahead > MAX_DAYS_AHEAD:
        raise ValueError(f"days_ahead must be between 0 and {MAX_DAYS_AHEAD}")
    cards: list[dict[str, Any]] = []
    for item in celebrations:
        card = build_card(item, today)
        if card is None:
            continue
        if 0 <= card["days_until"] <= days_ahead:
            cards.append(card)
    cards.sort(key=lambda c: (c["days_until"], c["name"].lower(), c["id"]))
    return cards


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug or "celebration"


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    # Accept YYYY-MM-DD or full ISO datetime.
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _event_name(event: dict[str, Any]) -> str:
    for key in ("summary", "title", "name"):
        val = event.get(key)
        if isinstance(val, str) and val.strip():
            return " ".join(val.strip().split())[:120]
    return ""


def _event_date(event: dict[str, Any]) -> date | None:
    for key in ("start_time", "start", "start_date", "date", "day"):
        val = event.get(key)
        if isinstance(val, dict):
            # Some calendar APIs nest {dateTime/date}
            val = val.get("dateTime") or val.get("date")
        d = _parse_iso_date(val)
        if d:
            return d
    return None


def _kind_for_event(name: str, keywords: dict[str, list[str]] | None = None) -> str | None:
    lower = name.lower()
    table = keywords or _CALENDAR_KEYWORDS
    # Check more specific kinds first.
    for kind in ("birthday", "anniversary", "holiday", "seasonal"):
        for kw in table.get(kind, []):
            if kw.lower() in lower:
                return kind
    return None


def card_from_calendar_event(event: dict[str, Any], today: date) -> dict[str, Any] | None:
    """Build a celebration card from a calendar event if it looks like a celebration."""
    if not isinstance(event, dict):
        return None
    name = _event_name(event)
    if not name:
        return None
    kind = _kind_for_event(name)
    if not kind:
        return None
    event_date = _event_date(event)
    if event_date is None:
        return None
    delta = (event_date - today).days
    # Keep only upcoming/recent-today events; caller filters further.
    if delta < 0:
        return None
    event_id = str(event.get("id") or event.get("uid") or _slugify(f"{name}-{event_date.isoformat()}"))
    card_id = f"calendar-{_slugify(event_id)[:60]}"
    person = None
    # For "X's birthday/anniversary" try to extract a display name lightly.
    m = re.match(r"(.+?)'s\s+(birthday|anniversary)\b", name, flags=re.IGNORECASE)
    if m:
        person = m.group(1).strip()[:120] or None
    item = {
        "id": card_id,
        "name": name,
        "kind": kind,
        "month": event_date.month,
        "day": event_date.day,
        "announcement_template": "",
        "prompt": "",
        "decoration_scenes": [],
        "calendar_keywords": [],
        "active": True,
        "source": "calendar",
        "person": person,
    }
    ann = announcement_text(item, person=person)
    prompt = prompt_text(item, person=person)
    return {
        "id": card_id,
        "name": name,
        "kind": kind,
        "date": event_date.isoformat(),
        "month": event_date.month,
        "day": event_date.day,
        "days_until": delta,
        "source": "calendar",
        "person": person,
        "announcement": {"text": ann, "prompt": prompt},
        "announce": {"text": ann},
        "decoration_scenes": [],
        "calendar": {
            "event_id": event.get("id") or event.get("uid"),
            "calendar_name": event.get("calendar_name") or event.get("calendar"),
            "suggested_event": {
                "summary": name,
                "start_time": event.get("start_time") or event.get("start") or event_date.isoformat(),
                "end_time": event.get("end_time") or event.get("end") or event_date.isoformat(),
                "all_day": bool(event.get("all_day", True)),
                "description": event.get("description") or f"Household celebration: {name}",
            },
            "keywords": _CALENDAR_KEYWORDS.get(kind, []),
        },
        "note": "",
    }


def merge_cards(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge card lists; dedupe by (name lower, date, kind) preferring config over calendar."""
    seen: set[tuple[str, str, str]] = set()
    merged: list[dict[str, Any]] = []
    # Config first so it wins.
    for group in groups:
        for card in group:
            key = (str(card.get("name") or "").lower().strip(), str(card.get("date") or ""), str(card.get("kind") or ""))
            if key in seen:
                continue
            seen.add(key)
            merged.append(card)
    merged.sort(key=lambda c: (c.get("days_until", 9999), str(c.get("name") or "").lower(), str(c.get("id") or "")))
    return merged


def _today() -> date:
    """Today's date in the household time zone (fail-fast if not configured)."""
    from services.common import household_tz

    return datetime.now(household_tz.zoneinfo()).date()


def _today_or_http_error() -> date:
    try:
        return _today()
    except Exception as exc:
        # HouseholdTimeZoneError (or any tz resolution failure) must be explicit.
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def _require_user(request: Request) -> str:
    from services.gateway.main import _require_authenticated

    return str(await _require_authenticated(request)).strip().lower()


async def _execution_post(request: Request, path: str, payload: dict[str, Any], *, timeout_s: float = 20.0) -> dict[str, Any]:
    """Have execution do something as the person who asked, and say so when it did not.

    Execution needs to know who is asking: it refuses a request without them, and
    their role decides what they may announce, switch on or read. It also answers
    200 with ``status: FAILURE`` when something went wrong, which is not a success.
    """
    from services.gateway.main import _proxy_execution_with_identity

    try:
        resp = await asyncio.wait_for(_proxy_execution_with_identity(request, path, payload), timeout_s)
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="That took too long; try again in a moment.") from exc
    body = json.loads(bytes(resp.body))
    if not isinstance(body, dict):
        body = {"result": body}
    if resp.status_code >= 400:
        detail = body.get("detail")
        raise HTTPException(
            status_code=resp.status_code if resp.status_code < 500 else 502,
            detail=detail if isinstance(detail, str) and detail else "Execution request failed",
        )
    if body.get("status") in ("FAILURE", "ERROR"):
        raise HTTPException(status_code=502, detail=str(body.get("message") or "Execution request failed"))
    return body


async def _calendar_events(request: Request, days_ahead: int, today: date | None = None) -> list[dict[str, Any]]:
    """Fetch calendar events from execution (best-effort shape normalization)."""
    today = today or _today()
    end = today + timedelta(days=days_ahead)
    payload = {
        "action": "read",
        "range_start": today.isoformat(),
        "range_end": end.isoformat(),
    }
    body = await _execution_post(request, "/execute/calendar", payload, timeout_s=15.0)
    # Execution may return events under various keys.
    for key in ("events", "items", "result"):
        val = body.get(key)
        if isinstance(val, list):
            return [e for e in val if isinstance(e, dict)]
    if isinstance(body.get("calendar"), dict):
        ev = body["calendar"].get("events")
        if isinstance(ev, list):
            return [e for e in ev if isinstance(e, dict)]
    return []


def _config_cards(days_ahead: int, today: date | None = None) -> list[dict[str, Any]]:
    today = today or _today()
    return upcoming_cards(load_celebrations(), today, days_ahead=days_ahead)


async def _all_cards(request: Request, days_ahead: int, *, include_calendar: bool) -> list[dict[str, Any]]:
    today = _today_or_http_error()
    try:
        config_cards = _config_cards(days_ahead, today=today)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Celebrations config error: {exc}") from exc
    if not include_calendar:
        return config_cards
    try:
        events = await _calendar_events(request, days_ahead, today=today)
    except Exception as exc:
        # Calendar is an optional enrichment source; fail clearly when explicitly requested.
        raise HTTPException(status_code=502, detail=f"Could not read calendar for celebration cards: {exc}") from exc
    cal_cards: list[dict[str, Any]] = []
    for event in events:
        card = card_from_calendar_event(event, today)
        if card and 0 <= card["days_until"] <= days_ahead:
            cal_cards.append(card)
    return merge_cards(config_cards, cal_cards)


def _find_card(card_id: str, cards: list[dict[str, Any]]) -> dict[str, Any] | None:
    for card in cards:
        if card.get("id") == card_id:
            return card
    return None


def _validate_days_ahead(days_ahead: int) -> int:
    if not isinstance(days_ahead, int) or isinstance(days_ahead, bool) or days_ahead < 0 or days_ahead > MAX_DAYS_AHEAD:
        raise HTTPException(status_code=422, detail=f"days_ahead must be between 0 and {MAX_DAYS_AHEAD}")
    return days_ahead


@router.get("/cards")
async def list_celebration_cards(request: Request, days_ahead: int = DEFAULT_DAYS_AHEAD, include_calendar: bool = False):
    """Upcoming household celebration cards (config + optional calendar matches)."""
    await _require_user(request)
    days_ahead = _validate_days_ahead(days_ahead)
    cards = await _all_cards(request, days_ahead, include_calendar=include_calendar)
    return {"cards": cards, "days_ahead": days_ahead, "count": len(cards)}


@router.get("/cards/{card_id}")
async def get_celebration_card(card_id: str, request: Request, days_ahead: int = MAX_DAYS_AHEAD, include_calendar: bool = False):
    """One household celebration card by id."""
    await _require_user(request)
    days_ahead = _validate_days_ahead(days_ahead)
    cards = await _all_cards(request, days_ahead, include_calendar=include_calendar)
    card = _find_card(card_id, cards)
    if not card:
        raise HTTPException(status_code=404, detail="Celebration card not found")
    return card


@router.post("/cards/{card_id}/announce")
async def announce_celebration_card(card_id: str, request: Request, days_ahead: int = MAX_DAYS_AHEAD, include_calendar: bool = False):
    """Announce a celebration card through the household announcement service."""
    await _require_user(request)
    days_ahead = _validate_days_ahead(days_ahead)
    cards = await _all_cards(request, days_ahead, include_calendar=include_calendar)
    card = _find_card(card_id, cards)
    if not card:
        raise HTTPException(status_code=404, detail="Celebration card not found")
    text = ((card.get("announce") or {}).get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="Celebration card has no announcement text")
    result = await _execution_post(request, "/execute/announce", {"message": text}, timeout_s=30.0)
    return {"ok": True, "card_id": card_id, "announcement": {"text": text}, "result": result}


@router.post("/cards/{card_id}/decorate")
async def decorate_celebration_card(card_id: str, request: Request, days_ahead: int = MAX_DAYS_AHEAD, include_calendar: bool = False):
    """Trigger decoration scenes/actions for a celebration card."""
    await _require_user(request)
    days_ahead = _validate_days_ahead(days_ahead)
    cards = await _all_cards(request, days_ahead, include_calendar=include_calendar)
    card = _find_card(card_id, cards)
    if not card:
        raise HTTPException(status_code=404, detail="Celebration card not found")
    scenes = card.get("decoration_scenes") or []
    if not scenes:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Celebration '{card.get('name')}' has no decoration scenes configured. "
                "Add decoration_scenes to the celebration config (or a local override via "
                f"{_OVERRIDE_ENV}) to enable decoration actions."
            ),
        )
    results = []
    for scene in scenes:
        payload = {
            "domain": scene["domain"],
            "service": scene["service"],
            "entity_id": scene.get("entity_id") or (scene.get("service_data") or {}).get("entity_id"),
            "service_data": scene.get("service_data") or {},
        }
        result = await _execution_post(request, "/execute/ha_service", payload, timeout_s=20.0)
        results.append({"scene": scene, "result": result})
    return {"ok": True, "card_id": card_id, "applied": len(results), "results": results}


@router.get("/prompts")
async def celebration_prompts(request: Request, kind: str = "birthday", name: str = ""):
    """Return announcement/prompt templates for a celebration kind (birthday/anniversary/seasonal)."""
    await _require_user(request)
    kind_norm = (kind or "").strip().lower()
    if kind_norm not in KINDS:
        raise HTTPException(status_code=422, detail=f"kind must be one of: {', '.join(KINDS)}")
    item = {"name": name.strip() or ("Birthday" if kind_norm == "birthday" else "Anniversary" if kind_norm == "anniversary" else "Celebration"), "kind": kind_norm, "announcement_template": "", "prompt": ""}
    person = name.strip() or None
    return {
        "kind": kind_norm,
        "name": item["name"],
        "announcement": announcement_text(item, person=person),
        "prompt": prompt_text(item, person=person),
    }

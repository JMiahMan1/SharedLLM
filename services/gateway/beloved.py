"""Beloved: the married couple's page inside the parents' private chat.

"I am my beloved's, and my beloved is mine" (Song of Solomon 6:3). A home
page for the two of them (their pictures, how long they have been married, a
cover photo), their special days, a daily verse and devotion with a question
to talk over, love notes, "thinking of you" hearts, prayer requests and date
night ideas.

Everything personal is end to end encrypted exactly like the private chat
(services/gateway/private_chat.py): the device seals each record with the
chat's data key and this service keeps only the envelope, who wrote it and
when. Wedding dates, birthdays, the names of special days, notes, prayers,
answers, choices and the cover photo (an encrypted blob in the chat's blob
store) are never readable here.

Who may see it:

* **Only the couple: one father and one mother.** Every route goes through
  ``private_chat._member_chat`` (a member of this private chat who is still a
  parent: family role father or mother, not a minor, not the system account,
  with a chat account) and then checks the chat's two members are one
  ``father`` and one ``mother``. Anyone else, an administrator who is not one
  of the two included, gets the same 404 as a chat that does not exist, so
  nothing says the feature is there.
* **Notices go only to the other spouse** and carry no content: "Sam is
  thinking of you", "Sam left you a love note". They use the private chat's
  ``nudge`` category (a heartbeat on the phone), not a chat notice, so they
  make no unread count in the thread.
* **Records are kept** as ``beloved/<token>/<kind>/<id>.json`` under
  ``PRIVATE_CHAT_DIR`` and deleted with the chat (``Store.remove``).

Reminders for special days are scheduled on the phone itself (the server
cannot read the dates); see docs/BELOVED.md.

The "Just us" tab keeps two more kinds, ``together`` (a day the couple marked)
and ``plan`` (a planned evening). Their names were chosen to say nothing in
clear, and the only notice they make, for a plan, names no content at all.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from services.common import household_tz, notify
from services.common.sealed import is_sealed
from services.gateway import beloved_catalog, beloved_studies, beloved_study_queue, private_chat, private_chat_messages

log = logging.getLogger("gateway.beloved")

router = APIRouter(prefix="/api/private-chat/chats/{token}/beloved")

#: The kinds of record a couple keeps. The kind is not secret (the notices name it); what is in it is.
KINDS = frozenset({"profile", "face", "day", "note", "heart", "prayer", "devotion", "idea", "together", "plan", "goal", "gratitude"})
#: Kinds only their author may change or remove (what someone wrote or felt is theirs).
AUTHOR_ONLY = frozenset({"note", "heart", "devotion", "together", "gratitude"})
#: One sealed record: room for a long note or prayer, never a picture (those are blobs).
MAX_RECORD_BYTES = 16 * 1024
#: Records per kind per couple, so a runaway client cannot fill the disk.
MAX_RECORDS_PER_KIND = 5_000
#: What the other spouse is told when a record is added, by kind. Never any content.
# Populated from the data catalog so operators can customize copy without touching Python.
NOTICES = beloved_catalog.notice_templates()
#: What the other spouse is told when a record is changed, by kind. Never any content.
UPDATED_NOTICES = beloved_catalog.updated_notice_templates()
#: One notice per kind per sender in this many seconds; a record sent sooner is kept, just not announced.
NOTICE_INTERVAL_S = {"heart": 60, "note": 30, "prayer": 30, "idea": 30, "plan": 30,
                     "day": 30, "together": 30, "profile": 60, "devotion": 60, "goal": 30, "gratitude": 30}

#: What a spouse may share about their own reading, by ``what``. Never any content.
SEEN_NOTICES = {
    "gallery": "{name} is looking through your photos",
    "note": "{name} read your love note",
    "prayer": "{name} read your prayer request",
    "idea": "{name} saw your date night idea",
    "goal": "{name} looked at your shared goals",
}
#: One reading notice per ``what`` per viewer in this many seconds (a page visit makes no notice).
SEEN_INTERVAL_S = {"gallery": 1800, "note": 600, "prayer": 600, "idea": 600, "goal": 600}
#: A page visit is recorded for encouragements but never announced.
SEEN_WHAT = frozenset({"gallery", "note", "prayer", "idea", "goal", "page"})

#: Activity log: metadata only (what, who, when), the newest this many kept per couple.
ACTIVITY_KEEP = 200
#: How many the overview returns.
ACTIVITY_SHOW = 50

#: Per-user Beloved preferences and their defaults (never secret, never sealed).
DEFAULT_PREFS = {
    "share_activity": True,
    "encouragements": True,
    "encourage_hour": 19,
    "devotion_reminders": True,
    "devotion_hour": 8,
    "feature_reminders": True,
    "cycle_support": False,
}
PREF_HOUR_MIN, PREF_HOUR_MAX = 7, 21

_lock = threading.Lock()

_ID = re.compile(r"^[0-9a-f]{32}$")
_ITEM_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_FENCE = "```jarvis-envelope"

#: Chat video actions: metadata only, never any content.
MEDIA_ACTIONS = frozenset({"view", "save"})
#: Cap on tracked chat video messages per couple so disk stays bounded.
MAX_MEDIA_EVENTS = 5_000
#: Cap on tracked gallery items per couple so disk stays bounded.
MAX_GALLERY_STATS = 10_000
#: Repeat-view summary threshold (once per message per day at 3+ views).
REPEAT_VIEW_SUMMARY_MIN = 3


# --- Store --------------------------------------------------------------------


class BelovedStore:
    """Sealed records under ``<root>/beloved/<token>/<kind>/<id>.json``."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _dir(self, token: str, kind: str) -> Path:
        if kind not in KINDS:
            raise HTTPException(status_code=404, detail=private_chat.NOT_AVAILABLE)
        private_chat.get_store()._chat_path(token)  # validates the token
        return self.root / "beloved" / token / kind

    def path(self, token: str, kind: str, record_id: str) -> Path:
        if not _ID.match(record_id or ""):
            raise HTTPException(status_code=404, detail="No such record.")
        return self._dir(token, kind) / f"{record_id}.json"

    def add(self, token: str, kind: str, by: str, sealed: str) -> dict[str, Any]:
        folder = self._dir(token, kind)
        folder.mkdir(parents=True, exist_ok=True)
        if sum(1 for _ in folder.glob("*.json")) >= MAX_RECORDS_PER_KIND:
            raise HTTPException(status_code=413, detail="There is no room for more of these.")
        now = int(time.time())
        record = {"id": secrets.token_hex(16), "kind": kind, "by": by, "at": now,
                  "updated_at": now, "updated_by": by, "sealed": sealed}
        self._write(folder / f"{record['id']}.json", record)
        return record

    def get(self, token: str, kind: str, record_id: str) -> dict[str, Any] | None:
        path = self.path(token, kind, record_id)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None

    def replace(self, token: str, record: dict[str, Any], by: str, sealed: str) -> dict[str, Any]:
        record = {**record, "sealed": sealed, "updated_at": int(time.time()), "updated_by": by}
        self._write(self.path(token, record["kind"], record["id"]), record)
        return record

    def delete(self, token: str, kind: str, record_id: str) -> None:
        self.path(token, kind, record_id).unlink(missing_ok=True)

    def all(self, token: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for kind in sorted(KINDS):
            folder = self._dir(token, kind)
            if not folder.is_dir():
                continue
            for path in folder.glob("*.json"):
                try:
                    out.append(json.loads(path.read_text()))
                except (OSError, ValueError):
                    log.warning("[beloved] unreadable record %s", path.name)
        return sorted(out, key=lambda r: (r.get("at", 0), r.get("id", "")))

    def remove_all(self, token: str) -> None:
        private_chat.get_store()._chat_path(token)
        shutil.rmtree(self.root / "beloved" / token, ignore_errors=True)

    @staticmethod
    def _write(path: Path, record: dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, sort_keys=True))
        os.replace(tmp, path)


def get_store() -> BelovedStore:
    return BelovedStore(private_chat.get_store().root)


# --- Preferences and activity (metadata only, never sealed) --------------------


def _prefs_path(token: str) -> Path:
    private_chat.get_store()._chat_path(token)  # validates the token
    return get_store().root / "beloved" / token / "prefs.json"


def _ui_state_path(token: str) -> Path:
    private_chat.get_store()._chat_path(token)  # validates the token
    return get_store().root / "beloved" / token / "ui_state.json"


UI_TABS = frozenset({"home", "chat", "days", "today", "notes", "dates", "justus", "support"})
UI_STATE_JOB_TTL_S = 60 * 60


def _default_ui_state() -> dict[str, Any]:
    return {"tab": None, "gallery_open": False, "studio_open": False, "active_job": None}


def _clean_active_job(value: Any, now: float | None = None) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise HTTPException(status_code=422, detail="active_job must be an object or null.")
    job_id = str(value.get("job_id") or "").strip()
    if not _ID.match(job_id):
        raise HTTPException(status_code=422, detail="active_job.job_id must be a 32-character hex id.")
    output_format = value.get("output_format", "video")
    if output_format not in ("video", "gif"):
        raise HTTPException(status_code=422, detail="active_job.output_format must be video or gif.")
    with_audio = value.get("with_audio", False)
    if not isinstance(with_audio, bool):
        raise HTTPException(status_code=422, detail="active_job.with_audio must be true or false.")
    started_at = value.get("started_at")
    if not isinstance(started_at, (int, float)) or isinstance(started_at, bool) or started_at <= 0:
        raise HTTPException(status_code=422, detail="active_job.started_at must be a positive timestamp.")
    current = now if now is not None else time.time()
    if current - float(started_at) > UI_STATE_JOB_TTL_S:
        return None
    return {
        "job_id": job_id,
        "output_format": output_format,
        "with_audio": with_audio,
        "started_at": int(started_at),
    }


def _clean_ui_state_patch(body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be a JSON object.")
    patch: dict[str, Any] = {}
    if "tab" in body:
        tab = body["tab"]
        if tab is not None and tab not in UI_TABS:
            raise HTTPException(status_code=422, detail="tab is not a Beloved section.")
        patch["tab"] = tab
    for field in ("gallery_open", "studio_open"):
        if field in body:
            if not isinstance(body[field], bool):
                raise HTTPException(status_code=422, detail=f"{field} must be true or false.")
            patch[field] = body[field]
    if "active_job" in body:
        patch["active_job"] = _clean_active_job(body["active_job"])
    return patch


def load_ui_state(token: str) -> dict[str, Any]:
    path = _ui_state_path(token)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("[beloved] %s: UI state unreadable; using defaults", token)
        return {}
    return data if isinstance(data, dict) else {}


def ui_state_for(state: dict[str, Any], user: str) -> dict[str, Any]:
    stored = state.get(user) if isinstance(state.get(user), dict) else {}
    default = _default_ui_state()
    active_raw = stored.get("active_job")
    try:
        active = _clean_active_job(active_raw) if active_raw is not None else None
    except HTTPException:
        active = None
    tab = stored.get("tab")
    return {
        "tab": tab if tab in UI_TABS else default["tab"],
        "gallery_open": bool(stored.get("gallery_open", default["gallery_open"])),
        "studio_open": bool(stored.get("studio_open", default["studio_open"])),
        "active_job": active,
    }


def set_ui_state(token: str, user: str, patch: dict[str, Any]) -> dict[str, Any]:
    def change() -> dict[str, Any]:
        state = load_ui_state(token)
        current = ui_state_for(state, user)
        next_state = {**current, **patch}
        state[user] = next_state
        return state

    with _lock:
        state = change()
        path = _ui_state_path(token)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True))
        os.replace(tmp, path)
    return ui_state_for(state, user)


def _default_prefs() -> dict[str, Any]:
    return dict(DEFAULT_PREFS)


def load_prefs(token: str) -> dict[str, Any]:
    """The couple's per-user preferences (never a record: no ``by``, no ``sealed``)."""
    path = _prefs_path(token)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("[beloved] %s: preferences unreadable; using defaults", token)
        return {}
    return data if isinstance(data, dict) else {}


def prefs_for(state: dict[str, Any], user: str) -> dict[str, Any]:
    stored = state.get(user) if isinstance(state.get(user), dict) else {}
    return {
        "share_activity": bool(stored.get("share_activity", DEFAULT_PREFS["share_activity"])),
        "encouragements": bool(stored.get("encouragements", DEFAULT_PREFS["encouragements"])),
        "encourage_hour": int(stored.get("encourage_hour", DEFAULT_PREFS["encourage_hour"])),
        "devotion_reminders": bool(stored.get("devotion_reminders", DEFAULT_PREFS["devotion_reminders"])),
        "devotion_hour": int(stored.get("devotion_hour", DEFAULT_PREFS["devotion_hour"])),
        "feature_reminders": bool(stored.get("feature_reminders", DEFAULT_PREFS["feature_reminders"])),
        "cycle_support": bool(stored.get("cycle_support", DEFAULT_PREFS["cycle_support"])),
    }


def set_prefs(token: str, user: str, prefs: dict[str, Any]) -> dict[str, Any]:
    """Replace the caller's own preferences; another spouse's are left alone."""

    def change() -> dict[str, Any]:
        state = load_prefs(token)
        state[user] = dict(prefs)
        return state

    with _lock:
        state = change()
        _prefs_path(token).parent.mkdir(parents=True, exist_ok=True)
        tmp = _prefs_path(token).with_suffix(".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True))
        os.replace(tmp, _prefs_path(token))
    return prefs_for(state, user)


def _activity_path(token: str) -> Path:
    private_chat.get_store()._chat_path(token)  # validates the token
    return get_store().root / "beloved" / token / "activity.json"


def load_activity(token: str) -> list[dict[str, Any]]:
    path = _activity_path(token)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("[beloved] %s: activity unreadable; starting empty", token)
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def activity_entries(token: str, limit: int = ACTIVITY_SHOW) -> list[dict[str, Any]]:
    """The newest activity, newest first, each ``{who, what, at}``: no content, ever."""
    entries = sorted(load_activity(token), key=lambda e: (e.get("at", 0), e.get("who", "")), reverse=True)
    return [{"who": e.get("who"), "what": e.get("what"), "at": e.get("at", 0)} for e in entries[:limit]]


def record_activity(token: str, who: str, what: str) -> None:
    """Keep one ``{who, what, at}`` entry, capped at ``ACTIVITY_KEEP`` newest. Metadata only."""
    with _lock:
        entries = load_activity(token)
        entries.append({"who": who, "what": what, "at": int(time.time())})
        entries = entries[-ACTIVITY_KEEP:]
        path = _activity_path(token)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, sort_keys=True))
        os.replace(tmp, path)


def _json_dict_load(path: Path, label: str, token: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("[beloved] %s: %s unreadable; starting empty", token, label)
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(data, dict) else {}


def _json_dict_save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True))
    os.replace(tmp, path)


#: Love-language encouragement queue (server-readable, couple-only).
# These entries are NOT E2EE-sealed because the daily encouragement picker
# must read the text to deliver it as a notification. They are still protected
# by the couple-only route guard and stored inside the Beloved folder.
ENCOURAGEMENT_QUEUE_FILE = "encouragement_queue.json"
MAX_ENCOURAGEMENT_QUEUE = 200
MAX_ENCOURAGEMENT_TEXT = 500
LOVE_LANGUAGES = frozenset({
    "words_of_affirmation",
    "acts_of_service",
    "receiving_gifts",
    "quality_time",
    "physical_touch",
})


def _encouragement_queue_path(token: str) -> Path:
    private_chat.get_store()._chat_path(token)  # validates the token
    return get_store().root / "beloved" / token / ENCOURAGEMENT_QUEUE_FILE


def load_encouragement_queue(token: str) -> list[dict[str, Any]]:
    path = _encouragement_queue_path(token)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("[beloved] %s: encouragement queue unreadable; starting empty", token)
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        by = item.get("by")
        entry_id = item.get("id")
        if not isinstance(text, str) or not isinstance(by, str) or not isinstance(entry_id, str):
            continue
        out.append(item)
    return out


def _save_encouragement_queue(token: str, entries: list[dict[str, Any]]) -> None:
    path = _encouragement_queue_path(token)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(entries, sort_keys=True))
    os.replace(tmp, path)


def _clean_love_language(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
    if not cleaned or len(cleaned) > 64:
        return None
    # Accept known labels; also accept other short safe labels so the queue is not brittle.
    if cleaned in LOVE_LANGUAGES:
        return cleaned
    if re.fullmatch(r"[a-z][a-z0-9_]{1,63}", cleaned):
        return cleaned
    return None


def add_encouragement_entry(token: str, by: str, text: Any, love_language: Any = None) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="An encouragement message is required.")
    cleaned = text.strip()
    if len(cleaned) > MAX_ENCOURAGEMENT_TEXT:
        raise HTTPException(status_code=422, detail=f"That encouragement is too long (max {MAX_ENCOURAGEMENT_TEXT} characters).")
    lang = _clean_love_language(love_language)
    if love_language not in (None, "") and lang is None:
        raise HTTPException(status_code=422, detail="love_language must be a short label (for example words_of_affirmation).")
    with _lock:
        entries = load_encouragement_queue(token)
        queued = [e for e in entries if e.get("status") == "queued"]
        if len(queued) >= MAX_ENCOURAGEMENT_QUEUE:
            raise HTTPException(status_code=409, detail="The encouragement queue is full. Remove an entry before adding more.")
        next_seq = max((int(e.get("seq") or 0) for e in entries), default=0) + 1
        entry = {
            "id": secrets.token_hex(8),
            "seq": next_seq,
            "by": by,
            "text": cleaned,
            "love_language": lang,
            "created_at": int(time.time()),
            "status": "queued",
            "sent_at": None,
            "delivered_to": None,
        }
        entries.append(entry)
        _save_encouragement_queue(token, entries)
    return entry


def list_encouragement_queue(token: str) -> list[dict[str, Any]]:
    return sorted(
        load_encouragement_queue(token),
        key=lambda e: (e.get("created_at", 0), int(e.get("seq") or 0), e.get("id", "")),
    )


def delete_encouragement_entry(token: str, entry_id: str, user: str) -> None:
    if not isinstance(entry_id, str) or not re.fullmatch(r"[0-9a-f]{16}", entry_id or ""):
        raise HTTPException(status_code=404, detail="No such encouragement.")
    with _lock:
        entries = load_encouragement_queue(token)
        remaining = [e for e in entries if e.get("id") != entry_id]
        if len(remaining) == len(entries):
            raise HTTPException(status_code=404, detail="No such encouragement.")
        _save_encouragement_queue(token, remaining)


def next_queued_encouragement(token: str, for_user: str) -> dict[str, Any] | None:
    """Oldest queued encouragement authored by someone else, for `for_user`."""
    for entry in list_encouragement_queue(token):
        if entry.get("status") != "queued":
            continue
        if entry.get("by") == for_user:
            continue
        return entry
    return None


def mark_encouragement_sent(token: str, entry_id: str, delivered_to: str, now: int | None = None) -> dict[str, Any] | None:
    ts = int(now if now is not None else time.time())
    with _lock:
        entries = load_encouragement_queue(token)
        updated = None
        for e in entries:
            if e.get("id") == entry_id and e.get("status") == "queued":
                e["status"] = "sent"
                e["sent_at"] = ts
                e["delivered_to"] = delivered_to
                updated = e
                break
        if updated is None:
            return None
        _save_encouragement_queue(token, entries)
    return updated


def encouragement_queue_summary(token: str) -> dict[str, int]:
    entries = load_encouragement_queue(token)
    queued = [e for e in entries if e.get("status") == "queued"]
    sent = [e for e in entries if e.get("status") == "sent"]
    return {"queued": len(queued), "sent": len(sent), "total": len(entries)}


def _media_events_path(token: str) -> Path:
    private_chat.get_store()._chat_path(token)
    return get_store().root / "beloved" / token / "media_events.json"


def load_media_events(token: str) -> dict[str, dict[str, Any]]:
    """Per-message video view/save counters (metadata only, never content)."""
    return _json_dict_load(_media_events_path(token), "media_events", token)


def record_media_event(token: str, message_id: int, action: str, now: int | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Record a view or save on a partner's chat video message. Metadata only."""
    ts = int(now if now is not None else time.time())
    today = time.strftime("%Y-%m-%d", time.gmtime(ts))
    key = str(message_id)
    meta: dict[str, Any] = {"first_view": False, "first_save": False, "summary_views": None}
    with _lock:
        data = load_media_events(token)
        cur = dict(data.get(key) or {})
        views = int(cur.get("views") or 0)
        first_viewed_at = cur.get("first_viewed_at")
        last_viewed_at = cur.get("last_viewed_at")
        saved = bool(cur.get("saved", False))
        saved_at = cur.get("saved_at")
        last_summary_day = cur.get("last_summary_day")

        if action == "view":
            views += 1
            if not first_viewed_at:
                first_viewed_at = ts
            last_viewed_at = ts
            if views == 1:
                meta["first_view"] = True
            elif views >= REPEAT_VIEW_SUMMARY_MIN and last_summary_day != today:
                last_summary_day = today
                meta["summary_views"] = views
        elif action == "save" and not saved:
            saved = True
            saved_at = ts
            meta["first_save"] = True

        entry: dict[str, Any] = {
            "views": views,
            "first_viewed_at": first_viewed_at,
            "last_viewed_at": last_viewed_at,
            "saved": saved,
            "saved_at": saved_at,
        }
        if last_summary_day:
            entry["last_summary_day"] = last_summary_day
        data[key] = entry
        if len(data) > MAX_MEDIA_EVENTS:
            keep = sorted(
                data.items(),
                key=lambda kv: max(int(kv[1].get("last_viewed_at") or 0), int(kv[1].get("saved_at") or 0)),
                reverse=True,
            )[:MAX_MEDIA_EVENTS]
            data = dict(keep)
        _json_dict_save(_media_events_path(token), data)
    return entry, meta


def _gallery_stats_path(token: str) -> Path:
    private_chat.get_store()._chat_path(token)
    return get_store().root / "beloved" / token / "gallery_stats.json"


def load_gallery_stats(token: str) -> dict[str, dict[str, Any]]:
    """Per-gallery-item view counts and favourites per spouse (metadata only)."""
    return _json_dict_load(_gallery_stats_path(token), "gallery_stats", token)


def _public_gallery_item(entry: dict[str, Any]) -> dict[str, Any]:
    raw_views = entry.get("views") if isinstance(entry.get("views"), dict) else {}
    views: dict[str, dict[str, int]] = {}
    total = 0
    for who, info in raw_views.items():
        if isinstance(who, str) and isinstance(info, dict):
            count = max(0, int(info.get("count") or 0))
            last_at = max(0, int(info.get("last_viewed_at") or 0))
            views[who] = {"count": count, "last_viewed_at": last_at}
            total += count
    raw_favs = entry.get("favourites") if isinstance(entry.get("favourites"), dict) else {}
    favourites = {str(who): bool(val) for who, val in raw_favs.items() if isinstance(who, str)}
    return {
        "views": views,
        "favourites": favourites,
        "total_views": total,
        "favourited": any(favourites.values()),
    }


def _trim_gallery_stats(data: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    if len(data) <= MAX_GALLERY_STATS:
        return data
    keep = sorted(
        data.items(),
        key=lambda kv: (
            any(bool(v) for v in (kv[1].get("favourites") or {}).values()),
            max((int(v.get("last_viewed_at") or 0) for v in (kv[1].get("views") or {}).values() if isinstance(v, dict)), default=0),
        ),
        reverse=True,
    )[:MAX_GALLERY_STATS]
    return dict(keep)


def record_gallery_view(token: str, item_id: str, user: str, now: int | None = None) -> dict[str, Any]:
    """Increment the caller's view count and update last_viewed_at for a gallery item."""
    ts = int(now if now is not None else time.time())
    with _lock:
        data = load_gallery_stats(token)
        entry = dict(data.get(item_id) or {})
        views = dict(entry.get("views") or {})
        mine = dict(views.get(user) or {})
        views[user] = {"count": int(mine.get("count") or 0) + 1, "last_viewed_at": ts}
        entry["views"] = views
        data[item_id] = entry
        data = _trim_gallery_stats(data)
        _json_dict_save(_gallery_stats_path(token), data)
    return entry


def set_gallery_favourite(token: str, item_id: str, user: str, favourite: bool | None = None) -> dict[str, Any]:
    """Set or toggle the caller's favourite flag on a gallery item."""
    with _lock:
        data = load_gallery_stats(token)
        entry = dict(data.get(item_id) or {})
        favs = dict(entry.get("favourites") or {})
        cur = bool(favs.get(user, False))
        favs[user] = (not cur) if favourite is None else bool(favourite)
        entry["favourites"] = favs
        data[item_id] = entry
        data = _trim_gallery_stats(data)
        _json_dict_save(_gallery_stats_path(token), data)
    return entry


# --- Who may see it ---------------------------------------------------------


async def _couple(request: Request, token: str) -> tuple[str, dict[str, Any], dict[str, dict[str, Any]]]:
    """The caller, the chat and the directory, for one of the couple; 404 for anyone else.

    Not signed in, not a member, no longer a parent, or a chat that is not one
    father and one mother: all the same 404, naming nothing. Only identity
    being down stays an honest 503.
    """
    try:
        user, chat, people = await private_chat._member_chat(request, token)
    except HTTPException as exc:
        if exc.status_code in (401, 403, 404):
            raise HTTPException(status_code=404, detail=private_chat.NOT_AVAILABLE) from exc
        raise
    if not private_chat.is_couple(chat, people):
        raise HTTPException(status_code=404, detail=private_chat.NOT_AVAILABLE)
    return user, chat, people


# --- Sealed records -----------------------------------------------------------


def _sealed(value: Any) -> str:
    """A sealed envelope whose iv and ciphertext are the right shape. Never anything readable."""
    if not isinstance(value, str) or not is_sealed(value):
        raise HTTPException(status_code=422, detail="Only an encrypted record can be kept.")
    if len(value.encode()) > MAX_RECORD_BYTES:
        raise HTTPException(status_code=413, detail="That is too long.")
    start = value.find(_FENCE)
    end = value.find("```", start + len(_FENCE))  # the closing fence, bare or repeated
    try:
        envelope = json.loads(value[start + len(_FENCE):end].strip()) if start != -1 and end != -1 else None
        iv = base64.b64decode(str(envelope["iv"]), validate=True)
        ct = base64.b64decode(str(envelope["ct"]), validate=True)
    except (TypeError, KeyError, ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=422, detail="Only an encrypted record can be kept.") from exc
    if not isinstance(envelope, dict) or envelope.get("kind") != "sealed" or len(iv) != private_chat.IV_BYTES \
            or len(ct) <= private_chat.TAG_BYTES:
        raise HTTPException(status_code=422, detail="Only an encrypted record can be kept.")
    return value


async def _body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Send a JSON body with the sealed record.") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Send a JSON body with the sealed record.")
    return body


def _public(record: dict[str, Any], me: str, people: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by = str(record.get("by") or "")
    return {
        "id": record["id"],
        "kind": record["kind"],
        "at": record.get("at", 0),
        "updated_at": record.get("updated_at", record.get("at", 0)),
        "by": by,
        "own": by == me,
        "by_name": private_chat._display(people.get(by) or {"username": by}),
        "sealed": record["sealed"],
    }


#: The Beloved section a notice opens: the page a person was about when the phone
#: buzzed, not the couple's home. Kept beside the notices so a new kind cannot be
#: added without deciding where it lands.
BELOVED_SECTIONS = {
    "heart": "home",
    "note": "notes",
    "prayer": "notes",
    "idea": "dates",
    "day": "days",
    "together": "today",
    "plan": "justus",
    "profile": "home",
    "face": "home",
    "devotion": "today",
    "goal": "goals",
    "gratitude": "notes",
}


def _beloved_section(kind: str) -> str:
    """Where a Beloved notice opens; the couple's home when the kind is unknown."""
    return BELOVED_SECTIONS.get(kind, "home")


# --- Notices --------------------------------------------------------------------


def _claim(key: str, interval: int) -> bool:
    from services.gateway.cache import get_redis

    return bool(get_redis().set(key, "1", nx=True, ex=interval))


async def _tell_spouse(token: str, chat: dict[str, Any], user: str, people: dict[str, dict[str, Any]], kind: str,
                       *, updated: bool = False) -> bool:
    """A content-free notice to the other spouse only; False when it was not sent (too soon, or undelivered)."""
    template = (UPDATED_NOTICES if updated else NOTICES).get(kind) or NOTICES.get(kind)
    if not template:
        return False
    try:
        allowed = await asyncio.to_thread(_claim, f"beloved:notice:{token}:{user}:{kind}", NOTICE_INTERVAL_S[kind])
    except Exception as exc:
        log.warning("[beloved] notice limit unavailable: %s", type(exc).__name__)
        return False
    if not allowed:
        return False
    spouse = [m for m in chat["members"] if m != user]
    body = template.format(name=private_chat._display(people.get(user) or {"username": user}))
    # Beloved opens only for the couple: the app checks it again on arrival, and
    # opens the section the notice is about (a love note lands on Notes, not on
    # the couple's home).
    target = notify.link("beloved", section=_beloved_section(kind))
    sent = await notify.send_many(
        spouse,
        lambda person: notify.notice(
            # The private chat's own gentle category: a heartbeat on the phone and, with
            # Jarvis open, the heart over the screen. No chat token, so no unread count.
            person, "nudge", "Beloved", body,
            sender="gateway.beloved",
            link=target, priority=4, tag=f"beloved-{kind}:{token}", kind="nudge",
            actions=[notify.view_action(target)],
            data={"beloved": True, "private": True},
        ),
    )
    return bool(sent)


async def _tell_spouse_seen(token: str, chat: dict[str, Any], user: str,
                            people: dict[str, dict[str, Any]], what: str) -> bool:
    """A content-free notice to the other spouse that this one read something; False when not sent."""
    template = SEEN_NOTICES.get(what)
    if not template:
        return False
    try:
        allowed = await asyncio.to_thread(_claim, f"beloved:seen:{token}:{user}:{what}", SEEN_INTERVAL_S[what])
    except Exception as exc:
        log.warning("[beloved] seen limit unavailable: %s", type(exc).__name__)
        return False
    if not allowed:
        return False
    spouse = [m for m in chat["members"] if m != user]
    body = template.format(name=private_chat._display(people.get(user) or {"username": user}))
    # "They read your note" opens the note it is about.
    target = notify.link("beloved", section=_beloved_section(what))
    sent = await notify.send_many(
        spouse,
        lambda person: notify.notice(
            person, "nudge", "Beloved", body,
            sender="gateway.beloved",
            link=target, priority=4, tag=f"beloved-seen-{what}:{token}", kind="nudge",
            actions=[notify.view_action(target)],
            data={"beloved": True, "private": True},
        ),
    )
    return bool(sent)


async def _tell_spouse_media(
    token: str,
    chat: dict[str, Any],
    user: str,
    people: dict[str, dict[str, Any]],
    message_id: int,
    meta: dict[str, Any],
) -> bool:
    """Content-free notice to the video sender on first view, save, or daily 3+ view summary."""
    person = people.get(user) or {}
    name = str(person.get("display_name") or "").strip() or str(person.get("username") or "").strip() or "Your beloved"
    if meta.get("first_view"):
        body = f"{name} viewed your video in chat"
        tag = f"beloved-media-view:{token}:{message_id}"
    elif meta.get("first_save"):
        body = f"{name} saved your video from chat"
        tag = f"beloved-media-save:{token}:{message_id}"
    elif meta.get("summary_views"):
        body = f"{name} has watched your video {int(meta['summary_views'])} times"
        tag = f"beloved-media-summary:{token}:{message_id}"
    else:
        return False

    spouse = [m for m in chat["members"] if m != user]
    target = notify.link("chat", chat=token, private=1, focus=f"msg-{message_id}")
    sent = await notify.send_many(
        spouse,
        lambda recipient: notify.notice(
            recipient, "nudge", "Beloved", body,
            sender="gateway.beloved",
            link=target, priority=4, tag=tag, kind="nudge",
            actions=[notify.view_action(target)],
            data={"beloved": True, "private": True},
        ),
    )
    return bool(sent)


# --- Routes -------------------------------------------------------------------


async def _children_of(user: str) -> list[dict[str, Any]]:
    """The caller's own children and the birth dates their parents keep in
    Jarvis, for filling in the children's birthdays. Not secret between the two
    parents; the couple's own list is sealed in their profile. When identity
    cannot say, the list is empty and the couple types them in."""
    from services.gateway.app_vetting_routes import identity_call

    try:
        status, body = await identity_call("GET", "/api/internal/guardian/children")
    except Exception as exc:  # a convenience: Beloved opens without it
        log.warning("beloved: could not list the children: %s", exc)
        return []
    if status != 200:
        log.warning("beloved: could not list the children: identity answered HTTP %s", status)
        return []
    out = []
    for child in (body or {}).get("children") or []:
        if user not in (child.get("parents") or []) or not child.get("username"):
            continue
        out.append({
            "username": child["username"],
            "display_name": child.get("display_name") or child["username"],
            "birth_date": child.get("birth_date") or None,
        })
    return sorted(out, key=lambda c: (c["birth_date"] or "9999", c["display_name"]))


@router.get("")
async def overview(token: str, request: Request):
    """The couple (names and pictures, which are not secret in the family) and every sealed record."""
    user, chat, people = await _couple(request, token)
    records = await asyncio.to_thread(get_store().all, token)
    couple = []
    for name in chat["members"]:
        person = people.get(name) or {"username": name}
        couple.append({
            "username": name,
            "display_name": private_chat._display(person),
            "avatar": person.get("avatar") or None,
            "family_role": person.get("family_role"),
            "me": name == user,
        })
    return {
        "me": user,
        "couple": couple,
        "children": await _children_of(user),
        "records": [_public(r, user, people) for r in records
                    if isinstance(r.get("id"), str) and isinstance(r.get("sealed"), str) and r.get("kind") in KINDS],
    }


@router.post("/seen")
async def mark_seen(token: str, request: Request):
    """The caller read something (``{"what": "gallery"|"note"|"prayer"|"idea"|"page"}``).

    Only the caller's own choice decides whether it is shared: with
    ``share_activity`` off, nothing is recorded and nothing is sent. ``page`` is
    recorded for encouragements but never announced.
    """
    user, chat, people = await _couple(request, token)
    body = await _body(request)
    what = body.get("what")
    if what not in SEEN_WHAT:
        raise HTTPException(status_code=422, detail="what must be gallery, note, prayer, idea or page.")
    if not prefs_for(load_prefs(token), user)["share_activity"]:
        return {"shared": False, "notified": False}
    await asyncio.to_thread(record_activity, token, user, what)
    notified = what != "page" and await _tell_spouse_seen(token, chat, user, people, what)
    return {"shared": True, "notified": notified}


@router.get("/activity")
async def activity(token: str, request: Request):
    """The couple's recent activity, newest first, each ``{who, what, at}``: metadata only."""
    user, _chat, people = await _couple(request, token)
    entries = await asyncio.to_thread(activity_entries, token, ACTIVITY_SHOW)
    return {
        "me": user,
        "activity": [{
            "who": e["who"],
            "who_name": private_chat._display(people.get(str(e.get("who"))) or {"username": e.get("who")}),
            "what": e.get("what"),
            "at": e.get("at", 0),
        } for e in entries],
    }


@router.get("/prefs")
async def get_prefs(token: str, request: Request):
    """The caller's own Beloved preferences."""
    user, _chat, _people = await _couple(request, token)
    return prefs_for(await asyncio.to_thread(load_prefs, token), user)


@router.put("/prefs")
async def put_prefs(token: str, request: Request):
    """Set the caller's own preferences."""
    user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    prefs = {}
    for field in ("share_activity", "encouragements", "devotion_reminders", "feature_reminders", "cycle_support"):
        if field in body:
            if not isinstance(body[field], bool):
                raise HTTPException(status_code=422, detail=f"{field} must be true or false.")
            prefs[field] = body[field]
    for field in ("encourage_hour", "devotion_hour"):
        if field in body:
            hour = body[field]
            if not isinstance(hour, int) or isinstance(hour, bool) or not PREF_HOUR_MIN <= hour <= PREF_HOUR_MAX:
                raise HTTPException(status_code=422, detail=f"{field} must be a whole number from {PREF_HOUR_MIN} to {PREF_HOUR_MAX}.")
            prefs[field] = hour
    current = prefs_for(await asyncio.to_thread(load_prefs, token), user)
    return await asyncio.to_thread(set_prefs, token, user, {**current, **prefs})


@router.get("/ui-state")
async def get_ui_state(token: str, request: Request):
    """The caller's own Beloved place and active clip id, for all their devices."""
    user, _chat, _people = await _couple(request, token)
    return ui_state_for(await asyncio.to_thread(load_ui_state, token), user)


@router.put("/ui-state")
async def put_ui_state(token: str, request: Request):
    """Save the caller's Beloved place and active clip id without storing private content."""
    user, _chat, _people = await _couple(request, token)
    patch = _clean_ui_state_patch(await _body(request))
    return await asyncio.to_thread(set_ui_state, token, user, patch)


@router.get("/media-events")
async def get_media_events(token: str, request: Request):
    """Per-message video view/save counters for the couple (visible to both spouses, always)."""
    user, _chat, _people = await _couple(request, token)
    events = await asyncio.to_thread(load_media_events, token)
    return {"me": user, "events": events}


@router.post("/media-event")
async def post_media_event(token: str, request: Request):
    """Record a view or save on the other spouse's chat video message. Metadata only."""
    user, chat, people = await _couple(request, token)
    body = await _body(request)
    message_id = body.get("message_id")
    if isinstance(message_id, bool) or not isinstance(message_id, int) or not (1 <= message_id <= 2**53):
        raise HTTPException(status_code=422, detail="message_id must be a positive integer.")
    action = body.get("action")
    if action not in MEDIA_ACTIONS:
        raise HTTPException(status_code=422, detail="action must be view or save.")
    author = await asyncio.to_thread(private_chat_messages.author, token, message_id)
    if author is None:
        raise HTTPException(status_code=404, detail="No such message.")
    if author == user:
        return {"recorded": False, "notified": False, "event": None}
    entry, meta = await asyncio.to_thread(record_media_event, token, message_id, action)
    notified = await _tell_spouse_media(token, chat, user, people, message_id, meta)
    return {"recorded": True, "notified": notified, "event": entry}


@router.get("/gallery-stats")
async def get_gallery_stats(token: str, request: Request):
    """Per-item view counts and favourites for the couple's private gallery (visible to both, always)."""
    user, _chat, _people = await _couple(request, token)
    raw = await asyncio.to_thread(load_gallery_stats, token)
    return {"me": user, "items": {k: _public_gallery_item(v) for k, v in raw.items()}}


def _gallery_item_id(body: dict[str, Any]) -> str:
    item_id = body.get("item_id")
    if not isinstance(item_id, str) or not _ITEM_ID.match(item_id):
        raise HTTPException(status_code=422, detail="item_id must be a valid item identifier.")
    return item_id


@router.post("/gallery-stats/view")
async def post_gallery_view(token: str, request: Request):
    """Record a gallery item view by the caller (no notice sent)."""
    user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    item_id = _gallery_item_id(body)
    entry = await asyncio.to_thread(record_gallery_view, token, item_id, user)
    return {"item_id": item_id, **_public_gallery_item(entry)}


@router.post("/gallery-stats/favourite")
async def post_gallery_favourite(token: str, request: Request):
    """Set or toggle the caller's favourite flag on a gallery item (no notice sent)."""
    user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    item_id = _gallery_item_id(body)
    fav: bool | None = None
    if "favourite" in body and body["favourite"] is not None:
        if not isinstance(body["favourite"], bool):
            raise HTTPException(status_code=422, detail="favourite must be true or false.")
        fav = body["favourite"]
    entry = await asyncio.to_thread(set_gallery_favourite, token, item_id, user, fav)
    return {"item_id": item_id, **_public_gallery_item(entry)}


@router.post("/test-notice")
async def test_notice(token: str, request: Request):
    """Send a real Beloved push notification to the calling spouse's phone."""
    user, _chat, _people = await _couple(request, token)
    body = beloved_catalog.encouragement_template("test_notice")
    target = notify.link("beloved", section="home")
    sent = await notify.send_many(
        [user],
        lambda person: notify.notice(
            person, "nudge", "Beloved", body,
            link=target, priority=4, tag=f"beloved-test:{token}", kind="nudge",
            actions=[notify.view_action(target)],
            data={"beloved": True, "private": True},
        ),
        kind="nudge",
    )
    return {"delivered": bool(sent)}


@router.get("/calibre-books")
async def calibre_books(token: str, request: Request, q: str = "", limit: int = 25):
    """Search the household Calibre library for a study book, or say why it is unavailable."""
    await _couple(request, token)
    return await beloved_studies.search_books(q=q[:200], limit=max(1, min(limit, 50)))


@router.get("/study-sources")
async def get_study_sources(token: str, request: Request):
    """The books this couple chose for daily studies (never any content)."""
    await _couple(request, token)
    return await asyncio.to_thread(beloved_studies.load_sources, token)


@router.put("/study-sources")
async def put_study_sources(token: str, request: Request):
    """Choose books and turn Calibre book studies on or off for this couple."""
    await _couple(request, token)
    body = await _body(request)
    current = await asyncio.to_thread(beloved_studies.load_sources, token)
    next_sources = dict(current)

    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            raise HTTPException(status_code=422, detail="enabled must be true or false.")
        next_sources["enabled"] = body["enabled"]

    if "books" in body:
        books = body["books"]
        if not isinstance(books, list):
            raise HTTPException(status_code=422, detail="books must be a list.")
        if len(books) > beloved_studies.MAX_STUDY_BOOKS:
            raise HTTPException(status_code=422,
                                detail=f"Choose no more than {beloved_studies.MAX_STUDY_BOOKS} books.")
        chosen: list[dict[str, Any]] = []
        seen: set[int] = set()
        for entry in books:
            book = beloved_studies.clean_book(entry)
            if book is None:
                raise HTTPException(status_code=422,
                                    detail="Each book needs an id, a title and an author field.")
            if book["id"] in seen:
                continue
            seen.add(book["id"])
            chosen.append(book)
        next_sources["books"] = chosen

    for key in ("chapter_index", "section_index"):
        if key not in body:
            continue
        index = body[key]
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise HTTPException(status_code=422, detail="chapter_index must be a whole number from 0.")
        next_sources["chapter_index"] = index

    return await asyncio.to_thread(beloved_studies.save_sources, token, next_sources)


def _study_day(value: Any) -> str:
    if value is None or value == "":
        return datetime.now(household_tz.zoneinfo()).strftime("%Y-%m-%d")
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD.")
    try:
        return time.strftime("%Y-%m-%d", time.strptime(value, "%Y-%m-%d"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD.") from exc


@router.get("/study/today")
async def get_today_study(token: str, request: Request, day: str = ""):
    """Today's cached study, shared identically by both spouses. Never waits on a model."""
    await _couple(request, token)
    return await beloved_studies.today(token, _study_day(day))


@router.post("/study/generate")
async def generate_today_study(token: str, request: Request):
    """Generate (or advance) today's study from a Calibre excerpt, the Bible and the model."""
    await _couple(request, token)
    body = await _body(request)
    advance = body.get("advance", False)
    force = body.get("force", False)
    if not isinstance(advance, bool) or not isinstance(force, bool):
        raise HTTPException(status_code=422, detail="advance and force must be true or false.")
    day = _study_day(body.get("day"))
    # A study for this day may already be queued or running (the model was
    # down when it was asked for); say so instead of starting a second one.
    if await beloved_study_queue.slot_exists(token, day):
        return await beloved_study_queue.request(token, day, advance=advance, force=force)
    if await beloved_study_queue.household_model_down():
        # The study needs the local model, so queue it for when the model is
        # back; the caller keeps polling for the finished study.
        queued = await beloved_study_queue.request(token, day, advance=advance, force=force)
        if queued is not None:
            return queued
    try:
        study = await beloved_studies.generate(token, day, advance=advance, force=force)
    except beloved_studies.StudyUnavailable as exc:
        if not isinstance(exc, beloved_studies.StudyModelUnavailable):
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        # The model could not write the study just now: queue the job for
        # when the model is back, instead of answering with the model problem.
        queued = await beloved_study_queue.request(token, day, advance=advance, force=force)
        if queued is None:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return queued
    return {"study": study}


def _beloved_role(people: dict[str, dict[str, Any]], username: str) -> str:
    person = people.get(username) or {}
    return str(person.get("family_role") or "").strip().lower()


async def _wife_cycle_support(token: str, wife: str) -> dict[str, Any] | None:
    """Fetch the wife's cycle summary from health. Returns only safe summary fields."""
    try:
        from services.config import INTERNAL_SECRET
        from services.gateway.config import HEALTH_SVC
        from services.gateway.main import shared_http_client
    except Exception:
        return None
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{HEALTH_SVC}/cycle",
                headers={
                    "X-Internal-Secret": INTERNAL_SECRET,
                    "X-User-Id": wife,
                    "X-User-Is-Admin": "false",
                    "X-User-Is-Minor": "false",
                },
                timeout=10.0,
            )
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("applicable") or not data.get("enabled"):
        return None
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else None
    if not summary:
        return None
    phase = str(summary.get("phase") or "unknown")
    phase_label = str(summary.get("phase_label") or phase)
    days_until = summary.get("days_until_next_period")
    next_period = summary.get("next_period_start")
    confidence = str(summary.get("confidence") or "low")
    try:
        from services.health import cycle as cycle_mod
        support = cycle_mod.partner_support(phase)
    except Exception:
        support = {"phase": phase, "title": "Being supportive", "tips": []}
    gentle_reminder = None
    if isinstance(days_until, int):
        if days_until == 0:
            gentle_reminder = "Her period may be starting today."
        elif days_until > 0:
            gentle_reminder = f"Her period is likely in {days_until} day{'s' if days_until != 1 else ''}."
        elif days_until < 0:
            gentle_reminder = "Her period may be a little late; be gentle and supportive."
    return {
        "phase": phase,
        "phase_label": phase_label,
        "next_period_start": next_period,
        "days_until_next_period": days_until,
        "confidence": confidence,
        "support": support,
        "gentle_reminder": gentle_reminder,
    }


@router.get("/conflict-repair")
async def conflict_repair(token: str, request: Request):
    """Curated conflict-repair prompts for the couple.

    Couple-only (same sealed boundary as every Beloved route): admins and
    outsiders get the same 404 as a missing chat. The prompts are generic
    curated content, never personal data and never sealed user content.
    """
    await _couple(request, token)
    today = datetime.now(household_tz.zoneinfo()).date()
    return {
        "today": beloved_catalog.conflict_repair_prompt_for_day(today),
        "prompts": beloved_catalog.conflict_repair_prompts(),
    }


@router.get("/cycle-support")
async def cycle_support(token: str, request: Request):
    """Cycle support for the husband; every other couple member hears it is unavailable.

    Outsiders and non-couple chats still hit the sealed boundary: ``_couple``
    gives them the same 404 as every Beloved route. A mother (or any other
    authenticated couple member) is told support is unavailable for her instead
    of getting a 404 on every page load, and never receives cycle data.
    """
    user, chat, people = await _couple(request, token)
    role = _beloved_role(people, user)
    if role != "father":
        return {"available": False, "reason": "not_available"}
    # Find the wife (mother) in this couple.
    wife = None
    for member in chat.get("members", []):
        if member != user and _beloved_role(people, member) == "mother":
            wife = member
            break
    if not wife:
        raise HTTPException(status_code=404, detail=private_chat.NOT_AVAILABLE)
    prefs = await asyncio.to_thread(load_prefs, token)
    wife_prefs = prefs_for(prefs, wife)
    if not bool(wife_prefs.get("cycle_support")):
        return {"available": False, "reason": "not_opted_in"}
    support = await _wife_cycle_support(token, wife)
    if not support:
        return {"available": False, "reason": "no_data"}
    # Build safe, gentle response - never raw logs/symptoms/flow/BBT/notes.
    phase = support["phase"]
    tips = list(support.get("support", {}).get("tips") or [])
    extras = []
    if phase == "menstrual":
        extras = [
            "Offer practical help: a warm drink, a meal, or taking something off her plate.",
            "A simple comfort meal or treat can mean a lot.",
        ]
    elif phase == "follicular":
        extras = [
            "It can be a good time for a shared plan or activity she enjoys.",
            "A light, fresh meal together can be a nice touch.",
        ]
    elif phase == "ovulation":
        extras = [
            "A kind check-in or time together can go a long way.",
            "Keep plans easy and pressure-free.",
        ]
    elif phase == "luteal":
        extras = [
            "Patience, kindness, and helping with the load can mean a lot.",
            "A calm evening or an easy meal can be supportive.",
        ]
    elif phase == "late":
        extras = [
            "Be gentle and avoid commenting on timing; offer quiet support.",
            "If she is worried, encourage care from a clinician.",
        ]
    else:
        extras = ["Ask what would help today and keep it kind and pressure-free."]
    return {
        "available": True,
        "phase": phase,
        "phase_label": support["phase_label"],
        "next_period_start": support["next_period_start"],
        "days_until_next_period": support["days_until_next_period"],
        "confidence": support["confidence"],
        "title": support.get("support", {}).get("title") or "Being supportive",
        "tips": tips,
        "encouragement": extras,
        "meal_ideas": [
            {"label": "Browse recipes", "href": "/recipes"},
            {"label": "Nutrition logging", "href": "/fitness/nutrition"},
        ],
        "gentle_reminder": support.get("gentle_reminder"),
        "disclaimer": "This is general support information, not medical advice.",
    }


@router.get("/encouragement-queue")
async def get_encouragement_queue(token: str, request: Request):
    """The couple's love-language encouragement queue (server-readable, couple-only).

    Entries are stored server-readable (not E2EE-sealed) so the daily
    encouragement picker can deliver them as notifications. Access is restricted
    to the couple by the same guard as every other Beloved route.
    """
    user, _chat, people = await _couple(request, token)
    entries = await asyncio.to_thread(list_encouragement_queue, token)
    out = []
    for e in entries:
        by = str(e.get("by") or "")
        out.append({
            "id": e.get("id"),
            "by": by,
            "by_name": private_chat._display(people.get(by) or {"username": by}),
            "own": by == user,
            "text": e.get("text"),
            "love_language": e.get("love_language"),
            "created_at": e.get("created_at", 0),
            "status": e.get("status"),
            "sent_at": e.get("sent_at"),
            "delivered_to": e.get("delivered_to"),
        })
    return {"me": user, "queue": out, "summary": await asyncio.to_thread(encouragement_queue_summary, token)}


@router.post("/encouragement-queue")
async def post_encouragement_queue(token: str, request: Request):
    """Add a couple-authored encouragement to the queue (delivered by the daily picker)."""
    user, _chat, people = await _couple(request, token)
    body = await _body(request)
    entry = await asyncio.to_thread(
        add_encouragement_entry,
        token,
        user,
        body.get("text"),
        body.get("love_language"),
    )
    return {
        "id": entry.get("id"),
        "by": user,
        "by_name": private_chat._display(people.get(user) or {"username": user}),
        "own": True,
        "text": entry.get("text"),
        "love_language": entry.get("love_language"),
        "created_at": entry.get("created_at", 0),
        "status": entry.get("status"),
        "sent_at": entry.get("sent_at"),
        "delivered_to": entry.get("delivered_to"),
    }


@router.delete("/encouragement-queue/{entry_id}")
async def delete_encouragement_queue_entry(token: str, entry_id: str, request: Request):
    """Remove an encouragement queue entry."""
    user, _chat, _people = await _couple(request, token)
    await asyncio.to_thread(delete_encouragement_entry, token, entry_id, user)
    return {"deleted": entry_id}


# --- Couple Prayer/Devotion Plans -----------------------------------------------
#
# Reading cadence (plan), shared prayer pairs, and anniversary milestones.
# All are couple-readable, couple-writable metadata (never sealed).


@router.get("/plan")
async def get_plan(token: str, request: Request):
    """The couple's reading cadence plan (never any content)."""
    user, _chat, _people = await _couple(request, token)
    plan = await asyncio.to_thread(beloved_studies.load_plan, token)
    return {"me": user, "plan": plan}


@router.put("/plan")
async def put_plan(token: str, request: Request):
    """Update the couple's reading cadence plan."""
    _user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    current = await asyncio.to_thread(beloved_studies.load_plan, token)
    next_plan = dict(current)

    if "cadence" in body:
        cadence = str(body["cadence"]).strip().lower()
        if cadence not in ("daily", "weekdays", "custom"):
            raise HTTPException(status_code=422, detail="cadence must be daily, weekdays, or custom.")
        next_plan["cadence"] = cadence

    if "custom_days" in body:
        days = body["custom_days"]
        if not isinstance(days, list):
            raise HTTPException(status_code=422, detail="custom_days must be a list of integers 0-6.")
        cleaned = sorted({
            d for d in days if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6
        })
        if not cleaned:
            raise HTTPException(status_code=422, detail="custom_days must contain at least one valid day (0-6).")
        next_plan["custom_days"] = cleaned

    for field in ("reminder_hour", "reminder_minute"):
        if field in body:
            val = body[field]
            if isinstance(val, bool) or not isinstance(val, int):
                raise HTTPException(status_code=422, detail=f"{field} must be an integer.")
            if field == "reminder_hour" and not (0 <= val <= 23):
                raise HTTPException(status_code=422, detail="reminder_hour must be 0-23.")
            if field == "reminder_minute" and not (0 <= val <= 59):
                raise HTTPException(status_code=422, detail="reminder_minute must be 0-59.")
            next_plan[field] = val

    if "books" in body:
        books = body["books"]
        if not isinstance(books, list):
            raise HTTPException(status_code=422, detail="books must be a list.")
        chosen: list[dict[str, Any]] = []
        seen: set[int] = set()
        for entry in books:
            book = beloved_studies.clean_book(entry)
            if book is None:
                raise HTTPException(status_code=422, detail="Each book needs an id, a title and an author field.")
            if book["id"] in seen:
                continue
            seen.add(book["id"])
            chapters_per_session = entry.get("chapters_per_session", 1)
            if isinstance(chapters_per_session, bool) or not isinstance(chapters_per_session, int) or chapters_per_session < 1:
                chapters_per_session = 1
            chosen.append({**book, "chapters_per_session": min(chapters_per_session, 10)})
            if len(chosen) >= beloved_studies.MAX_STUDY_BOOKS:
                break
        next_plan["books"] = chosen

    for field in ("current_book_index", "chapter_offset"):
        if field in body:
            val = body[field]
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise HTTPException(status_code=422, detail=f"{field} must be a non-negative integer.")
            next_plan[field] = val

    if "start_date" in body:
        start_date = str(body["start_date"] or "").strip()
        if start_date and not beloved_studies._valid_iso_day(start_date):
            raise HTTPException(status_code=422, detail="start_date must be YYYY-MM-DD.")
        next_plan["start_date"] = start_date

    return await asyncio.to_thread(beloved_studies.save_plan, token, next_plan)


@router.get("/prayer-pairs")
async def get_prayer_pairs(token: str, request: Request):
    """The couple's shared prayer pairs (prompts and answers, never sealed)."""
    user, _chat, people = await _couple(request, token)
    data = await asyncio.to_thread(beloved_studies.load_prayer_pairs, token)
    out = []
    for pair in data["pairs"]:
        by = str(pair.get("by") or "")
        out.append({
            "id": pair.get("id"),
            "title": pair.get("title"),
            "prompt": pair.get("prompt"),
            "by": by,
            "by_name": private_chat._display(people.get(by) or {"username": by}),
            "own": by == user,
            "for": pair.get("for"),
            "created_at": pair.get("created_at", 0),
            "answered_at": pair.get("answered_at"),
            "answers": pair.get("answers", []),
        })
    return {"me": user, "pairs": out, "updated_at": data.get("updated_at", 0)}


@router.post("/prayer-pairs")
async def post_prayer_pair(token: str, request: Request):
    """Add a new shared prayer pair prompt."""
    user, _chat, people = await _couple(request, token)
    body = await _body(request)
    pair = {
        "title": body.get("title"),
        "prompt": body.get("prompt"),
        "by": user,
        "for": body.get("for", "both"),
    }
    try:
        created = await asyncio.to_thread(beloved_studies.add_prayer_pair, token, pair)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    by = created["by"]
    return {
        "id": created.get("id"),
        "title": created.get("title"),
        "prompt": created.get("prompt"),
        "by": by,
        "by_name": private_chat._display(people.get(by) or {"username": by}),
        "own": True,
        "for": created.get("for"),
        "created_at": created.get("created_at", 0),
        "answered_at": created.get("answered_at"),
        "answers": created.get("answers", []),
    }


@router.post("/prayer-pairs/{pair_id}/answer")
async def answer_prayer_pair(token: str, pair_id: str, request: Request):
    """Add an answer to a prayer pair (either spouse can answer)."""
    user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="Answer text is required.")
    answered = await asyncio.to_thread(beloved_studies.answer_prayer_pair, token, pair_id, user, text.strip())
    if not answered:
        raise HTTPException(status_code=404, detail="No such prayer pair.")
    return {"answered": True, "pair": answered}


@router.get("/milestones")
async def get_milestones(token: str, request: Request):
    """The couple's anniversary and special-day milestones (server-side timeline)."""
    user, _chat, _people = await _couple(request, token)
    data = await asyncio.to_thread(beloved_studies.load_milestones, token)
    today = date.today().isoformat()
    for ms in data["milestones"]:
        ms["is_past"] = ms["date"] < today
        ms["is_today"] = ms["date"] == today
        ms["days_until"] = (date.fromisoformat(ms["date"]) - date.today()).days
    return {"me": user, "milestones": data["milestones"], "updated_at": data.get("updated_at", 0)}


@router.post("/milestones")
async def post_milestone(token: str, request: Request):
    """Add a new anniversary/special-day milestone."""
    _user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    milestone = {
        "title": body.get("title"),
        "date": body.get("date"),
        "type": body.get("type", "other"),
        "years": body.get("years"),
        "description": body.get("description"),
    }
    try:
        created = await asyncio.to_thread(beloved_studies.add_milestone, token, milestone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return created


@router.put("/milestones/{ms_id}")
async def put_milestone(token: str, ms_id: str, request: Request):
    """Update a milestone."""
    _user, _chat, _people = await _couple(request, token)
    body = await _body(request)
    updates = {}
    for field in ("title", "date", "type", "years", "description", "celebrated"):
        if field in body:
            updates[field] = body[field]
    updated = await asyncio.to_thread(beloved_studies.update_milestone, token, ms_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="No such milestone.")
    return updated


@router.delete("/milestones/{ms_id}")
async def delete_milestone(token: str, ms_id: str, request: Request):
    """Delete a milestone."""
    _user, _chat, _people = await _couple(request, token)
    deleted = await asyncio.to_thread(beloved_studies.delete_milestone, token, ms_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="No such milestone.")
    return {"deleted": ms_id}


@router.post("/{kind}")
async def add_record(token: str, kind: str, request: Request):
    """Keep one sealed record; ``notify`` tells the other spouse (hearts, notes, prayers, ideas)."""
    user, chat, people = await _couple(request, token)
    if kind not in KINDS:
        raise HTTPException(status_code=404, detail=private_chat.NOT_AVAILABLE)
    body = await _body(request)
    sealed = _sealed(body.get("sealed"))
    record = await asyncio.to_thread(get_store().add, token, kind, user, sealed)
    notified = bool(body.get("notify")) and await _tell_spouse(token, chat, user, people, kind)
    return {**_public(record, user, people), "notified": notified}


@router.put("/{kind}/{record_id}")
async def replace_record(token: str, kind: str, record_id: str, request: Request):
    """Replace a record's sealed contents (marking a prayer prayed for, a date idea done, editing a day)."""
    user, chat, people = await _couple(request, token)
    store = get_store()
    record = store.get(token, kind, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="No such record.")
    if kind in AUTHOR_ONLY and record.get("by") != user:
        raise HTTPException(status_code=403, detail="Only the one who wrote it can change it.")
    body = await _body(request)
    sealed = _sealed(body.get("sealed"))
    updated = await asyncio.to_thread(store.replace, token, record, user, sealed)
    if body.get("notify"):
        notified = await _tell_spouse(token, chat, user, people, kind, updated=True)
        return {**_public(updated, user, people), "notified": notified}
    return _public(updated, user, people)


@router.delete("/{kind}/{record_id}")
async def delete_record(token: str, kind: str, record_id: str, request: Request):
    user, _chat, _people = await _couple(request, token)
    store = get_store()
    record = store.get(token, kind, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="No such record.")
    if kind in AUTHOR_ONLY and record.get("by") != user:
        raise HTTPException(status_code=403, detail="Only the one who wrote it can remove it.")
    store.delete(token, kind, record_id)
    return {"deleted": record_id}

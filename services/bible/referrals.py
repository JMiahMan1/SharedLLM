"""Curated counselor/pastor referral directory (privacy-respecting).

This module serves a read-only directory of public/professional referral
resources (pastoral care, counseling, crisis support). Design choices that
protect privacy:

- The directory is curated content (shipped JSON, replaceable per deployment).
  It contains no user data and never stores user-submitted entries.
- Lookups are stateless: no user identity is accepted, no query is persisted,
  and no per-user history is recorded.
- Responses include a clear disclaimer and crisis guidance so the directory is
  never mistaken for emergency care.
- The data file is the only source of entries; code contains no hardcoded
  contact records.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_FILE = Path(__file__).resolve().parent / "data" / "referrals.json"

DISCLAIMER = (
    "This directory lists public referral resources for information only. "
    "It is not medical, legal, or emergency advice, and listing a resource "
    "does not constitute endorsement or a guarantee of availability. "
    "For an emergency or immediate danger, contact your local emergency number."
)

CRISIS_NOTE = (
    "If you or someone else may be in danger or considering self-harm, "
    "contact local emergency services now or reach a crisis hotline in your country."
)


class ReferralError(ValueError):
    """Raised when the referral directory cannot be read."""


def _normalize(text: str) -> str:
    return " ".join((text or "").casefold().split())


def _load_raw() -> dict[str, Any]:
    if not DATA_FILE.exists():
        raise ReferralError(f"Referral directory data file is missing: {DATA_FILE.name}")
    try:
        payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReferralError(f"Referral directory data file is unreadable: {DATA_FILE.name}") from exc
    if not isinstance(payload, dict):
        raise ReferralError("Referral directory data file must contain a JSON object.")
    categories = payload.get("categories")
    entries = payload.get("entries")
    if not isinstance(categories, list) or not isinstance(entries, list):
        raise ReferralError("Referral directory data file must contain 'categories' and 'entries' lists.")
    return payload


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    return _load_raw()


def reload_directory() -> None:
    """Clear the cached directory (used by tests after swapping data)."""
    _load.cache_clear()


def _category_map() -> dict[str, dict[str, Any]]:
    data = _load()
    out: dict[str, dict[str, Any]] = {}
    for item in data["categories"]:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        if not cid:
            continue
        out[cid] = {
            "id": cid,
            "name": str(item.get("name") or cid),
            "description": str(item.get("description") or ""),
        }
    return out


def _entry_matches(entry: dict[str, Any], q: str, category: str) -> bool:
    if category and str(entry.get("category") or "") != category:
        return False
    if not q:
        return True
    needle = _normalize(q)
    hay = " ".join(
        [
            str(entry.get("name") or ""),
            str(entry.get("description") or ""),
            str(entry.get("category") or ""),
            " ".join(str(t) for t in (entry.get("tags") or []) if isinstance(t, str)),
            str(entry.get("notes") or ""),
            " ".join(str(a) for a in (entry.get("areas") or []) if isinstance(a, str)),
        ]
    )
    return needle in _normalize(hay)


def _public_entry(entry: dict[str, Any], categories: dict[str, dict[str, Any]]) -> dict[str, Any]:
    cat_id = str(entry.get("category") or "")
    cat = categories.get(cat_id)
    return {
        "id": str(entry.get("id") or ""),
        "name": str(entry.get("name") or ""),
        "category": cat_id,
        "category_name": (cat or {}).get("name", cat_id),
        "description": str(entry.get("description") or ""),
        "phone": str(entry.get("phone") or ""),
        "url": str(entry.get("url") or ""),
        "email": str(entry.get("email") or ""),
        "notes": str(entry.get("notes") or ""),
        "languages": [str(x) for x in (entry.get("languages") or []) if isinstance(x, str)],
        "hours": str(entry.get("hours") or ""),
        "areas": [str(x) for x in (entry.get("areas") or []) if isinstance(x, str)],
        "tags": [str(x) for x in (entry.get("tags") or []) if isinstance(x, str)],
        "is_crisis": bool(entry.get("is_crisis", False)),
        "privacy_note": str(entry.get("privacy_note") or ""),
    }


def categories() -> list[dict[str, Any]]:
    cats = _category_map()
    data = _load()
    # preserve file order
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in data["categories"]:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        if cid and cid in cats and cid not in seen:
            ordered.append(cats[cid])
            seen.add(cid)
    return ordered


def list_entries(*, q: str = "", category: str = "") -> list[dict[str, Any]]:
    data = _load()
    cats = _category_map()
    out: list[dict[str, Any]] = []
    for entry in data["entries"]:
        if not isinstance(entry, dict):
            continue
        if not str(entry.get("id") or "").strip():
            continue
        if _entry_matches(entry, q=q, category=category):
            out.append(_public_entry(entry, cats))
    # crisis resources first, then name
    out.sort(key=lambda e: (0 if e["is_crisis"] else 1, e["name"].casefold()))
    return out


def get_entry(entry_id: str) -> dict[str, Any] | None:
    needle = str(entry_id or "").strip()
    if not needle:
        return None
    data = _load()
    cats = _category_map()
    for entry in data["entries"]:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("id") or "").strip() == needle:
            return _public_entry(entry, cats)
    return None


def describe_directory(*, q: str = "", category: str = "") -> dict[str, Any]:
    entries = list_entries(q=q, category=category)
    return {
        "disclaimer": DISCLAIMER,
        "crisis_note": CRISIS_NOTE,
        "privacy": {
            "no_user_tracking": True,
            "no_query_logging": True,
            "no_personal_data_stored": True,
            "directory_scope": "curated public/professional referral resources only",
        },
        "categories": categories(),
        "entries": entries,
        "count": len(entries),
        "filters": {"q": q, "category": category},
    }

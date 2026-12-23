"""Who may see, play and keep a video (docs/VIDEO_APP_PLAN.md, "Safety, kids, and privacy").

The household's rules live in ``services/execution/video_safety.py`` and are
reused here rather than rewritten: safe search is never relaxed for a child or
an unrecognised speaker, 13+ never plays on a shared screen or for a minor,
18+ never plays, the admin blocklist is enforced, and a rating that cannot be
checked is not played.

Two gates, because they cost different amounts:

* **Listing** (feed, search results, a channel's uploads) is screened with the
  cheap rules -- the blocklist against the title and channel, and the age rule
  when the site states a rating. A result that fails is dropped, never shown
  and then refused.
* **Playing and keeping** goes to execution, which re-reads the video's facts
  and refuses anything whose rating it could not check. Nothing plays or is
  downloaded on a listing gate alone.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

from services.execution import video_safety
from services.video import execution_client

log = logging.getLogger("video.safety")


def is_minor(user: dict[str, Any] | None) -> bool:
    """Whether the request comes from a child or teen (the gateway says so)."""
    role = str((user or {}).get("role") or "").lower()
    if role in ("child", "teen"):
        return True
    return bool((user or {}).get("is_minor"))


def age_refused(age_limit: Any, *, minor: bool, shared: bool = True) -> bool:
    """The household age rule for a stated rating (execution.video_safety.age_refused)."""
    return video_safety.age_refused(age_limit, SimpleNamespace(is_minor=minor, user=""), shared=shared)


def blocked(title: str, channel: str, words: list[str]) -> str | None:
    """The blocklist entry a title or channel matches, or None."""
    return video_safety.blocked_by(title, channel, words)


def listing_ok(title: str, channel: str, age_limit: Any, *, words: list[str], minor: bool) -> bool:
    """Whether a result may be listed for this person at all."""
    if blocked(title, channel, words):
        return False
    return not (age_limit is not None and age_refused(age_limit, minor=minor))


def filter_results(results: list[dict[str, Any]], *, words: list[str], minor: bool) -> list[dict[str, Any]]:
    """The search or feed results that pass the listing gate, in order."""
    return [
        r for r in results
        if listing_ok(str(r.get("title") or ""), str(r.get("channel") or ""), r.get("age_limit"),
                      words=words, minor=minor)
    ]


async def screen(url: str, *, user: str = "", minor: bool = False, shared: bool = True) -> dict[str, Any]:
    """The authoritative check execution makes before anything plays or is kept."""
    return await execution_client.screen(url, user=user, is_minor=minor, shared=shared)


async def refusal_message(why: str) -> str:
    """What the app tells the person when a video was refused."""
    return video_safety.refusal_message(why)

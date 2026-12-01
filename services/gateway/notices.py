"""The gateway's phone notices (docs/PUSH.md, Senders).

Jobs that finish while nobody is looking (a song, an improved picture), Raven
missions that finish or wait for an admin, and a newly published app build.
Every notice goes out through ``services.common.notify``; the family safety
buttons live in ``family_safety``.
"""
from __future__ import annotations

import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

import aiohttp

from services.common import notify
from services.common.http import get_client
from services.gateway.config import ALPACA_AUDIO_URL, REDIS_URL

log = logging.getLogger("gateway.notices")

_TIMEOUT = aiohttp.ClientTimeout(total=20)


@asynccontextmanager
async def _redis(r=None):
    """``r`` when the caller has a connection (the worker), else a short one."""
    if r is not None:
        yield r
        return
    import redis.asyncio as redis

    client = redis.from_url(REDIS_URL, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


# --------------------------------------------------------------------- games
#
# Family game play: the score proxy tells the player about a personal best or a
# top rank, and dethrones tell the players they beat a score that is now theirs.


GAME_CATEGORY = "games"


def game_day_key(now: float) -> str:
    """The local day a notice is for (the once-per-day key's day part)."""
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def game_score_encouragement(
    user: str, *, slug: str, title: str, score: int, personal_best: bool, top_rank: bool, now: float = 0.0
) -> dict[str, Any] | None:
    """The warm, encouraging notice owed to the player who just set a personal best or a top rank.

    Kid-first wording, no shame either way: the point is the play, not the score.
    Returns None when the reply says neither, so an ordinary score sends nothing.
    """
    if top_rank:
        notice_title = f"Top of the board in {title}"
        body = f"You scored {score} in {title} and took the top spot on the family board. Way to play!"
    elif personal_best:
        notice_title = f"New high score in {title}"
        body = f"You scored {score} in {title}. That is your personal best - high five!"
    else:
        return None
    target = notify.link("family", tab="games", play=slug)
    return notify.notice(
        user, GAME_CATEGORY, notice_title, body,
        link=target, tag=f"game:{slug}:{user}", once=f"games:score:{user}:{slug}:{game_day_key(now)}",
        kind="game_score", actions=[notify.view_action(target)],
    )


def game_score_rematch(
    user: str, *, slug: str, title: str, score: int, beater: str, now: float = 0.0
) -> dict[str, Any]:
    """The friendly ``<beater> just beat your score in <game> - want a rematch?`` to a dethroned member."""
    body = f"{beater} just beat your score in {title} - want a rematch?"
    target = notify.link("family", tab="games", play=slug)
    return notify.notice(
        user, GAME_CATEGORY, f"{beater} beat your score", body,
        link=target, tag=f"game:{slug}:{user}", once=f"games:score:{user}:{slug}:{game_day_key(now)}",
        kind="game_rematch", actions=[notify.view_action(target)],
    )


def dethroned_members(payload: dict[str, Any] | None, *, beater: str = "") -> list[str]:
    """The family members this score dethroned (the ``dethroned`` list of the arcade's reply).

    Tolerates alpaca not sending the field yet, so an older reply means no dethrone
    and therefore no rematch. Entries are usernames; the person who scored (``beater``)
    is never told of a dethrone they caused themselves.
    """
    raw = (payload or {}).get("dethroned")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for entry in raw:
        name = str(entry.get("username") or entry.get("user") or entry or "").strip().lower() if isinstance(entry, dict) else str(entry or "").strip().lower()
        if not name or name == str(beater or "").strip().lower() or name in out:
            continue
        out.append(name)
    return out


def game_round_worth_a_notice(payload: dict[str, Any] | None) -> bool:
    """Whether the arcade's score reply mentions anything worth a notice (a
    personal best, a top rank, or a dethrone).

    A plain save sends nothing, and callers use this cheap check to skip the
    work (and the family shelf lookup) for the common quiet round.
    """
    if not isinstance(payload, dict):
        return False
    if any(payload.get(key) for key in ("personal_best", "top_rank", "is_top")):
        return True
    try:
        if int(payload.get("rank") or 0) == 1:
            return True
    except (TypeError, ValueError):
        pass
    return dethroned_members(payload) != []


async def game_score_notices(
    *, slug: str, payload: dict[str, Any] | None, user: str, score: int, title: str, now: float = 0.0
) -> int:
    """One score, one round of encouragements: the player's own best, the rematches owed.

    The arcade's reply decides both. A personal best or a top rank tells the player
    something warm (``game_score_encouragement``); a ``dethroned`` list (tolerated
    absent) tells every family member they beat that the dethroned person just scored,
    and they get the friendly rematch question. Returns how many notices went.
    """
    reply = payload if isinstance(payload, dict) else {}
    sent = 0
    personal_best = bool(reply.get("personal_best") or reply.get("top_rank") or reply.get("is_top"))
    top_rank = bool(reply.get("top_rank")) or bool(reply.get("is_top")) or int(reply.get("rank") or 0) == 1
    notice = game_score_encouragement(
        user, slug=slug, title=title, score=score, personal_best=personal_best, top_rank=top_rank, now=now,
    )
    if notice:
        sent += int(await notify.send(notice))
    beater = str(reply.get("beater") or "") or user
    for dethroned in dethroned_members(reply, beater=beater):
        notice = game_score_rematch(dethroned, slug=slug, title=title, score=score, beater=beater, now=now)
        sent += int(await notify.send(notice))
    return sent


# --------------------------------------------------------------------- songs
#
# A song is written on the audio server and takes minutes. The gateway keeps
# each queued song (and who asked) in PENDING_SONGS_KEY and the worker asks
# the audio server about them every SONG_POLL_SECONDS, so the notice arrives
# even when the page that started it is long closed.

PENDING_SONGS_KEY = "jobs:songs:pending"
SONG_POLL_SECONDS = 20
#: A song still unfinished after this is forgotten (the audio server is gone
#: or lost it); the page tells the person what happened.
SONG_GIVE_UP_S = 2 * 3600
#: How long the audio server keeps a finished song.
SONG_KEEP_MINUTES = 30


async def song_started(job_id: str, user: str, prompt: str, r=None) -> None:
    entry = json.dumps({"user": user, "prompt": prompt[:120], "at": time.time()})
    try:
        async with _redis(r) as conn:
            await conn.hset(PENDING_SONGS_KEY, job_id, entry)
    except Exception as e:  # the song still plays on the page; only the notice is lost
        log.warning(f"[songs] could not remember {job_id}: {type(e).__name__}: {e}")


async def song_forgotten(job_id: str, r=None) -> None:
    try:
        async with _redis(r) as conn:
            await conn.hdel(PENDING_SONGS_KEY, job_id)
    except Exception as e:
        log.warning(f"[songs] could not forget {job_id}: {type(e).__name__}: {e}")


def song_notice(user: str, job_id: str, prompt: str) -> dict[str, Any]:
    about = f'"{prompt[:60]}"' if prompt else "Your song"
    return notify.notice(
        user, "jobs", "Your song is ready",
        f"{about} is ready to play. It expires in {SONG_KEEP_MINUTES} minutes, so save or send it before then.",
        link=notify.link("family", tab="create"), tag=f"song:{job_id}", once=f"song:{job_id}",
        actions=[notify.view_action(notify.link("family", tab="create"))],
    )


async def check_songs_once(r, client=None) -> int:
    """Ask the audio server about every pending song; notify the finished
    ones and drop those that failed, were cancelled or are too old."""
    if not ALPACA_AUDIO_URL:
        return 0
    client = client or get_client()
    sent = 0
    for job_id, raw in (await r.hgetall(PENDING_SONGS_KEY) or {}).items():
        try:
            entry = json.loads(raw)
        except (TypeError, ValueError):
            await song_forgotten(job_id, r)
            continue
        try:
            async with client.get(f"{ALPACA_AUDIO_URL}/api/music/jobs/{job_id}", timeout=_TIMEOUT) as resp:
                status = resp.status
                job = await resp.json(content_type=None) if status == 200 else None
        except Exception as e:  # the audio server restarting: ask again next pass
            log.debug(f"[songs] {job_id}: {type(e).__name__}: {e}")
            continue
        state = job.get("status") if isinstance(job, dict) else None
        fresh = time.time() - float(entry.get("at", 0)) < SONG_GIVE_UP_S
        if state == "done":
            if not await notify.send(song_notice(entry.get("user", ""), job_id, entry.get("prompt", "")), client=client):
                continue  # telemetry restarting: tried again, the once key stops a repeat
            sent += 1
        elif fresh and (state in ("queued", "running") or status not in (200, 404)):
            continue  # still being written, or the audio server is having a moment
        # Done, failed, cancelled, gone, or given up on.
        await song_forgotten(job_id, r)
    return sent


# --------------------------------------------------------------- find phone


async def find_phone(user: str, device: str = "phone") -> bool:
    """Ring the person's phone: the watch's Find my phone button.

    Priority 5 on ``family_safety`` because this is how someone finds a lost
    phone; the Android app answers it with the alarm stream and a Stop action.
    ``device`` names what they carry ("tablet"; services/common/device_noun.py).
    """
    return await notify.send(notify.notice(
        user, "family_safety", f"Find my {device}", f"Your {device} is ringing.",
        # The phone is ringing; a tap just opens Jarvis (Stop is on the alarm itself).
        link=notify.link("home"), priority=5, tag="find_phone", kind="find_phone", data={"find_phone": True},
    ))


# ------------------------------------------------------------------ pictures


async def picture_ready(user: str) -> bool:
    """Family > Create's "Make it way better" pass came back with a picture."""
    return await notify.send(notify.notice(
        user, "jobs", "Your picture is ready", "Jarvis finished improving your drawing.",
        link=notify.link("family", tab="create"), tag="picture",
        actions=[notify.view_action(notify.link("family", tab="create"))],
    ))


# -------------------------------------------------------------------- raven


def _summary(result: str, limit: int = 160) -> str:
    text = " ".join(str(result or "").split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def mission_url(mission: dict) -> str:
    return mission_link(mission)["href"]


def mission_link(mission: dict) -> dict[str, Any]:
    """Where a mission's notice opens: its workspace, else the Lab's missions tab."""
    workspace = mission.get("workspace_id")
    if workspace:
        return notify.link("workspaces", select=workspace)
    # A finished mission's notice goes to the Lab's missions tab, on this
    # mission: the tab opens the detail for it (and drops the parameter).
    return notify.link("lab", tab="missions", mission=mission.get("id"))


async def mission_finished(user: str, mission_id: Any, status: str, result: str, workspace_id: str | None) -> bool:
    """Tell the person who started a mission how it ended."""
    if not user:
        return False
    url = mission_link({"id": mission_id, "workspace_id": workspace_id})
    title = f"Mission #{mission_id} finished" if status == "completed" else f"Mission #{mission_id} failed"
    return await notify.send(notify.notice(
        user, "raven", title, _summary(result) or status, link=url, tag=f"mission:{mission_id}",
        once=f"mission:{mission_id}:{status}", actions=[notify.view_action(url)],
    ))


async def mission_needs_approval(mission: dict) -> bool:
    """A proposed fix waits in Raven Ops: every admin can approve or reject it
    from the notification (callbacks ``raven_approve`` / ``raven_reject``)."""
    mission_id = mission.get("id")
    target = mission.get("target_container") or "a service"
    params = {"mission_id": mission_id}
    return await notify.send(notify.notice(
        "@admins", "raven", f"Raven wants to fix {target}",
        _summary(mission.get("error_summary") or mission.get("proposed_mission") or ""),
        # Raven Ops with this mission open; admins only, as the page itself.
        link=notify.link("admin", section="ops", mission=mission_id), priority=4, tag=f"mission:{mission_id}", once=f"mission:{mission_id}:approval",
        actions=[
            notify.callback_action("Approve", "raven_approve", params),
            notify.callback_action("Reject", "raven_reject", params),
            notify.view_action(notify.link("admin", section="ops", mission=mission_id)),
        ],
        audience="parents",
    ))


# -------------------------------------------------------------- app updates

ANNOUNCED_APK_KEY = "app_updates:announced"
#: The newest published APK ({version_code, version_name, notes, published_at});
#: telemetry's missed-update reminder reads it.
LATEST_APK_KEY = "app_updates:latest_apk"


def _human_notes(notes: str | None) -> bool:
    """False for the placeholder notes publishers write when nobody wrote any:
    the default, and CI's "Android build <sha>", which means nothing to a reader."""
    return bool(notes) and notes != "Jarvis OS update" and not notes.startswith("Android build ")


async def app_update_published(version_code: int, version_name: str | None, notes: str, r=None) -> bool:
    """Record a newly published APK; nobody is told yet.

    Every push under ``services/ui`` builds and publishes an APK, so telling
    the whole family at once sent several "is available" notices a day, to
    people whose phones were already up to date. Telemetry's missed-update
    reminder (``services/telemetry/app_updates.py``) reads what is recorded
    here and tells only the people with a phone or tablet still behind, once
    the build has been out a few hours, at most once a day. Returns whether
    this build was new.
    """
    try:
        async with _redis(r) as conn:
            if not await conn.sadd(ANNOUNCED_APK_KEY, str(version_code)):
                return False  # this build was already recorded
            current = await conn.get(LATEST_APK_KEY)
            try:
                current_code = int(json.loads(current or "{}").get("version_code") or 0)
            except (TypeError, ValueError):
                current_code = 0
            if version_code <= current_code:
                return False
            await conn.set(LATEST_APK_KEY, json.dumps({
                "version_code": version_code,
                "version_name": version_name or "",
                "notes": _summary(notes) if _human_notes(notes) else "",
                "published_at": time.time(),
            }))
            return True
    except Exception as e:  # the build is published either way
        log.warning(f"[app-updates] could not record build {version_code}: {type(e).__name__}: {e}")
        return False

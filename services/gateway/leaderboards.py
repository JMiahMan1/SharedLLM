"""Current family game leaderboards for Jarvis game answers.

The journal only holds score events that were actually sent as notices (people
can turn those off), so asking who has the high score from events alone can be
wrong. This reads the arcade's current family board directly and returns a
compact set of standings the model can quote alongside the recent events.
"""
from __future__ import annotations

import logging
from typing import Any

import aiohttp

from services.gateway.config import ALPACA_ARCADE_URL
from services.gateway.http_client import shared_http_client

log = logging.getLogger("gateway.leaderboards")

#: The family shelf's board, not the benchmark "arcade" board.
COLLECTION = "family"
#: Bound the answer: enough to name the leaders, small enough to survive the
#: tool summary's 2000 character cut.
MAX_PLAYERS = 10
MAX_GAMES = 8
MAX_SCORES = 3
TIMEOUT_SECONDS = 10.0

STALE_NOTE = "Current family game standings, read now (not journal events)."


async def _highscores() -> dict[str, Any]:
    """The arcade's current family high scores, or an empty dict when the
    arcade is not configured or cannot answer."""
    if not ALPACA_ARCADE_URL:
        return {}
    try:
        async with shared_http_client() as client, client.get(
            f"{ALPACA_ARCADE_URL}/api/highscores",
            params={"collection": COLLECTION},
            timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS),
        ) as resp:
            if resp.status != 200:
                log.warning("[leaderboards] arcade highscores answered %s", resp.status)
                return {}
            payload = await resp.json(content_type=None)
    except Exception as exc:
        log.warning("[leaderboards] arcade highscores failed: %s", exc)
        return {}
    return payload if isinstance(payload, dict) else {}


def _player_row(player: dict[str, Any]) -> dict[str, Any]:
    return {
        "player": str(player.get("player_id") or ""),
        "initials": str(player.get("initials") or ""),
        "best_score": player.get("best_score"),
    }


def _score_row(score: dict[str, Any]) -> dict[str, Any]:
    return {
        "player": str(score.get("player_id") or ""),
        "initials": str(score.get("initials") or ""),
        "score": score.get("score"),
    }


def _game_rows(games: list[Any], game: str | None) -> list[dict[str, Any]]:
    wanted = str(game or "").strip().lower()
    rows: list[dict[str, Any]] = []
    for item in games:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or "")
        title = str(item.get("title") or "")
        if wanted and wanted not in slug.lower() and wanted not in title.lower():
            continue
        scores = item.get("scores") if isinstance(item.get("scores"), list) else []
        rows.append({
            "slug": slug,
            "title": title,
            "top": [_score_row(s) for s in scores[:MAX_SCORES] if isinstance(s, dict)],
        })
        if len(rows) >= MAX_GAMES:
            break
    return rows


async def family_standings(game: str | None = None) -> dict[str, Any]:
    """Current family standings, compact and marked as read now.

    ``game`` limits the games to those whose slug or title contains it. The
    shape is deliberately small: the tool answer is cut at 2000 characters.
    """
    payload = await _highscores()
    players = payload.get("players") if isinstance(payload.get("players"), list) else []
    games = payload.get("games") if isinstance(payload.get("games"), list) else []
    return {
        "available": bool(payload),
        "collection": COLLECTION,
        "note": STALE_NOTE,
        "players": [_player_row(p) for p in players[:MAX_PLAYERS] if isinstance(p, dict)],
        "games": _game_rows(games, game),
    }

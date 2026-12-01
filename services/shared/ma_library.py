"""Resolve an Audiobookshelf item id to the Music Assistant library URI.

Why this exists
---------------
Music Assistant streams an audiobook itself, through its own Audiobookshelf
provider. It is *not* a generic URL player: handing it an HLS URL (which is
what the gateway proxy produces) makes it store the URL as if it were a track
title: the player then reports ``media_title`` of ``"1?user=...&mt=..."`` and
never plays anything. MA only accepts its own library URI, which is

    library://audiobook/<numeric MA item id>

and that numeric id is *not* the Audiobookshelf UUID. It is only obtainable from
MA's ``music/search`` response, whose items carry ``provider_mappings`` pairing
each library URI back to its upstream ``provider_domain``/``provider_id``. The
Home Assistant service surface strips that field, so the lookup has to go over
MA's own JSON-RPC; see ``docs/MEDIA_UPSTREAM_API_NOTES.md``.

This module is the single resolver for that mapping. Both the HA-entity path in
``services/execution/handlers/audiobookshelf.py`` and the browser's native-MA
path in the gateway use it, so there is exactly one implementation of "which MA
URI is this book?".

Design notes
------------
* Failure is always explicit. A miss returns a message naming the item and the
  search terms, never a guessed URI and never a silent fallback to a raw URL,
  because a fallback reproduces the exact bug this module exists to fix.
* ``websockets`` is used rather than an MA HTTP call because ``music/search``
  is the only command that returns ``provider_mappings``, and MA serves it over
  the WS JSON-RPC socket. (``POST {ma}/api`` works too, but the WS path is the
  one the repo already uses everywhere else, so this stays consistent.)
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass

log = logging.getLogger("shared.ma_library")

# MA closes the socket if the client goes quiet, so keep the same keepalive the
# gateway's ma-jsonrpc proxy uses (gateway/main.py). Passing ping_interval=None
# makes MA hang up immediately.
WS_PING_INTERVAL = 15
WS_PING_TIMEOUT = 10
WS_OPEN_TIMEOUT = 15
WS_CALL_TIMEOUT = 15
# ABS cold-transcode/MA index latency. The HA-side play_media budget is 60s.
CONNECT_ATTEMPTS = 2
CONNECT_RETRY_DELAY = 2.0


class MALibraryLookupError(RuntimeError):
    """A Music Assistant library URI could not be resolved.

    ``reason`` is a short machine-ish tag for callers that want to branch, and
    the message carries the operator-facing detail.
    """

    def __init__(self, message: str, reason: str = "unresolved") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class ResolvedAudiobook:
    """An ABS item mapped onto MA's library namespace."""

    abs_item_id: str
    ma_uri: str
    title: str


def _ws_base_url(mass_url: str) -> str:
    """Convert an MA base URL into a ws:// JSON-RPC endpoint."""
    base = mass_url.strip().rstrip("/")
    if not base:
        raise MALibraryLookupError(
            "Music Assistant URL is not configured; cannot resolve a library URI.",
            reason="no_mass_url",
        )
    if base.startswith("https://"):
        base = "wss://" + base[len("https://"):]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://"):]
    if not base.startswith(("ws://", "wss://")):
        raise MALibraryLookupError(
            f"Music Assistant URL '{mass_url}' is not an http(s) or ws(s) URL.",
            reason="bad_mass_url",
        )
    return f"{base}/ws"


def _message_id() -> str:
    return uuid.uuid4().hex


async def _rpc(ws, command: str, args: dict, timeout: float = WS_CALL_TIMEOUT):
    """Send one JSON-RPC command and return its ``result``.

    Raises MALibraryLookupError on any error frame, missing frame, or timeout;
    MA answers with ``{"error_code": n, "error": "..."}`` rather than closing,
    so a caller that ignores errors would otherwise treat the reply as success.
    """
    msg_id = _message_id()
    await ws.send(json.dumps({"message_id": msg_id, "command": command, "args": args}))

    async def _read_result():
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8", "replace")
            try:
                frame = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(frame, dict):
                continue
            # Server-initiated notifications (player_state, server_info, ...) carry
            # no message_id; skip them rather than mistaking one for our reply.
            if frame.get("message_id") != msg_id:
                continue
            if frame.get("error_code"):
                raise MALibraryLookupError(
                    f"Music Assistant rejected '{command}' "
                    f"(error_code {frame['error_code']}): {frame.get('error')}",
                    reason=f"ma_error_{frame['error_code']}",
                )
            return frame.get("result")

    return await _read_result()


def _iter_candidates(payload) -> list[dict]:
    """Flatten every item dict in a music/search payload.

    MA keys results by media type (``tracks``, ``albums``, ``audiobooks``, ...).
    Only ``audiobooks``/``podcast_episodes`` can ever carry an
    ``audiobookshelf`` provider mapping, but walking the whole payload costs
    nothing and avoids silently missing a renamed group.
    """
    items: list[dict] = []
    if not isinstance(payload, dict):
        return items
    for value in payload.values():
        if isinstance(value, list):
            items.extend(v for v in value if isinstance(v, dict))
        elif isinstance(value, dict):
            # Some commands nest a single result object.
            items.append(value)
    return items


def _allowed_abs_instances(auth_result) -> list[str] | None:
    """Audiobookshelf provider instances permitted by the MA user's ``provider_filter``.

    Returns:
    * ``None`` when the MA user has no ``provider_filter`` (or the server did not return one).
    * ``[]`` when the MA user has a non-empty ``provider_filter`` containing *no*
      Audiobookshelf instance (so we must refuse to match or query another user's ABS).
    * ``["audiobookshelf--..."]`` when scoped to specific ABS instance(s).
    """
    if not isinstance(auth_result, dict):
        return None
    user = auth_result.get("user")
    if not isinstance(user, dict):
        return None
    raw_filter = user.get("provider_filter")
    if not isinstance(raw_filter, list) or not raw_filter:
        return None
    return [
        str(p).strip()
        for p in raw_filter
        if isinstance(p, str) and str(p).strip().lower().startswith("audiobookshelf")
    ]


def _match_by_abs_id(
    items: list[dict],
    abs_item_id: str,
    *,
    allowed_instances: list[str] | None = None,
) -> dict | None:
    """The first item MA reports as backed by *this* Audiobookshelf item.

    Matches books and podcasts alike; both carry the ABS id in
    ``provider_mappings``. An empty ``abs_item_id`` matches nothing; guessing the
    first available item would hand MA a URI for the wrong media. When
    ``allowed_instances`` is set (from the caller's MA ``provider_filter``),
    only mappings belonging to those ABS provider instances may match.
    """
    target = (abs_item_id or "").strip().lower()
    if not target:
        return None
    allowed = None if allowed_instances is None else {i.strip().lower() for i in allowed_instances if i.strip()}
    if allowed is not None and not allowed:
        return None
    for item in items:
        mappings = item.get("provider_mappings")
        if not isinstance(mappings, list):
            continue
        for mapping in mappings:
            if not isinstance(mapping, dict):
                continue
            if str(mapping.get("provider_domain", "")).strip().lower() != "audiobookshelf":
                continue
            if allowed is not None:
                inst = str(mapping.get("provider_instance") or "").strip().lower()
                if inst not in allowed:
                    continue
            if str(mapping.get("item_id", "")).strip().lower() != target:
                continue
            if mapping.get("available") is False:
                # Present in MA's index but not currently playable. Skip so a
                # later healthy candidate can win, and so we never hand MA a URI
                # for media it cannot fetch.
                continue
            return item
    return None


#: The kinds of item MA's Audiobookshelf provider serves at the item level.
_ABS_PROVIDER_MEDIA_TYPES = ("audiobook", "podcast")


async def _from_abs_provider(
    ws,
    abs_item_id: str,
    *,
    allowed_instances: list[str] | None = None,
) -> ResolvedAudiobook | None:
    """Look an ABS item up through MA's Audiobookshelf provider, not its library.

    ``audiobookshelf://<type>/<abs id>`` (or ``audiobookshelf--<instance>://<type>/<abs id>``
    when scoped by ``provider_filter``) names the item by its upstream id, so
    there is nothing to guess: MA either has it (with a provider mapping for
    exactly this id) or answers an error. A found item is added to MA's library
    (``music/library/add_item``, what MA's own sync would do) so the caller gets
    the usual ``library://`` URI; if that add fails, the provider URI MA just
    returned is played instead, which ``player_queues/play_media`` accepts.
    Returns None when the provider does not know the item either.
    """
    if allowed_instances is not None:
        if not allowed_instances:
            return None
        provider_prefixes = list(allowed_instances)
    else:
        provider_prefixes = ["audiobookshelf"]

    for prefix in provider_prefixes:
        for media_type in _ABS_PROVIDER_MEDIA_TYPES:
            try:
                item = await _rpc(ws, "music/item_by_uri", {"uri": f"{prefix}://{media_type}/{abs_item_id}"})
            except MALibraryLookupError as e:
                log.info("[ma_library] ABS provider %s has no %s %s: %s", prefix, media_type, abs_item_id, e)
                continue
            if not isinstance(item, dict) or _match_by_abs_id([item], abs_item_id, allowed_instances=allowed_instances) is None:
                continue
            provider_uri = str(item.get("uri") or "").strip()
            name = str(item.get("name") or "").strip()
            try:
                added = await _rpc(ws, "music/library/add_item", {"item": provider_uri})
            except MALibraryLookupError as e:
                log.warning("[ma_library] Could not add %s to Music Assistant's library: %s", provider_uri, e)
                added = None
            library_uri = str((added or {}).get("uri") or "").strip() if isinstance(added, dict) else ""
            if library_uri.startswith("library://"):
                log.info("[ma_library] Added ABS item %s to Music Assistant's library as %s", abs_item_id, library_uri)
                return ResolvedAudiobook(abs_item_id=abs_item_id, ma_uri=library_uri, title=str(added.get("name") or name).strip())
            if provider_uri.startswith("audiobookshelf"):
                log.info("[ma_library] Playing ABS item %s by its provider URI %s", abs_item_id, provider_uri)
                return ResolvedAudiobook(abs_item_id=abs_item_id, ma_uri=provider_uri, title=name)
    return None


async def _resolve_once(
    mass_url: str,
    mass_token: str,
    abs_item_id: str,
    title: str,
    limit: int,
) -> ResolvedAudiobook:
    from websockets.asyncio.client import connect

    ws_url = _ws_base_url(mass_url)
    # MA authenticates from the query token *and* an explicit auth frame; the
    # frame alone is enough but the query param is what the gateway proxy sends
    # and costs nothing.
    sep = "&" if "?" in ws_url else "?"
    async with connect(
        f"{ws_url}{sep}token={mass_token}",
        ping_interval=WS_PING_INTERVAL,
        ping_timeout=WS_PING_TIMEOUT,
        open_timeout=WS_OPEN_TIMEOUT,
    ) as ws:
        auth_result = await _rpc(ws, "auth", {"token": mass_token})
        allowed_abs = _allowed_abs_instances(auth_result)
        result = await _rpc(
            ws,
            "music/search",
            {
                "search_query": title,
                "limit": limit,
                "config": {"providers": ["library"]},
            },
        )
        items = _iter_candidates(result)
        match = _match_by_abs_id(items, abs_item_id, allowed_instances=allowed_abs)
        if match is None:
            # Not in MA's library *index* yet. MA only re-reads Audiobookshelf on
            # its periodic library sync, so a book added to ABS since then is
            # missing for hours (live, 2026-11-21: "Wild at Heart" was added at
            # 19:08, MA's library still had 193 of ABS's 199 books, and the
            # player could not start it). MA's ABS provider can still look the
            # item up by its ABS id, so ask it directly and add it to the library.
            fresh = await _from_abs_provider(ws, abs_item_id, allowed_instances=allowed_abs)
            if fresh is not None:
                return fresh

    if match is None:
        raise MALibraryLookupError(
            f"Music Assistant does not have Audiobookshelf item {abs_item_id} "
            f"in its library (searched {title!r}, {len(items)} result(s)). "
            "Add the library to Music Assistant, or pick the book from the "
            "Media Assistant library list so the right item is used.",
            reason="not_in_ma_library",
        )
    ma_uri = (match.get("uri") or "").strip()
    if not ma_uri.startswith("library://"):
        raise MALibraryLookupError(
            f"Music Assistant returned non-library URI {ma_uri!r} for "
            f"audiobookshelf item {abs_item_id}; refusing to play it.",
            reason="unexpected_uri",
        )
    return ResolvedAudiobook(
        abs_item_id=abs_item_id,
        ma_uri=ma_uri,
        title=(match.get("name") or title or "").strip(),
    )


async def resolve_audiobook_uri(
    mass_url: str,
    mass_token: str,
    abs_item_id: str,
    title: str,
    *,
    limit: int = 10,
) -> ResolvedAudiobook:
    """Map an Audiobookshelf item id to the MA library URI that plays it.

    Works for books (``library://audiobook/<n>``) and podcasts
    (``library://podcast/<n>``) alike; MA carries the ABS id in each item's
    ``provider_mappings``, so the id is the reliable key for both. MA does *not*
    index individual podcast episodes (a search for an episode title returns
    nothing, and ``library://podcast/<n>?episode=<i>`` is rejected), so an episode
    resolves to its parent podcast and MA picks the episode.

    Raises MALibraryLookupError when MA is unreachable, not configured, or does
    not know the item. Never returns a guessed or raw-URL fallback.
    """
    if not mass_token:
        raise MALibraryLookupError(
            "Music Assistant token is not configured; cannot resolve a library URI.",
            reason="no_mass_token",
        )
    abs_item_id = (abs_item_id or "").strip()
    if not abs_item_id:
        raise MALibraryLookupError(
            "An Audiobookshelf item id is required to resolve a Music Assistant URI.",
            reason="no_abs_item_id",
        )
    # A blank title makes MA's search match nothing; fall back to the id, which
    # MA also indexes for audiobookshelf items.
    query = (title or "").strip() or abs_item_id
    if not query:
        raise MALibraryLookupError(
            "A title or item id is required to search the Music Assistant library.",
            reason="no_search_query",
        )

    last_error: Exception | None = None
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            return await _resolve_once(mass_url, mass_token, abs_item_id, query, limit)
        except MALibraryLookupError:
            # A *lookup* miss will not fix itself on retry. Only transport-level
            # failures are worth a second attempt.
            raise
        except Exception as exc:  # reported, never swallowed
            last_error = exc
            log.warning(
                "[ma_library] attempt %s/%s failed for %s: %s",
                attempt, CONNECT_ATTEMPTS, abs_item_id or query, exc,
            )
            if attempt < CONNECT_ATTEMPTS:
                await asyncio.sleep(CONNECT_RETRY_DELAY)

    raise MALibraryLookupError(
        f"Could not reach Music Assistant to resolve {abs_item_id or query!r}: {last_error}",
        reason="mass_unreachable",
    ) from last_error

async def list_podcast_episodes(
    mass_url: str,
    mass_token: str,
    abs_item_id: str,
    title: str,
) -> list[dict]:
    """The episodes of an Audiobookshelf podcast, newest first, each with the
    URI Music Assistant plays it by.

    Episodes are not in MA's library index (see ``resolve_audiobook_uri``), but
    ``music/podcasts/podcast_episodes`` lists them for the library podcast with
    provider URIs (``audiobookshelf--<instance>://podcast_episode/<podcast>
    <episode>``), which ``player_queues/play_media`` accepts. Only such episode
    URIs are returned; anything else is dropped rather than handed to a player.
    """
    from websockets.asyncio.client import connect

    podcast = await resolve_audiobook_uri(mass_url, mass_token, abs_item_id, title)
    kind, _, library_id = podcast.ma_uri.removeprefix("library://").partition("/")
    if kind != "podcast" or not library_id:
        raise MALibraryLookupError(
            f"Audiobookshelf item {abs_item_id} is not a podcast in Music Assistant ({podcast.ma_uri}).",
            reason="not_a_podcast",
        )
    ws_url = _ws_base_url(mass_url)
    sep = "&" if "?" in ws_url else "?"
    async with connect(
        f"{ws_url}{sep}token={mass_token}",
        ping_interval=WS_PING_INTERVAL,
        ping_timeout=WS_PING_TIMEOUT,
        open_timeout=WS_OPEN_TIMEOUT,
    ) as ws:
        auth_result = await _rpc(ws, "auth", {"token": mass_token})
        allowed_abs = _allowed_abs_instances(auth_result)
        result = await _rpc(
            ws,
            "music/podcasts/podcast_episodes",
            {"item_id": library_id, "provider_instance_id_or_domain": "library"},
        )

    allowed_prefixes = (
        tuple(f"{inst.lower()}://" for inst in allowed_abs)
        if allowed_abs is not None
        else None
    )
    episodes: list[dict] = []
    for item in result if isinstance(result, list) else []:
        if not isinstance(item, dict):
            continue
        uri = str(item.get("uri") or "").strip()
        if "://podcast_episode/" not in uri or not uri.startswith("audiobookshelf"):
            continue
        if allowed_prefixes is not None and not uri.lower().startswith(allowed_prefixes):
            continue
        episodes.append({
            "uri": uri,
            "name": str(item.get("name") or "").strip(),
            "duration": item.get("duration"),
            # MA reports an episode's publish time (epoch ms) as its position.
            "published": item.get("position"),
            "fully_played": item.get("fully_played"),
            "resume_position_ms": item.get("resume_position_ms"),
        })
    episodes.sort(key=lambda e: e["published"] or 0, reverse=True)
    return episodes

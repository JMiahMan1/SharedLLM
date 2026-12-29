# services/execution/handlers/audiobookshelf.py
"""
Audiobookshelf (ABS) handler: search, play, resume, and track audiobook progress.
Integrates with Home Assistant media_player for playback on any supported device.
"""
import asyncio
import logging
import re
from datetime import datetime

from services.common import chapter_numbers, ma_identity
from services.common.media_titles import (
    MATCH_THRESHOLD,
    NEAR_EXACT,
    clean_title,
    series_position_score,
    series_query,
    title_score,
)
from services.execution import abs_client, abs_podcasts, abs_session_state, ha_client, media_vocabulary
from services.execution.schemas import AudiobookshelfRequest, ExecutionResult
from services.shared import ma_library
from services.shared.ma_player import is_music_assistant_player

log = logging.getLogger("execution.audiobookshelf")

#: Actions that place or follow playback on the entity. The target is resolved
#: once here so the ABS session, the player call and a later resume all agree
#: on the entity that can actually play (playback_target.py).
_PLAYBACK_ACTIONS = frozenset({"play", "play_by", "play_podcast_episode", "resume"})


async def handle_audiobookshelf(req: AudiobookshelfRequest) -> ExecutionResult:
    ctx = req.user_context
    abs_url, abs_key, username, password = abs_client.resolve_abs_credentials(ctx)
    if not abs_url:
        return ExecutionResult(
            status="FAILURE",
            message="Audiobookshelf URL not configured.",
            service="audiobookshelf",
        )
    had_filed_key = bool(abs_key)
    if username and password and not abs_key:
        # A filed token is the credential an administrator minted for this household,
        # so a login is only the way in when there is no token at all. A stored
        # password can go stale without anyone noticing (the account's password was
        # changed elsewhere), and trying it first turned every request into a 401 in
        # the log before the working key was used.
        fresh = await abs_client.abs_login(abs_url, username, password)
        if fresh:
            abs_key = fresh
        else:
            log.warning(
                "[abs] Could not log in to Audiobookshelf as %s; continuing with the stored API key. "
                "If requests start failing with 401, check the ABS username/password.",
                username,
            )
    if username and password and not had_filed_key and abs_key:
        # Sessions started for this request can log in again if their token expires mid-listen.
        abs_session_state.current_relogin.set(
            lambda: abs_client.abs_login(abs_url, username, password, force=True)
        )
    if not abs_key:
        return ExecutionResult(
            status="FAILURE",
            message="Audiobookshelf API key or username/password not configured.",
            service="audiobookshelf",
        )

    # Resolve a room/device name to a player when no entity was pinned (voice satellite room).
    # Never invent an entity id.
    if not req.entity_id and getattr(req, "device_name", None):
        try:
            from . import media as _media
            req.entity_id = await _media.resolve_room_player(ctx, req.device_name, "music")
        except Exception as exc:
            log.warning(f"[abs] could not resolve device_name {req.device_name!r}: {exc}")
            req.entity_id = None
    if not req.entity_id and getattr(req, "device_name", None) and req.action in _PLAYBACK_ACTIONS:
        return ExecutionResult(
            status="FAILURE",
            message=f"I couldn't find a speaker in {req.device_name}.",
            service="audiobookshelf",
        )

    # Where playback lands: an announcement-only target (a satellite's TTS
    # player) is mapped to the playable entity that shares its device, so the
    # session is stored for -- and playback and resume act on -- the player
    # that can actually play. A target with no playable sibling fails clearly;
    # it never falls back to another room's speaker.
    if req.entity_id and req.action in _PLAYBACK_ACTIONS:
        try:
            from services.execution import playback_target

            resolution = await playback_target.resolve_request_target(req)
            if resolution is not None:
                resolution.log(tag="abs/target")
                req.entity_id = resolution.entity_id
        except playback_target.TargetUnusable as e:
            return ExecutionResult(status="FAILURE", message=str(e), service="audiobookshelf")
        except Exception as e:
            log.warning(f"[abs] playback target mapping skipped for '{req.entity_id}': {e}")

    action = req.action
    log.info(f"[abs] action={action} query={req.query} book_id={req.book_id}")

    try:
        if action == "search":
            return await _handle_search(abs_url, abs_key, req)

        elif action == "play":
            return await _handle_play(abs_url, abs_key, req)

        elif action == "play_by":
            return await _handle_play_by(abs_url, abs_key, req)

        elif action == "list_by":
            return await _handle_list_by(abs_url, abs_key, req)

        elif action == "play_podcast_episode":
            return await _handle_play_podcast_episode(abs_url, abs_key, req)

        elif action == "resume":
            return await _handle_resume(abs_url, abs_key, req)

        elif action == "progress":
            return await _handle_progress(abs_url, abs_key, req)

        elif action == "libraries":
            return await _handle_libraries(abs_url, abs_key)

        elif action == "list":
            return await _handle_list(abs_url, abs_key, req)

        elif action == "get_book":
            return await _handle_get_book(abs_url, abs_key, req)

        elif action == "last_played":
            return await _handle_last_played(abs_url, abs_key)

        elif action == "update_progress":
            return await _handle_update_progress(abs_url, abs_key, req)

        elif action == "podcasts":
            return await _handle_podcasts(abs_url, abs_key)

        elif action == "podcast_auto_download":
            return await _handle_podcast_auto_download(abs_url, abs_key, req)

        elif action == "users":
            return await _handle_users(abs_url, abs_key)

        elif action == "user_create":
            return await _handle_user_create(abs_url, abs_key, req)

        elif action == "user_update":
            return await _handle_user_update(abs_url, abs_key, req)

        return ExecutionResult(
            status="FAILURE",
            message=f"Action '{action}' not supported.",
            service="audiobookshelf",
        )

    except Exception as e:
        log.error(f"[abs] Error: {e}")
        return ExecutionResult(
            status="FAILURE",
            message=f"Audiobookshelf error: {e}",
            service="audiobookshelf",
        )


async def _handle_update_progress(abs_url: str, abs_key: str, req) -> ExecutionResult:
    """PATCH playback progress for an item or one of its podcast episodes."""
    if not req.item_id:
        return ExecutionResult(status="FAILURE", message="item_id is required for update_progress.", service="audiobookshelf")
    if req.current_time is None or req.duration is None:
        return ExecutionResult(status="FAILURE", message="current_time and duration are required for update_progress.", service="audiobookshelf")
    result = await abs_client.update_progress(
        abs_url,
        abs_key,
        req.item_id,
        req.current_time,
        req.duration,
        is_complete=bool(req.is_finished),
        episode_id=req.episode_id,
    )
    if isinstance(result, dict) and result.get("error"):
        return ExecutionResult(
            status="FAILURE",
            message=f"Failed to save progress: {result['error']}",
            service="audiobookshelf",
        )
    return ExecutionResult(
        status="SUCCESS",
        message="Progress saved",
        service="audiobookshelf",
        detail={
            "item_id": req.item_id,
            "episode_id": req.episode_id,
            "current_time": req.current_time,
            "duration": req.duration,
            "is_finished": bool(req.is_finished),
        },
    )


def _is_unplayable_abs_book(item: dict) -> bool:
    """True when an ABS book item cannot be played as audio (missing, invalid, or ebook-only)."""
    if not isinstance(item, dict):
        return True
    if item.get("isMissing") is True or item.get("isInvalid") is True:
        return True
    media = item.get("media") if isinstance(item.get("media"), dict) else {}
    duration = media.get("duration") or 0
    if "numAudioFiles" in media and media.get("numAudioFiles") == 0 and not duration:
        return True
    return (
        "audioFiles" in media
        and isinstance(media.get("audioFiles"), list)
        and len(media["audioFiles"]) == 0
        and not duration
    )


def _series_entries(item: dict) -> list[tuple[str, int | float | None]]:
    """Series name and position pairs from an Audiobookshelf item's metadata."""
    meta = (item.get("media") or {}).get("metadata") or {}
    entries: list[tuple[str, int | float | None]] = []

    def _position(raw) -> int | float | None:
        m = re.search(r"\d+(?:\.\d+)?", str(raw or ""))
        if not m:
            return None
        value = float(m.group(0))
        return int(value) if value.is_integer() else value

    for entry in meta.get("series") or []:
        if not isinstance(entry, dict):
            continue
        inner = entry.get("series") if isinstance(entry.get("series"), dict) else {}
        name = str(inner.get("name") or entry.get("name") or "").strip()
        position = _position(entry.get("position") if entry.get("position") is not None
                             else entry.get("sequence") if entry.get("sequence") is not None
                             else inner.get("position"))
        if name and (name, position) not in entries:
            entries.append((name, position))
    raw = str(meta.get("seriesName") or "")
    parts = re.split(r",\s*(?=[^,]*#)", raw) if "#" in raw else ([raw] if raw else [])
    for part in parts:
        found = re.search(r"#\s*([\w.\-]+)\s*$", part)
        name = part[: found.start()].strip() if found else part.strip()
        position = _position(found.group(1) if found else None)
        if name and (name, position) not in entries:
            entries.append((name, position))
    return entries


def _catalogue_score(item: dict, query: str) -> float:
    """How well one library book matches a spoken title or series request."""
    meta = (item.get("media") or {}).get("metadata") or {}
    title = str(meta.get("title") or "")
    score = title_score(query, title)
    subtitle = str(meta.get("subtitle") or "")
    if subtitle:
        score = max(score, title_score(query, subtitle, cap=NEAR_EXACT))
    for name, position in _series_entries(item):
        if position is not None:
            score = max(score, series_position_score(query, name, position))
    return score


async def _book_catalogue(abs_url: str, abs_key: str) -> list[dict]:
    """Every playable book in the book library; empty when it cannot be read."""
    try:
        items = await abs_client.get_book_library_items(abs_url, abs_key)
    except Exception as exc:
        log.warning(f"[abs] could not read the book library for local matching: {exc}")
        return []
    if isinstance(items, dict):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("id") and not _is_unplayable_abs_book(item)]


async def _catalogue_matches(abs_url: str, abs_key: str, query: str) -> list[dict]:
    """Library books matching ``query`` by title, subtitle or series position, best first."""
    items = await _book_catalogue(abs_url, abs_key)
    if not items:
        return []
    _learn_names(items)
    scored = [(_catalogue_score(item, query), item) for item in items]
    scored = [(score, item) for score, item in scored if score >= MATCH_THRESHOLD]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _score, item in scored]


async def _handle_search(abs_url: str, abs_key: str, req) -> ExecutionResult:
    if not req.query:
        return ExecutionResult(status="FAILURE", message="Search query is required.", service="audiobookshelf")

    libs_res = await abs_client.get_libraries(abs_url, abs_key)
    if "error" in libs_res:
        return ExecutionResult(status="FAILURE", message=libs_res["error"], service="audiobookshelf")

    libraries = [lib for lib in libs_res.get("libraries", []) if lib.get("id")]
    q = req.query or ""
    search_limit = max(req.limit, 25)

    # BUG-14: server-side search per library, run in parallel; library items
    # are never enumerated (was up to 51x500 items downloaded per query).
    responses = await asyncio.gather(
        *(abs_client.search_library_items(abs_url, abs_key, lib["id"], q, limit=search_limit) for lib in libraries),
        return_exceptions=True,
    )

    book_summaries: list[dict] = []
    podcast_summaries: list[dict] = []
    authors: dict[str, dict] = {}
    seen_ids: set[str] = set()
    matched_author_ids: list[str] = []

    def _unwrap(entry) -> dict | None:
        if isinstance(entry, dict) and isinstance(entry.get("libraryItem"), dict):
            return entry["libraryItem"]
        return entry if isinstance(entry, dict) else None

    def _summary(item: dict) -> dict:
        meta = item.get("media", {}).get("metadata", {})
        title = meta.get("title") or ""
        author = meta.get("authorName") or ""
        narrator = meta.get("narratorName") or ""
        cover = item.get("media", {}).get("coverPath", "")
        if not cover and isinstance(item.get("media", {}).get("cover"), dict):
            cover = item["media"]["cover"].get("path", "")
        return {
            "meta": meta,
            "media": item.get("media", {}),
            "id": item.get("id", ""),
            "title": title,
            "author": author,
            "narrator": narrator,
            "cover": cover,
        }

    def _add_book(item: dict) -> None:
        if _is_unplayable_abs_book(item):
            return
        info = _summary(item)
        if not info["id"] or info["id"] in seen_ids:
            return
        seen_ids.add(info["id"])
        meta, media = info["meta"], info["media"]
        book_summaries.append({
            "id": info["id"],
            "title": info["title"],
            "author": info["author"],
            "narrator": info["narrator"],
            "series": meta.get("seriesName", ""),
            "publishedYear": meta.get("publishedYear", ""),
            "genres": meta.get("genres", []),
            "duration": media.get("duration", 0),
            "duration_formatted": _format_time(media.get("duration", 0)) if media.get("duration") else "",
            "cover": info["cover"],
            "type": "book",
            "source": "library",
        })
        if info["author"] and info["author"].lower() not in authors:
            authors[info["author"].lower()] = {"id": info["author"], "name": info["author"], "type": "author", "source": "library"}

    def _add_podcast(item: dict) -> None:
        info = _summary(item)
        if not info["id"] or info["id"] in seen_ids:
            return
        seen_ids.add(info["id"])
        podcast_summaries.append({
            "id": info["id"],
            "title": info["title"],
            "author": info["author"],
            "description": info["meta"].get("description", ""),
            "cover": info["cover"],
            "type": "podcast",
            "source": "library",
        })

    for lib, resp in zip(libraries, responses, strict=False):
        if isinstance(resp, BaseException):
            log.warning(f"[abs.search] library {lib.get('id')} search failed: {resp}")
            continue
        if not isinstance(resp, dict) or "error" in resp:
            continue
        is_podcast = "podcast" in (lib.get("mediaType") or "").lower()
        if is_podcast:
            entries = list(resp.get("podcast") or []) + list(resp.get("episodes") or [])
            for entry in entries:
                item = _unwrap(entry)
                if item:
                    _add_podcast(item)
            continue
        for entry in resp.get("book") or []:
            item = _unwrap(entry)
            if item:
                _add_book(item)
        # Series matches carry their books with them.
        for series_match in resp.get("series") or []:
            if isinstance(series_match, dict):
                for item in series_match.get("books") or []:
                    if isinstance(item, dict):
                        _add_book(item)
        # Author matches: render chips (Media.tsx re-searches by name) and
        # remember ids so their books can be fetched without a listing call.
        for author in resp.get("authors") or []:
            if not isinstance(author, dict):
                continue
            name = author.get("name") or ""
            author_id = author.get("id") or ""
            if not name:
                continue
            if name.lower() not in authors:
                authors[name.lower()] = {"id": author_id or name, "name": name, "type": "author", "source": "library"}
            if author_id and author_id not in matched_author_ids and len(matched_author_ids) < search_limit:
                matched_author_ids.append(author_id)

    # Author chips re-search by author name; server title search won't match
    # those books, so fetch each matched author's books via
    # GET /api/authors/:id?include=items (parallel, never an /items listing).
    if matched_author_ids:
        author_responses = await asyncio.gather(
            *(abs_client.get_author(abs_url, abs_key, author_id, include="items") for author_id in matched_author_ids),
            return_exceptions=True,
        )
        for author_resp in author_responses:
            if isinstance(author_resp, BaseException) or not isinstance(author_resp, dict) or "error" in author_resp:
                continue
            for item in author_resp.get("libraryItems") or []:
                if isinstance(item, dict):
                    _add_book(item)

    # Audiobookshelf's server search is literal: a numbered series request ("Dork Diaries 4")
    # or a title with a subtitle finds nothing when the metadata stores the number in the series
    # name. Fall back to the same title/series matching used by play and list requests.
    if not book_summaries and (series_query(q)[1] is not None or re.search(r"\d", q)):
        for item in await _catalogue_matches(abs_url, abs_key, q):
            _add_book(item)
            if len(book_summaries) >= req.limit:
                break

    total = len(book_summaries) + len(podcast_summaries) + len(authors)
    options: list[dict] = []
    for book in book_summaries[:5]:
        options.append({
            "label": clean_title(book.get("title") or ""),
            "words": _title_words(book.get("title") or ""),
            "pick": {
                "source": "audiobookshelf", "kind": "audiobook",
                "title": book.get("title") or "", "ident": book.get("id") or "",
                "by": book.get("author") or "", "score": 1.0, "extra": {},
            },
        })
    for podcast in podcast_summaries[: max(0, 5 - len(options))]:
        options.append({
            "label": clean_title(podcast.get("title") or ""),
            "words": _title_words(podcast.get("title") or ""),
            "pick": {
                "source": "audiobookshelf", "kind": "podcast",
                "title": podcast.get("title") or "", "ident": podcast.get("id") or "",
                "by": podcast.get("author") or "", "score": 1.0, "extra": {},
            },
        })
    detail = {
        "books": book_summaries[: req.limit],
        "podcasts": podcast_summaries[: req.limit],
        "authors": list(authors.values())[: req.limit],
        "total": total,
    }
    if options:
        detail["choice"] = {
            "list": len(options) > 3,
            "query": req.query,
            "entity_id": req.entity_id,
            "options": options,
        }
    return ExecutionResult(
        status="SUCCESS",
        message=f"Found {total} result(s) for '{req.query}'.",
        service="audiobookshelf",
        detail=detail,
    )


async def _handle_play(abs_url: str, abs_key: str, req) -> ExecutionResult:
    if not req.entity_id:
        return ExecutionResult(status="FAILURE", message="entity_id is required to play.", service="audiobookshelf")

    if req.book_id:
        book_id = req.book_id
    elif req.query:
        search = await abs_client.search_library(abs_url, abs_key, req.query, limit=1)
        if "error" not in search and not search.get("results"):
            # A numbered series ("Dork Diaries 4") or subtitle is literal for ABS's
            # substring search. Match it against the catalogue by title/series position.
            matches = await _catalogue_matches(abs_url, abs_key, req.query)
            if matches:
                return await _play_book_session(abs_url, abs_key, req, str(matches[0]["id"]))
            # A misheard title or author ("Ginny B. Jones"): the library name it most likely was.
            corrected = await _corrected_book_query(abs_url, abs_key, req.query)
            if corrected:
                kind, name = corrected
                if kind == "author":
                    return await _handle_play_by(abs_url, abs_key, _with(req, author=name, series=None))
                search = await abs_client.search_library(abs_url, abs_key, name, limit=1)
        if "error" in search or not search.get("results"):
            return ExecutionResult(status="FAILURE", message=f"No audiobook found for '{req.query}'.", service="audiobookshelf")
        book = search["results"][0]
        book_id = book.get("id")
        if not book_id:
            return ExecutionResult(status="FAILURE", message=f"Search result for '{req.query}' has no id.", service="audiobookshelf")
    else:
        return ExecutionResult(status="FAILURE", message="book_id or query is required.", service="audiobookshelf")

    return await _play_book_session(abs_url, abs_key, req, book_id)


def _session_chapters(media: dict) -> list[dict]:
    """Chapters in the shape the enhanced transport commands need (ABS seconds)."""
    out: list[dict] = []
    for i, chapter in enumerate(media.get("chapters") or []):
        if not isinstance(chapter, dict):
            continue
        start = chapter.get("start")
        if start is None:
            start = chapter.get("startTime", 0)
        end = chapter.get("end")
        try:
            start = float(start or 0)
        except (TypeError, ValueError):
            start = 0.0
        try:
            end = float(end) if end is not None else None
        except (TypeError, ValueError):
            end = None
        out.append({
            "number": i + 1,
            "title": chapter.get("title", ""),
            "start": start,
            "end": end,
        })
    return out


def _resolve_chapter(chapters: list[dict], wanted: int, book_title: str) -> tuple[dict | None, str]:
    """The chapter a requested number names in this book, or ``(None, why)`` when there is none.

    A chapter is found by the number its own title carries ("Chapter Five: The Key",
    "Ch. 5", "Chapter IV"), never by list position: real books carry front matter
    (introductions, interviews) that shifts every position after it. Only when no
    chapter title carries a number at all is list position the reading, and even then
    front matter is never played as the requested chapter.
    """
    if not chapters:
        return None, (
            f"Chapter {wanted} of '{book_title}' cannot be played: the book has no chapter information."
        )
    titled: dict[int, dict] = {}
    for chapter in chapters:
        number = chapter_numbers.chapter_number_in_title(chapter.get("title") or "")
        if number is not None:
            titled.setdefault(number, chapter)
    if wanted in titled:
        return titled[wanted], ""
    if titled:
        # The book numbers its chapters and the requested one is not among them: list
        # position would land on front matter or on a differently numbered chapter.
        if wanted > max(titled):
            return None, (
                f"Chapter {wanted} is out of range for '{book_title}' "
                f"(its chapters run to {max(titled)})."
            )
        return None, f"Chapter {wanted} was not found in '{book_title}'."
    if 1 <= wanted <= len(chapters):
        entry = chapters[wanted - 1]
        entry_title = entry.get("title") or ""
        if chapter_numbers.is_front_matter_title(entry_title):
            return None, (
                f"Chapter {wanted} of '{book_title}' is not available; "
                f"'{entry_title}' is front matter."
            )
        return entry, ""
    return None, f"Chapter {wanted} is out of range for '{book_title}' ({len(chapters)} chapters)."


def _resume_track(
    current_time: float, audio_tracks: list, fallback_tracks: list, default_index: int
) -> tuple[int, float, float]:
    """Pick the track containing ``current_time`` and the seek inside it.

    ABS playback sessions carry ``currentTime`` (book time) and ``audioTracks``
    with ``startOffset``; the track that contains the position is the one the
    player must be handed, and the seek is relative to that track's start.
    Returns ``(track_index, track_start, seek_position)``.
    """
    if current_time <= 0:
        return default_index, 0.0, 0.0
    candidates = audio_tracks or fallback_tracks or []
    for i, track in enumerate(candidates):
        if not isinstance(track, dict):
            continue
        raw_start = track.get("startOffset")
        if raw_start is None:
            raw_start = track.get("startTime", track.get("start", 0))
        try:
            start = float(raw_start or 0)
        except (TypeError, ValueError):
            start = 0.0
        raw_duration = track.get("duration")
        try:
            end = start + float(raw_duration) if raw_duration is not None else None
        except (TypeError, ValueError):
            end = None
        if start <= current_time and (end is None or current_time < end):
            index = track.get("index")
            if not isinstance(index, int) or index < 1:
                index = i + 1
            return index, start, max(0.0, current_time - start)
    # No offset data: seek within the default track rather than losing the
    # resume point entirely.
    return default_index, 0.0, current_time


async def _play_book_session(abs_url: str, abs_key: str, req, book_id: str) -> ExecutionResult:
    """Start an ABS 2.x playback session for a book and play its first track.

    Live ABS removed /api/items/:id/stream; book audio is now served through a
    session (POST /api/items/{bookId}/play) whose tracks are 1-based, so the
    index comes from the expanded item rather than a guess.

    There are two genuinely different delivery routes, and picking the wrong one
    is why audiobooks appeared to "play" while nothing came out:

    * **Music Assistant players** stream the book themselves, from MA's own
      Audiobookshelf provider. MA is not a URL player; hand it the gateway HLS
      URL and it files the URL as the track *title*, leaving the player idle. It
      needs MA's own ``library://audiobook/<n>`` URI, so this resolves that first.
    * **Everything else** (Roku, Chromecast, DLNA, TVs) can only be handed a URL,
      so it gets the gateway-routed, mt-token-signed HLS URL (Section 7.4). The ABS API
      key is never exposed to the device.

    The ABS session is started either way, because the non-MA route needs it and
    starting it also makes MA's provider warm up.
    """
    item = await abs_client.get_book(abs_url, abs_key, book_id)
    if "error" in item:
        return ExecutionResult(
            status="FAILURE",
            message=f"Could not load audiobook '{book_id}': {item['error']}",
            service="audiobookshelf",
        )

    media = item.get("media") or {}
    title = (media.get("metadata") or {}).get("title") or book_id
    tracks = media.get("tracks") or []
    track_index = tracks[0].get("index") if tracks else None
    if not isinstance(track_index, int) or track_index < 1:
        return ExecutionResult(
            status="FAILURE",
            message=f"Audiobook '{title}' has no playable audio track.",
            service="audiobookshelf",
        )

    # An explicit chapter is resolved before a session starts: a chapter that is not
    # there must fail without playing the book from wherever it was paused.
    wanted = getattr(req, "chapter", None)
    chapter = None
    if wanted:
        chapter, why = _resolve_chapter(_session_chapters(media), int(wanted), title)
        if chapter is None:
            return ExecutionResult(
                status="FAILURE",
                message=why,
                service="audiobookshelf",
                detail={"chapter": int(wanted), "playback": "chapter_not_found"},
            )

    session = await abs_client.start_playback_session(abs_url, abs_key, book_id, None)
    if "error" in session or not session.get("id"):
        return ExecutionResult(
            status="FAILURE",
            message=f"Could not start a playback session for '{title}': {session.get('error', 'unknown')}",
            service="audiobookshelf",
        )

    raw_current = session.get("currentTime")
    try:
        current_time = float(raw_current or 0)
    except (TypeError, ValueError):
        current_time = 0.0
    if chapter is not None:
        # The requested chapter's start replaces the saved position: an explicit
        # chapter request plays that chapter, never wherever the book was paused.
        current_time = float(chapter.get("start") or 0)
    track_index, track_start, seek_position = _resume_track(
        current_time, session.get("audioTracks") or [], tracks, track_index
    )

    stream_url = abs_client.get_session_track_url(session["id"], ctx_user(req), track_index=track_index)
    log.info(
        f"[abs] Book session started: item={book_id} track={track_index} "
        f"session={session['id']} resume={current_time:.1f}s seek={seek_position:.1f}s"
    )
    session_info = {
        "session_id": session["id"],
        "abs_url": abs_url,
        "abs_key": abs_key,
        "item_id": book_id,
        "current_time": current_time,
        "track_start": track_start,
        "duration": float(media.get("duration") or item.get("duration") or 0),
        "chapters": _session_chapters(media),
        "seek_position": seek_position,
    }
    return await _dispatch_stream(
        stream_url, "application/x-mpegurl", req, title,
        abs_item_id=book_id, abs_session=session_info,
        chapter_title=(chapter or {}).get("title") or None,
        chapter_start=current_time if chapter is not None else None,
    )


# How long to wait for a player to actually start moving before calling the
# play a failure. HA service calls return as soon as the *call* is accepted, and
# the accepted call is not the same as playback: an MA player handed an
# unresolvable URL accepts the call and then sits idle forever.
PLAYBACK_VERIFY_ATTEMPTS = 6
PLAYBACK_VERIFY_INTERVAL = 2.0
# States in which a player is doing something with the media we handed it.
PLAYING_STATES = {"playing", "buffering"}
# A title that is really our stream URL means the player treated the URL as
# metadata, the exact MA failure this module works around. Used to explain a
# failed verify instead of reporting a bare "did not start".
_URL_TITLE_MARKERS = ("http://", "https://", "?user=", "&mt=", "abs-session")


def _looks_like_stream_url(value: str | None) -> bool:
    if not value:
        return False
    low = value.lower()
    return any(marker in low for marker in _URL_TITLE_MARKERS)


async def _verify_playback(
    ha_url: str, ha_token: str, entity_id: str, attempts: int | None = None
) -> tuple[bool, str]:
    """Poll a player until it is playing something, and describe why not.

    Returns ``(ok, detail)``. ``detail`` is a short operator-facing explanation
    used in the FAILURE message, so a silent non-start is never reported as
    success.
    """
    # Resolved here rather than as a default argument so the constant stays
    # overridable at call time.
    attempts = PLAYBACK_VERIFY_ATTEMPTS if attempts is None else attempts
    last_state = "unknown"
    last_title = ""
    for attempt in range(attempts):
        state = await ha_client.get_state(ha_url, ha_token, entity_id)
        if state:
            last_state = state.get("state") or "unknown"
            attrs = state.get("attributes") or {}
            last_title = (attrs.get("media_title") or "") if isinstance(attrs, dict) else ""
            if last_state in PLAYING_STATES:
                if _looks_like_stream_url(last_title):
                    # Playing, but of our URL treated as a title: the player has
                    # no media controller for this. Report it rather than pass.
                    return False, (
                        f"player reported playing '{last_title}', which is our stream URL being "
                        "used as the track title; it cannot resolve this media"
                    )
                return True, last_title
        if attempt < attempts - 1:
            await asyncio.sleep(PLAYBACK_VERIFY_INTERVAL)
    if _looks_like_stream_url(last_title):
        return False, (
            f"player never started ({last_state}) and stored our stream URL as its title "
            f"('{last_title}'); it has no media controller for this media"
        )
    return False, f"player never started playing (state stayed '{last_state}')"


async def _dispatch_stream(
    stream_url: str,
    content_type: str,
    req,
    title: str,
    abs_item_id: str | None = None,
    search_title: str | None = None,
    ma_media_kind: str = "audiobook",
    abs_session: dict | None = None,
    chapter_title: str | None = None,
    chapter_start: float | None = None,
) -> ExecutionResult:
    """Send media to a player (power-on, Roku, MA, or direct) and confirm it plays."""
    full_entity_id = ha_client.sanitize_entity_id("media_player", req.entity_id)
    ha_url = ctx_ha_url(req)
    ha_token = ctx_ha_token(req)
    # A new play replaces whatever this player was doing before.
    abs_session_state.forget(full_entity_id)

    state = await ha_client.get_state(ha_url, ha_token, full_entity_id)
    if state and state.get("state") == "off":
        await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", full_entity_id)
        await asyncio.sleep(2)

    # Detect if this is a Roku device; it needs two-step MASS flow
    from . import roku as roku_handler
    is_roku = await roku_handler.is_roku_device(ha_url, ha_token, full_entity_id)

    if is_roku:
        return await _roku_play_audiobook(full_entity_id, stream_url, title, ha_url, ha_token,
                                          user_context=req.user_context)

    # Detect if this is a Music Assistant player
    is_ma = False
    if state:
        is_ma = is_music_assistant_player(
            state.get("attributes", {}), full_entity_id
        )

    if is_ma:
        media_id, ma_note = await _ma_media_id(req, abs_item_id, search_title or title, ma_media_kind)
        if media_id is None:
            return ExecutionResult(
                status="FAILURE",
                message=f"Could not play '{title}' on Music Assistant: {ma_note}",
                service="audiobookshelf",
            )
        log.info(f"[abs] Playing on MA player '{full_entity_id}' via music_assistant.play_media: {media_id}")
        result = await ha_client.call_service(
            ha_url, ha_token,
            "music_assistant", "play_media",
            full_entity_id,
            {
                "media_id": media_id,
                "enqueue": "play",
                # Impersonate this person on the household MA server so the
                # book is filed under (and resumes from) their own provider,
                # not the household account's.
                **ma_identity.act_as(req.user_context),
            },
        )
    else:
        result = await ha_client.call_service(
            ha_url, ha_token,
            "media_player", "play_media",
            full_entity_id,
            {"media_content_id": stream_url, "media_content_type": content_type},
        )

    if not result.get("ok"):
        return ExecutionResult(
            status="FAILURE", message=f"Playback failed: {result.get('error')}", service="audiobookshelf"
        )

    # A 200 from HA only means the service call was accepted. Verify the player
    # actually engaged, so a no-op is reported as a failure with a real reason.
    ok, detail = await _verify_playback(ha_url, ha_token, full_entity_id)
    if ok:
        # Seen playing once is not enough: a refused stream plays for a moment, then stops.
        from services.execution import playback_check

        held, why = await playback_check.confirm_playing(
            lambda eid: ha_client.get_state(ha_url, ha_token, eid), [full_entity_id])
        if held is False:
            ok, detail = False, why
    if not ok:
        log.warning(f"[abs] Playback did not start on '{full_entity_id}': {detail}")
        from services.common.media_titles import clean_title

        player = ((state or {}).get("attributes") or {}).get("friendly_name") or full_entity_id
        return ExecutionResult(
            status="FAILURE",
            message=f"I started {clean_title(title)}, but {player} isn't playing it. I'm looking into it.",
            service="audiobookshelf",
            detail={"playback": "not_started", "reason": detail, "entity_id": full_entity_id},
        )

    # A plain URL player does not resume by itself: after playback is confirmed,
    # move it to the track and position recorded in the ABS session, and keep
    # the session id so pause / stop can write progress back. MA players resume
    # through their own provider (with the person's identity), so skip both.
    if abs_session and not is_ma:
        session_fields = {k: v for k, v in abs_session.items() if k != "seek_position"}
        abs_session_state.remember(full_entity_id, **session_fields)
        seek_position = float(abs_session.get("seek_position") or 0)
        if seek_position > 0:
            seek_result = await ha_client.call_service(
                ha_url, ha_token, "media_player", "media_seek", full_entity_id,
                {"seek_position": seek_position},
            )
            if not seek_result.get("ok"):
                log.warning(f"[abs] Resume seek failed on '{full_entity_id}': {seek_result.get('error')}")
    elif is_ma and chapter_start is not None:
        # MA queues the whole book as one item and resumes from its own saved
        # progress, so an explicit chapter request must move the player to the
        # chapter's start. The queue item begins at the book's 0:00 (MA does not
        # use the ABS session's tracks), so the position is book time as it is.
        seek_result = await ha_client.call_service(
            ha_url, ha_token, "media_player", "media_seek", full_entity_id,
            {"seek_position": chapter_start},
        )
        if not seek_result.get("ok"):
            log.warning(f"[abs] Chapter seek failed on '{full_entity_id}': {seek_result.get('error')}")

    detail = {"playback": "confirmed"}
    chapter_wanted = getattr(req, "chapter", None)
    if chapter_wanted:
        detail["chapter"] = chapter_wanted
    spoken = f"{title}, {chapter_title}" if chapter_title else title
    return ExecutionResult(status="SUCCESS", message=f"Now playing: {spoken}", service="audiobookshelf",
                           detail=detail)


async def _ma_media_id(
    req, abs_item_id: str | None, title: str, kind: str = "audiobook"
) -> tuple[str | None, str]:
    """Get the media_id Music Assistant can actually resolve for this media.

    Returns ``(media_id, note)``; ``media_id`` is None when MA cannot be asked or
    does not know the item, and ``note`` explains why.

    MA only resolves *library items*: a book (``library://audiobook/<n>``) or a
    podcast (``library://podcast/<n>``), and both carry the ABS item id in their
    ``provider_mappings``, so the lookup is by id for both. What MA cannot do is
    address an individual podcast *episode*: a search for any episode title
    returns nothing, and ``library://podcast/<n>?episode=<i>`` is rejected. So a
    podcast resolves to its show and MA chooses the episode.
    """
    mass_url = ctx_mass_url(req)
    mass_token = ctx_mass_token(req)

    if not mass_token:
        from services.common import ma_identity

        return None, (
            f"{ma_identity.unavailable_message(req.user_context)} Or pick a player that is not a "
            "Music Assistant player."
        )
    if not abs_item_id:
        # Only reachable if a caller forgets the id; say so rather than falling
        # back to a title search that would match the wrong thing.
        what = "podcast" if kind == "podcast" else "book"
        return None, (
            f"No Audiobookshelf id was given for this {what}, so Music Assistant's "
            "library cannot be resolved. This is a bug, not a configuration problem."
        )
    try:
        resolved = await ma_library.resolve_audiobook_uri(
            mass_url, mass_token, abs_item_id, title
        )
    except ma_library.MALibraryLookupError as exc:
        return None, str(exc)
    return resolved.ma_uri, ""


def _pick_episode(episodes: list[dict], query: str | None) -> dict:
    """Pick the requested episode (case-insensitive title match) or the latest."""
    eps = [e for e in episodes if isinstance(e, dict) and e.get("id")]
    if not eps:
        return {}
    if query:
        q = query.lower().strip()
        if q:
            for e in eps:
                if q in (e.get("title") or "").lower():
                    return e
    return max(eps, key=lambda e: e.get("publishedAt") or 0)


async def _handle_play_podcast_episode(abs_url: str, abs_key: str, req) -> ExecutionResult:
    """Play a podcast episode through an ABS 2.x playback session.

    Live ABS removed /api/items/:id/stream; audio now comes from a session
    (POST /api/items/:id/play/:episodeId) via /public/session/:sid/track/:i,
    which 302-redirects to an HLS playlist. The device gets a gateway-routed,
    mt-token-signed URL for that playlist (Section 7.4).
    """
    if not req.book_id:
        return ExecutionResult(status="FAILURE", message="book_id (podcast item ID) is required to play an episode.", service="audiobookshelf")
    if not req.entity_id:
        return ExecutionResult(status="FAILURE", message="entity_id is required to play.", service="audiobookshelf")

    item = await abs_client.get_book(abs_url, abs_key, req.book_id)
    if "error" in item:
        return ExecutionResult(status="FAILURE", message=f"Could not load podcast: {item['error']}", service="audiobookshelf")
    episodes = item.get("media", {}).get("episodes") or []

    if req.episode_id:
        episode = next((e for e in episodes if e.get("id") == req.episode_id), None)
        if not episode:
            return ExecutionResult(
                status="FAILURE",
                message=f"Episode '{req.episode_id}' not found on podcast '{req.book_id}'.",
                service="audiobookshelf",
            )
    else:
        episode = _pick_episode(episodes, req.query)
        if not episode:
            return ExecutionResult(
                status="FAILURE",
                message=f"No episodes found for podcast '{req.book_id}'.",
                service="audiobookshelf",
            )

    session = await abs_client.start_playback_session(abs_url, abs_key, req.book_id, episode["id"])
    if "error" in session or not session.get("id"):
        return ExecutionResult(
            status="FAILURE",
            message=f"Could not start a playback session for episode '{episode.get('title') or episode['id']}': {session.get('error', 'unknown')}",
            service="audiobookshelf",
        )

    stream_url = abs_client.get_session_track_url(session["id"], ctx_user(req))
    log.info(f"[abs] Podcast episode session started: item={req.book_id} episode={episode['id']} session={session['id']}")
    # MA maps the *podcast*, not the episode. Verified live: music/search returns
    # 0 results for any episode title, but searching the podcast's own title
    # returns library://podcast/N whose provider_mappings carries this exact ABS
    # podcast item id. So resolve by the podcast id + podcast title.
    #
    # MA has no episode-level URI (`library://podcast/16?episode=0` errors 999),
    # so this starts the show; MA picks the episode. Callers that need a specific
    # episode should use a player that can fetch a URL.
    podcast_title = ((item.get("media") or {}).get("metadata") or {}).get("title")
    return await _dispatch_stream(
        stream_url,
        "application/x-mpegurl",
        req,
        episode.get("title") or "Podcast episode",
        abs_item_id=req.book_id,
        search_title=podcast_title,
        ma_media_kind="podcast",
    )


def _with(req, **changes):
    """A shallow copy of a request-like object with ``changes`` (the media handler passes plain objects)."""
    import copy

    clone = copy.copy(req)
    for key, value in changes.items():
        setattr(clone, key, value)
    return clone


def _authors_of(item: dict) -> list[str]:
    meta = (item.get("media") or {}).get("metadata") or {}
    names = [a.get("name", "") if isinstance(a, dict) else str(a) for a in meta.get("authors") or []]
    if not names and meta.get("authorName"):
        names = [n.strip() for n in str(meta["authorName"]).split(",")]
    return [n for n in names if n]


def _series_of(item: dict) -> list[str]:
    meta = (item.get("media") or {}).get("metadata") or {}
    names = [s.get("name", "") if isinstance(s, dict) else str(s) for s in meta.get("series") or []]
    if not names and meta.get("seriesName"):
        # "Series Name #3, Other Series #1"
        names = [n.split(" #")[0].strip() for n in str(meta["seriesName"]).split(",")]
    return [n for n in names if n]


def _learn_names(items: list) -> None:
    """Keep the library's authors, series and titles for speech-to-text hints and misheard names."""
    playable = [i for i in items if isinstance(i, dict)]
    media_vocabulary.remember("author", (a for i in playable for a in _authors_of(i)))
    media_vocabulary.remember("series", (s for i in playable for s in _series_of(i)))
    media_vocabulary.remember("title", (((i.get("media") or {}).get("metadata") or {}).get("title") for i in playable))


async def _corrected_book_query(abs_url: str, abs_key: str, query: str) -> tuple[str, str] | None:
    """("author" | "title" | "series", library name) a misheard ``query`` most likely meant, or None."""
    items = await abs_client.get_book_library_items(abs_url, abs_key)
    if isinstance(items, dict):
        return None
    _learn_names(items)
    for kind, pool in (("author", {a for i in items for a in _authors_of(i)}),
                       ("title", {((i.get("media") or {}).get("metadata") or {}).get("title") or "" for i in items}),
                       ("series", {s for i in items for s in _series_of(i)})):
        hit = media_vocabulary.best_match(query, pool)
        if hit:
            log.info(f"[abs] no audiobook for '{query}'; the library has the {kind} '{hit}'")
            return kind, hit
    return None


def _published(item: dict) -> tuple:
    meta = (item.get("media") or {}).get("metadata") or {}
    date = str(meta.get("publishedDate") or "")
    try:
        year = int(str(meta.get("publishedYear") or date[:4] or 0))
    except ValueError:
        year = 0
    return (year, date, item.get("addedAt") or 0)


async def _handle_play_by(abs_url: str, abs_key: str, req) -> ExecutionResult:
    """A book by an author or in a series: the one in progress, else (or with ``latest``) the newest.

    The spoken name is matched to the library's own names, so a misheard author
    ("Ginny B. Jones") still finds their books; the correction is logged.
    """
    if not req.entity_id:
        return ExecutionResult(status="FAILURE", message="entity_id is required to play.", service="audiobookshelf")
    author = (getattr(req, "author", None) or "").strip()
    series = (getattr(req, "series", None) or "").strip()
    if not author and not series:
        return ExecutionResult(status="FAILURE", message="author or series is required.", service="audiobookshelf")
    items = await abs_client.get_book_library_items(abs_url, abs_key)
    if isinstance(items, dict):
        return ExecutionResult(status="FAILURE", message=items.get("error") or "Audiobookshelf error.",
                               service="audiobookshelf")
    items = [i for i in items if isinstance(i, dict) and not _is_unplayable_abs_book(i)]
    _learn_names(items)
    kind, wanted, names_of = ("series", series, _series_of) if series else ("author", author, _authors_of)
    pool = {n for i in items for n in names_of(i)}
    name = media_vocabulary.best_match(wanted, pool)
    if not name:
        return ExecutionResult(status="FAILURE", service="audiobookshelf",
                               message=f"I couldn't find an audiobook {'in the series' if series else 'by'} '{wanted}'.")
    if media_vocabulary.squash(name) != media_vocabulary.squash(wanted):
        log.info(f"[abs] heard {kind} '{wanted}', playing from '{name}'")
    books = [i for i in items if any(media_vocabulary.squash(n) == media_vocabulary.squash(name) for n in names_of(i))]
    pick = None
    if not getattr(req, "latest", False):
        progress = await _all_progress_by_item(abs_url, abs_key)
        started = [(progress[i["id"]].get("lastUpdate") or 0, i) for i in books
                   if i.get("id") in progress and not progress[i["id"]].get("isFinished")]
        if started:
            pick = max(started, key=lambda pair: pair[0])[1]
    if pick is None:
        pick = max(books, key=_published)
    title = ((pick.get("media") or {}).get("metadata") or {}).get("title") or "the book"
    log.info(f"[abs] {kind} '{name}': playing '{title}' ({pick.get('id')})")
    return await _play_book_session(abs_url, abs_key, req, pick["id"])


def _series_sequence(item: dict, series_name: str) -> int:
    """A book's position in ``series_name`` ("Dork Diaries #3" -> 3), 0 when it is unknown."""
    meta = (item.get("media") or {}).get("metadata") or {}
    for s in meta.get("series") or []:
        if isinstance(s, dict) and media_vocabulary.squash(s.get("name") or "") == media_vocabulary.squash(series_name):
            try:
                return int(float(s.get("sequence"))) if s.get("sequence") else 0
            except (TypeError, ValueError):
                return 0
    for part in str(meta.get("seriesName") or "").split(","):
        name, _, seq = part.partition(" #")
        if seq and media_vocabulary.squash(name) == media_vocabulary.squash(series_name):
            try:
                return int(float(seq))
            except ValueError:
                return 0
    return 0


def _list_line(item: dict, kind: str, matched: str) -> tuple[str, str]:
    """(spoken list line, title) for one book: its place in the series, else its author, when that helps."""
    meta = (item.get("media") or {}).get("metadata") or {}
    title = clean_title(meta.get("title") or item.get("title") or "an unknown book")
    seq = _series_sequence(item, matched) if kind == "series" else 0
    if seq:
        return f"{title}, book {seq}", title
    authors = _authors_of(item)
    if kind == "series" and authors:
        return f"{title} by {authors[0]}", title
    return title, title


def _title_words(title: str) -> list[str]:
    """The words (and the whole phrase) an answer may name ``title`` by, as the gateway matches them."""
    words = [w for w in re.sub(r"[^a-z0-9' ]+", " ", title.lower()).split() if w]
    if not words:
        return []
    return list(dict.fromkeys([*words, " ".join(words)]))


async def _handle_list_by(abs_url: str, abs_key: str, req) -> ExecutionResult:
    """Every available book in a series or by an author, spoken as a numbered list.

    The spoken name is matched to the library's own names as ``_handle_play_by`` does.
    The list rides back as a pending choice (one option per book, "list" marked), so
    "number two", "the third one" or a title plays that book on the same player the
    request named (the gateway's choice flow keeps ``entity_id``).
    """
    wanted = (getattr(req, "name", None) or req.query or "").strip()
    if not wanted:
        return ExecutionResult(status="FAILURE", message="A series or author name is required to list.",
                               service="audiobookshelf")
    items = await abs_client.get_book_library_items(abs_url, abs_key)
    if isinstance(items, dict):
        return ExecutionResult(status="FAILURE", message=items.get("error") or "Audiobookshelf error.",
                               service="audiobookshelf")
    items = [i for i in items if isinstance(i, dict) and not _is_unplayable_abs_book(i)]
    _learn_names(items)
    squash_wanted = media_vocabulary.squash(wanted)
    matched = None
    kind = None
    for k, names_of in (("series", _series_of), ("author", _authors_of)):
        pool = {n for i in items for n in names_of(i)}
        hit = next((n for n in pool if media_vocabulary.squash(n) == squash_wanted), None)
        hit = hit or media_vocabulary.best_match(wanted, pool)
        if hit:
            matched, kind = hit, k
            break
    if not matched:
        return ExecutionResult(status="FAILURE", service="audiobookshelf",
                               message=f"I couldn't find audiobooks by or in '{wanted}'.")
    if media_vocabulary.squash(matched) != squash_wanted:
        log.info(f"[abs] heard {kind} '{wanted}', listing from '{matched}'")
    names_of = _series_of if kind == "series" else _authors_of
    books = [i for i in items
             if any(media_vocabulary.squash(n) == media_vocabulary.squash(matched) for n in names_of(i))]
    if not books:
        return ExecutionResult(status="FAILURE", service="audiobookshelf",
                               message=f"I couldn't find an audiobook {'in the series' if kind == 'series' else 'by'} '{wanted}'.")

    def order(item: dict) -> tuple:
        seq = _series_sequence(item, matched) if kind == "series" else 0
        return (0, seq, _published(item)) if seq else (1, 0, _published(item))

    books.sort(key=order)
    cap = max(1, int(req.limit or 10))
    chosen = books[:cap]
    options = []
    labels = []
    for book in chosen:
        line, title = _list_line(book, kind, matched)
        labels.append(line)
        authors = _authors_of(book)
        options.append({
            "label": title,
            "words": _title_words(title),
            "pick": {
                "source": "audiobookshelf", "kind": "audiobook", "title": title,
                "ident": book.get("id") or "", "by": authors[0] if authors else "",
                "score": 1.0, "extra": {},
            },
        })
    more = len(books) - len(chosen)
    lines = [f"{i}. {line}" for i, line in enumerate(labels, 1)]
    if more > 0:
        lines.append(f"... and {more} more")
    intro = (f"I found {len(books)} audiobook{'s' if len(books) != 1 else ''} "
             + (f"in the series {matched}" if kind == "series" else f"by {matched}") + ".")
    prompt = " Should I play it?" if len(options) == 1 else " Which one should I play?"
    log.info(f"[abs] {kind} '{matched}': listing {len(books)} books ({len(options)} spoken)")
    return ExecutionResult(
        status="SUCCESS",
        message=f"{intro} {' '.join(lines)}{prompt}",
        service="audiobookshelf",
        detail={
            "route": "ask",
            "reason": "book_list",
            "kind": kind,
            "name": matched,
            "count": len(books),
            "choice": {"list": True, "query": wanted, "entity_id": req.entity_id, "options": options},
        },
    )


async def _handle_resume(abs_url: str, abs_key: str, req) -> ExecutionResult:
    if not req.entity_id:
        return ExecutionResult(status="FAILURE", message="entity_id is required to resume.", service="audiobookshelf")

    progress = await abs_client.get_items_in_progress(abs_url, abs_key)
    if "error" in progress:
        return ExecutionResult(status="FAILURE", message=progress["error"], service="audiobookshelf")

    items = progress.get("libraryItems", [])
    if not items:
        return ExecutionResult(status="SUCCESS", message="No audiobooks in progress.", service="audiobookshelf")

    latest = sorted(items, key=lambda x: x.get("progressLastUpdate", 0), reverse=True)[0]
    item_id = latest.get("id", "")
    if not item_id:
        return ExecutionResult(status="FAILURE", message="In-progress item has no id.", service="audiobookshelf")

    result = await _play_book_session(abs_url, abs_key, req, item_id)
    if result.status != "SUCCESS":
        return result
    return ExecutionResult(
        status="SUCCESS",
        message=result.message.replace("Now playing: ", "Resuming ", 1),
        service="audiobookshelf",
    )


def _progress_pct(record: dict) -> int:
    """Percent (0-100) from a /api/me/progress mediaProgress record."""
    if not record:
        return 0
    duration = record.get("duration") or 0
    current = record.get("currentTime") or 0
    if duration and duration > 0:
        return max(0, min(100, round(current / duration * 100)))
    progress = record.get("progress")
    if isinstance(progress, (int, float)):
        pct = progress * 100 if 0 < progress <= 1 else progress
        return max(0, min(100, round(pct)))
    return 0


async def _all_progress_by_item(abs_url: str, abs_key: str) -> dict:
    """One upstream call: GET /api/me -> {libraryItemId: mediaProgress}.

    Returns {} when ABS reports an error or the call fails so callers degrade
    to 0% instead of failing the listing (BUG-13: was one call per book).
    """
    try:
        data = await abs_client.get_progress(abs_url, abs_key)
    except Exception as e:
        log.warning(f"[abs] media progress fetch failed: {e}")
        return {}
    if not isinstance(data, dict) or "error" in data:
        detail = data.get("error") if isinstance(data, dict) else data
        log.warning(f"[abs] media progress unavailable: {detail}")
        return {}
    records = data.get("mediaProgress") or []
    return {r["libraryItemId"]: r for r in records if isinstance(r, dict) and r.get("libraryItemId")}


async def _handle_progress(abs_url: str, abs_key: str, req) -> ExecutionResult:
    progress = await abs_client.get_items_in_progress(abs_url, abs_key)
    if "error" in progress:
        return ExecutionResult(status="FAILURE", message=progress["error"], service="audiobookshelf")

    items = progress.get("libraryItems", [])
    if not items:
        return ExecutionResult(status="SUCCESS", message="No audiobooks currently in progress.", service="audiobookshelf")

    progress_by_item = await _all_progress_by_item(abs_url, abs_key)
    summaries = []
    for i in sorted(items, key=lambda x: x.get("progressLastUpdate", 0), reverse=True)[:10]:
        media = i.get("media", {})
        meta = media.get("metadata", {})
        pct = _progress_pct(progress_by_item.get(i.get("id", ""), {}))
        if not meta.get("title"):
            summaries.append({
                "title": i.get("title", "Unknown"),
                "author": meta.get("authorName", ""),
                "progress": f"{pct}%",
                "time": f"{_format_time(media.get('duration', 0))}",
            })
            continue
        duration = media.get("duration", i.get("duration", 0))
        summaries.append({
            "title": meta.get("title", "Unknown"),
            "author": meta.get("authorName", ""),
            "progress": f"{pct}%",
            "time": f"{_format_time(duration)}",
        })

    return ExecutionResult(
        status="SUCCESS",
        message=f"You have {len(summaries)} audiobook(s) in progress.",
        service="audiobookshelf",
        detail={"in_progress": summaries},
    )


async def _handle_libraries(abs_url: str, abs_key: str) -> ExecutionResult:
    result = await abs_client.get_libraries(abs_url, abs_key)
    if "error" in result:
        return ExecutionResult(status="FAILURE", message=result["error"], service="audiobookshelf")

    libs = result.get("libraries", [])
    summaries = [{"id": lib["id"], "name": lib["name"], "type": lib.get("mediaType")} for lib in libs]
    return ExecutionResult(
        status="SUCCESS",
        message=f"Found {len(summaries)} library/libraries.",
        service="audiobookshelf",
        detail={"libraries": summaries},
    )


async def _handle_list(abs_url: str, abs_key: str, req) -> ExecutionResult:
    library_id = getattr(req, "library_id", None) or ""
    if not library_id:
        libs_res = await abs_client.get_libraries(abs_url, abs_key)
        if "error" in libs_res:
            return ExecutionResult(status="FAILURE", message=libs_res["error"], service="audiobookshelf")
        libraries = [lib for lib in libs_res.get("libraries", []) if lib.get("id")]
        books = [lib for lib in libraries if "podcast" not in (lib.get("mediaType") or "").lower()]
        chosen = (books or libraries)[0] if libraries else None
        if chosen is None:
            return ExecutionResult(status="FAILURE", message="No Audiobookshelf libraries found.", service="audiobookshelf")
        library_id = chosen["id"]
    result = await abs_client.get_library_items(abs_url, abs_key, library_id, limit=req.limit, page=req.page)
    if "error" in result:
        return ExecutionResult(status="FAILURE", message=result["error"], service="audiobookshelf")

    items = result.get("results", [])
    summaries = []
    for item in items[:req.limit]:
        if _is_unplayable_abs_book(item):
            continue
        media = item.get("media", {})
        meta = media.get("metadata", {})
        # ABS returns the cover as `media.coverPath`; older builds nest it under
        # `media.cover.path`. The Audiobooks tab needs it (and the duration) or
        # it shows no art or length.
        cover = media.get("coverPath", "")
        if not cover and isinstance(media.get("cover"), dict):
            cover = media["cover"].get("path", "")
        summaries.append({
            "id": item.get("id"),
            "title": meta.get("title", "Unknown"),
            "author": meta.get("authorName", "Unknown"),
            "duration": media.get("duration", 0),
            "cover_path": cover or "",
        })

    return ExecutionResult(
        status="SUCCESS",
        message=f"Listed {len(summaries)} audiobook(s).",
        service="audiobookshelf",
        detail={"books": summaries},
    )


async def _handle_get_book(abs_url: str, abs_key: str, req) -> ExecutionResult:
    if not req.book_id:
        return ExecutionResult(status="FAILURE", message="book_id is required.", service="audiobookshelf")

    book = await abs_client.get_book(abs_url, abs_key, req.book_id)
    if "error" in book:
        return ExecutionResult(status="FAILURE", message=book["error"], service="audiobookshelf")

    meta = book.get("media", {}).get("metadata", {})
    return ExecutionResult(
        status="SUCCESS",
        message=f"Retrieved details for '{meta.get('title', 'Unknown')}'.",
        service="audiobookshelf",
        detail={
            "title": meta.get("title"),
            "author": meta.get("authorName"),
            "narrator": meta.get("narratorName"),
            "series": meta.get("seriesName"),
            "genres": meta.get("genres", []),
            "description": meta.get("description", ""),
            "duration": book.get("media", {}).get("duration", 0),
            "chapters": len(book.get("media", {}).get("chapters", [])),
        },
    )


async def _handle_last_played(abs_url: str, abs_key: str) -> ExecutionResult:
    """Get recently played audiobooks from Audiobookshelf with full details."""
    try:
        items = await abs_client.get_items_in_progress(abs_url, abs_key)
        library_items = items.get("libraryItems", [])
        if not library_items:
            return ExecutionResult(
                status="SUCCESS",
                message="No recently played audiobooks found.",
                service="audiobookshelf",
                detail={"books": []},
            )

        # Sort by most recently played first
        library_items.sort(key=lambda x: x.get("progressLastUpdate", 0), reverse=True)
        progress_by_item = await _all_progress_by_item(abs_url, abs_key)

        books = []
        for item in library_items[:20]:
            media = item.get("media", {})
            meta = media.get("metadata", {})

            # Build complete author string
            author_name = meta.get("authorName", "") or meta.get("author", "")
            authors = meta.get("authors", [])
            if authors and isinstance(authors, list):
                author_name = ", ".join(a if isinstance(a, str) else a.get("name", "") for a in authors)
            if not author_name:
                author_name = "Unknown"

            # Collect narrator info
            narrators = meta.get("narrators", [])
            narrator_str = ""
            if narrators:
                if isinstance(narrators, list):
                    narrator_str = ", ".join(n if isinstance(n, str) else n.get("name", "") for n in narrators)
                else:
                    narrator_str = str(narrators)
            if not narrator_str:
                narrator_str = meta.get("narratorName", "") or meta.get("narrator", "")

            duration = media.get("duration", item.get("duration", 0))
            last_update = item.get("progressLastUpdate", 0)

            # Real progress from the single GET /api/me/progress join (BUG-13)
            record = progress_by_item.get(item.get("id", ""), {})
            current_time = record.get("currentTime", 0) or 0
            is_complete = bool(record.get("isFinished", False))
            pct = _progress_pct(record)

            # Build chapters info (ABS uses start/end in seconds; keep startTime alias for compatibility)
            chapters = media.get("chapters", [])
            chapters_list = []
            if chapters and isinstance(chapters, list):
                for c in chapters:
                    if not isinstance(c, dict):
                        continue
                    c_start = c.get("start") if c.get("start") is not None else c.get("startTime", 0)
                    c_end = c.get("end")
                    c_dur = c.get("duration")
                    if c_dur is None and isinstance(c_start, (int, float)) and isinstance(c_end, (int, float)):
                        c_dur = max(0.0, float(c_end) - float(c_start))
                    chapters_list.append({
                        "title": c.get("title", ""),
                        "start": c_start,
                        "end": c_end,
                        "duration": c_dur,
                        "startTime": c_start,
                    })

            # Build full metadata
            books.append({
                "id": item.get("id", ""),
                "title": meta.get("title", item.get("title", "Unknown")),
                "author": author_name or "Unknown",
                "narrator": narrator_str,
                "publisher": meta.get("publisher", ""),
                "series": meta.get("series", ""),
                "publishedDate": meta.get("publishedDate", ""),
                "publishedYear": meta.get("publishedYear", ""),
                "description": meta.get("description", ""),
                "genres": meta.get("genres", []),
                "tags": meta.get("tags", []),
                "language": meta.get("language", ""),
                "duration": duration,
                "duration_formatted": _format_time(duration) if duration else "",
                "progress": pct,
                "progress_current_time": current_time,
                "is_complete": is_complete,
                "last_played": last_update,
                "last_played_formatted": datetime.fromtimestamp(last_update / 1000).strftime("%Y-%m-%d %H:%M") if last_update else "",
                "library_id": item.get("libraryId", ""),
                "has_podcast": meta.get("isPodcast", False),
                "explicit": meta.get("explicit", False),
                "chapters": chapters_list,
                "chapter_count": len(chapters_list),
                # ABS returns the cover as `media.coverPath`; keep the old
                # `media.cover.path` shape as a fallback for older builds.
                "cover_path": media.get("coverPath") or (media.get("cover", {}).get("path", "") if isinstance(media.get("cover"), dict) else (media.get("cover") or "")),
            })

        return ExecutionResult(
            status="SUCCESS",
            message=f"Retrieved {len(books)} recently played audiobook(s).",
            service="audiobookshelf",
            detail={"books": books},
        )
    except Exception as e:
        log.error(f"[abs.last_played] Error: {e}", exc_info=True)
        return ExecutionResult(
            status="FAILURE",
            message=f"Failed to get last played: {e}",
            service="audiobookshelf",
        )


async def _roku_play_audiobook(roku_entity: str, stream_url: str, title: str, ha_url: str, ha_token: str,
                               user_context=None) -> ExecutionResult:
    """Play audiobook on Roku: ECP launch Media Assistant app + delegate audio to MA sibling."""
    import asyncio

    import aiohttp

    from . import roku as roku_handler

    ma_entity = await roku_handler.find_ma_player_sibling(ha_url, ha_token, roku_entity)
    if not ma_entity:
        return ExecutionResult(status="FAILURE", message=f"No Music Assistant player found for {roku_entity}.", service="audiobookshelf")

    roku_ip = await roku_handler.get_roku_ip(ha_url, ha_token, roku_entity)
    if roku_ip:
        params = {"t": "a", "autoplay": "true", "songName": title}
        ecp_url = f"http://{roku_ip}:8060/launch/{roku_handler.MEDIA_ASSISTANT_CHANNEL_ID}"
        try:
            connector = aiohttp.TCPConnector(verify_ssl=False)
            async with (
                aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=10)) as client,
                client.post(ecp_url, params=params) as resp,
            ):
                if resp.status in (200, 204):
                    await asyncio.sleep(3)
        except Exception as e:
            log.warning(f"[abs.roku] ECP launch failed: {e}")

    result = await ha_client.call_service(
        ha_url, ha_token, "music_assistant", "play_media", ma_entity,
        {"media_id": stream_url, "media_type": "track", "enqueue": "play",
         **ma_identity.act_as(user_context)},
    )
    if result.get("ok"):
        return ExecutionResult(status="SUCCESS", message=f"Now playing audiobook: {title}", service="audiobookshelf")
    return ExecutionResult(status="FAILURE", message=f"Audiobook playback failed: {result.get('error')}", service="audiobookshelf")


def _format_time(seconds: float) -> str:
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {secs}s"


def ctx_ha_url(req) -> str:
    return getattr(req.user_context, "ha_url", "")


def ctx_ha_token(req) -> str:
    return getattr(req.user_context, "ha_token", "")


def ctx_mass_url(req) -> str:
    return getattr(req.user_context, "mass_url", "") or ""


def ctx_mass_token(req) -> str:
    return getattr(req.user_context, "mass_token", "") or ""


def ctx_user(req) -> str:
    return getattr(req.user_context, "user", "") or ""


async def _handle_podcasts(abs_url: str, abs_key: str) -> ExecutionResult:
    """Every podcast show, its newest episode and the reason it may look quiet.

    Read-only. The Media page shows this instead of guessing why a show has not
    moved: no feed address, a feed nobody polls, or new episodes nothing
    downloads are three different problems.
    """
    report = await abs_podcasts.podcast_report(abs_url, abs_key)
    if "error" in report:
        return ExecutionResult(status="FAILURE", message=report["error"], service="audiobookshelf")

    shows = report.get("shows", [])
    attention = sum(1 for show in shows if show.get("behind") or show.get("needs_feed") or show.get("stale_check"))
    return ExecutionResult(
        status="SUCCESS",
        message=f"Found {len(shows)} podcast(s); {attention} need a look.",
        service="audiobookshelf",
        detail=report,
    )


async def _handle_users(abs_url: str, abs_key: str) -> ExecutionResult:
    """Who the server knows, and whether each of them already has a token.

    Audiobookshelf mints one token per account and shows it to an administrator;
    there is no API to mint another (``POST /api/users/{id}/token`` is a 404 on
    2.33). So the account's own token travels to the gateway, which files it in
    that member's identity row, and the browser-facing route drops it again.
    """
    payload = await abs_client.get_users(abs_url, abs_key)
    if payload.get("error"):
        return ExecutionResult(
            status="FAILURE",
            message=f"Audiobookshelf did not list its users: {payload['error']}",
            service="audiobookshelf",
        )
    users = []
    for entry in payload.get("users") or []:
        users.append({
            "id": entry.get("id"),
            "username": entry.get("username"),
            "type": entry.get("type"),
            "is_active": bool(entry.get("isActive", True)),
            "has_token": bool(entry.get("token")),
            "token": entry.get("token") or "",
        })
    # The account the configured key belongs to (the account Jarvis uses).
    me = await abs_client.abs_get(abs_url, abs_key, "/api/me")
    own_id = ""
    if isinstance(me, dict) and not me.get("error"):
        own_id = str(me.get("id") or "").strip()
    return ExecutionResult(
        status="SUCCESS",
        message=f"Found {len(users)} Audiobookshelf user(s).",
        service="audiobookshelf",
        detail={"users": users, "own_id": own_id},
    )


async def _handle_user_create(abs_url: str, abs_key: str, req: AudiobookshelfRequest) -> ExecutionResult:
    """Make an Audiobookshelf account, and hand back the token it comes with.

    Only an administrator credential can do this, which is why the household keeps
    one on the default account rather than on a person's own login.
    """
    username = (req.username or "").strip()
    password = req.password or ""
    if not username:
        return ExecutionResult(status="FAILURE", message="A username is required to create an Audiobookshelf account.", service="audiobookshelf")
    if not password:
        return ExecutionResult(status="FAILURE", message="A password is required to create an Audiobookshelf account.", service="audiobookshelf")
    reply = await abs_client.create_user(abs_url, abs_key, username, password)
    user = (reply or {}).get("user") or {}
    if not user or (reply or {}).get("error"):
        reason = (reply or {}).get("error") or "Audiobookshelf did not return the new account"
        return ExecutionResult(status="FAILURE", message=f"Could not create the Audiobookshelf account: {reason}", service="audiobookshelf")
    if user.get("activation_error") or user.get("isActive") is False:
        reason = user.get("activation_error") or "account remained inactive"
        return ExecutionResult(status="FAILURE", message=f"Created the Audiobookshelf account but could not activate it: {reason}", service="audiobookshelf")
    return ExecutionResult(
        status="SUCCESS",
        message=f"Created the Audiobookshelf account {user.get('username')}.",
        service="audiobookshelf",
        detail={
            "user": {
                "id": user.get("id"),
                "username": user.get("username"),
                "type": user.get("type"),
                "has_token": bool(user.get("token")),
                "token": user.get("token"),
            }
        },
    )


async def _handle_user_update(abs_url: str, abs_key: str, req: AudiobookshelfRequest) -> ExecutionResult:
    """Change one Audiobookshelf account (active state and/or password).

    Only the fields the caller asked for are sent. The password is never logged
    and never returned.
    """
    user_id = str(req.user_id or "").strip()
    if not user_id:
        return ExecutionResult(status="FAILURE", message="user_id is required to update an Audiobookshelf account.", service="audiobookshelf")

    payload: dict = {}
    if req.is_active is not None:
        payload["isActive"] = bool(req.is_active)
    if req.password is not None:
        if not req.password:
            return ExecutionResult(status="FAILURE", message="A password is required.", service="audiobookshelf")
        payload["password"] = req.password
    if not payload:
        return ExecutionResult(status="FAILURE", message="Nothing to change.", service="audiobookshelf")

    reply = await abs_client.update_user(abs_url, abs_key, user_id, payload)
    if (reply or {}).get("error"):
        return ExecutionResult(
            status="FAILURE",
            message=f"Could not update the Audiobookshelf account: {reply['error']}",
            service="audiobookshelf",
        )
    # Real ABS PATCH returns {"success": true, "user": {...}} (per API docs).
    # Be defensive: accept a wrapped user or a top-level user object.
    user = (reply or {}).get("user") or {}
    if not user and reply and (reply.get("id") or reply.get("username")):
        user = reply
    if not user and reply.get("success") is False:
        return ExecutionResult(status="FAILURE", message="Audiobookshelf refused the change.", service="audiobookshelf")
    if not user:
        # A 200 with no user body is still a failure we cannot confirm.
        return ExecutionResult(status="FAILURE", message="Audiobookshelf did not confirm the change.", service="audiobookshelf")
    return ExecutionResult(
        status="SUCCESS",
        message=f"Updated the Audiobookshelf account {user.get('username') or user_id}.",
        service="audiobookshelf",
        detail={
            "user": {
                "id": user.get("id") or user_id,
                "username": user.get("username"),
                "type": user.get("type"),
                "is_active": bool(user.get("isActive", True)),
            }
        },
    )


async def _handle_podcast_auto_download(abs_url: str, abs_key: str, req) -> ExecutionResult:
    """Turn a show's automatic downloading on or off."""
    reply = await abs_podcasts.set_auto_download(abs_url, abs_key, req.item_id or "", bool(req.auto_download))
    if "error" in reply:
        return ExecutionResult(status="FAILURE", message=reply["error"], service="audiobookshelf")
    state = "on" if reply["auto_download"] else "off"
    return ExecutionResult(
        status="SUCCESS",
        message=f"Downloading new episodes is {state} for that show.",
        service="audiobookshelf",
        detail=reply,
    )

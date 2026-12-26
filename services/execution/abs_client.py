# services/execution/abs_client.py
"""
Audiobookshelf (ABS) REST API client.
Handles authentication, library search, playback progress, and streaming.
"""
import base64
import json
import json as _json  # abs_patch's ``json`` parameter shadows the module there
import logging
import time
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

import aiohttp

from services.config import EXECUTION_EXTERNAL_HOST, GATEWAY_INTERNAL_URL
from services.execution.http_client import get_session, host_of
from services.shared.media_token import DEVICE_TOKEN_TTL_SECONDS, sign

log = logging.getLogger("execution.abs_client")


@asynccontextmanager
async def _abs_session(abs_url: str, verify: bool = True):
    """Yield the pooled ABS session WITHOUT closing it (reused across calls)."""
    yield await get_session(host_of(abs_url), verify=verify)


_TIMEOUT = aiohttp.ClientTimeout(total=12.0, connect=4.0)


def _unreachable(e: Exception) -> str:
    """A failure message that is never blank (timeouts stringify to "")."""
    detail = str(e).strip()
    return f"Audiobookshelf is unreachable ({type(e).__name__}{': ' + detail if detail else ''})"

# Per-ABS-server caches (in-memory, TTL-based) to avoid re-authenticating and
# re-discovering the book library on every request. Keys are by abs_url so this
# stays correct across multiple users sharing one ABS server.
_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_TTL = 1800  # 30 minutes
#: After a 401 from POST /login, back off this long so stale username/password
#: credentials never hammer the login endpoint repeatedly (10-15 minutes).
_ABS_LOGIN_COOLDOWN_S = 12 * 60
_abs_login_until: dict[str, float] = {}


def _cache_get(abs_url: str, field: str) -> Any | None:
    entry = _CACHE.get(abs_url.rstrip("/"))
    if not entry or field not in entry:
        return None
    value, exp = entry[field]
    if exp > time.time():
        return value
    return None


def _cache_set(abs_url: str, field: str, value: Any, ttl: int = _CACHE_TTL) -> None:
    _CACHE.setdefault(abs_url.rstrip("/"), {})
    _CACHE[abs_url.rstrip("/")][field] = (value, time.time() + ttl)


def resolve_abs_credentials(user_context: Any) -> tuple[str | None, str | None, str | None, str | None]:
    """Extract ABS URL and auth from user context.
    Returns (abs_url, abs_api_key, username, password).
    User context comes from ResolvedCredentials with fields:
      audiobookshelf_url, audiobookshelf_user, audiobookshelf_pass
    """
    def get_val(obj, key, alt_key=None):
        if not obj:
            return None
        if isinstance(obj, dict):
            return obj.get(key) or (obj.get(alt_key) if alt_key else None)
        return getattr(obj, key, None) or (getattr(obj, alt_key, None) if alt_key else None)

    abs_url = get_val(user_context, "audiobookshelf_url", "abs_url")
    abs_key = get_val(user_context, "abs_api_key", "audiobookshelf_api_key")
    username = get_val(user_context, "audiobookshelf_user", "abs_username")
    password = get_val(user_context, "audiobookshelf_pass", "abs_password")

    return abs_url, abs_key, username, password


def _token_ttl(token: str) -> int:
    """Seconds to cache a login token: until a minute before a JWT's ``exp``,
    and never longer than the usual cache TTL. A legacy opaque token has no
    expiry to read, so it gets the usual TTL."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        remaining = int(claims["exp"] - time.time()) - 60
    except Exception:  # not a JWT
        return _CACHE_TTL
    return max(0, min(_CACHE_TTL, remaining))


async def abs_login(abs_url: str, username: str, password: str, force: bool = False) -> str | None:
    """Login to ABS with username/password and return API token.

    Caches the token per ABS server (TTL-based) so repeated searches do not
    re-authenticate on every request. Falls back to a cached (possibly stale)
    token if the live login fails.

    After a 401, the server is backed off for ``_ABS_LOGIN_COOLDOWN_S`` so
    stale username/password credentials never hammer ``POST /login``
    repeatedly; a successful login clears the cooldown.
    """
    cache_key = f"token:{username}"
    norm_url = abs_url.rstrip("/")
    if not force:
        cached = _cache_get(abs_url, cache_key)
        if cached:
            return cached
    until = _abs_login_until.get(norm_url, 0.0)
    if not force and time.time() < until:
        # Cooldown after a 401: don't hammer POST /login with stale creds.
        return _cache_get(abs_url, cache_key)
    # This ABS is served behind a Caddy prefix, so login lives at the *root*
    # `/login`, not under `/api` (verified live: /login -> 200 + token,
    # /api/login -> 401). Do not "fix" this to /api/login.
    url = f"{norm_url}/login"
    async with _abs_session(abs_url) as client:
        try:
            async with client.post(url, json={"username": username, "password": password}, timeout=_TIMEOUT) as resp:
                try:
                    resp.raise_for_status()
                except aiohttp.ClientResponseError as exc:
                    if exc.status == 401:
                        _abs_login_until[norm_url] = time.time() + _ABS_LOGIN_COOLDOWN_S
                        log.warning(
                            "[abs_client] ABS login rejected with 401 for %s; backing off POST /login for %d s",
                            norm_url,
                            _ABS_LOGIN_COOLDOWN_S,
                        )
                    return _cache_get(abs_url, cache_key)
                data = await resp.json()
                user = data.get("user", {})
                # ABS 2.26+ issues a short-lived JWT ``accessToken`` and keeps
                # ``token`` only as a deprecated legacy key; prefer the JWT and
                # cache it no longer than it lives.
                token = user.get("accessToken") or user.get("token")
                if token:
                    _cache_set(abs_url, cache_key, token, ttl=_token_ttl(token))
                # A successful login clears any prior cooldown.
                _abs_login_until.pop(norm_url, None)
                return token
        except Exception as e:
            log.error(f"[abs_client] Login failed: {_unreachable(e)}")
            # Fall back to a cached token if the live login failed
            return _cache_get(abs_url, cache_key)


async def abs_get(
    abs_url: str, abs_api_key: str, path: str, params: dict | None = None
) -> dict:
    """GET request to ABS API."""
    url = f"{abs_url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {abs_api_key}"}
    async with _abs_session(abs_url) as client:
        try:
            async with client.get(url, headers=headers, params=params, timeout=_TIMEOUT) as resp:
                resp.raise_for_status()
                return await resp.json()
        except aiohttp.ClientResponseError as e:
            log.error(f"[abs_client] HTTP error on GET {path}: {e}")
            return {"error": f"ABS returned {e.status}: {e.message}"}
        except Exception as e:
            log.error(f"[abs_client] GET {path} failed: {_unreachable(e)}")
            return {"error": _unreachable(e)}


async def _write_reply(resp: aiohttp.ClientResponse) -> dict:
    """The body of a successful ABS write, which is not always JSON.

    ABS answers several writes with a bare ``OK`` (text/plain,
    ``res.sendStatus(200)``): ``PATCH /api/me/progress/:id``,
    ``POST /api/session/:id/sync`` and ``/close``. Insisting on JSON turned
    every saved position into a logged and reported failure (live,
    2026-11-21: "Attempt to decode JSON with unexpected mimetype: text/plain").
    The status already said it worked; a non-JSON body is a success.
    """
    body = await resp.text()
    if not body.strip():
        return {}
    try:
        data = _json.loads(body)
    except ValueError:
        return {"ok": True, "body": body.strip()[:200]}
    return data if isinstance(data, dict) else {"ok": True, "result": data}


async def abs_post(
    abs_url: str, abs_api_key: str, path: str, json: dict | None = None
) -> dict:
    """POST request to ABS API."""
    url = f"{abs_url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {abs_api_key}", "Content-Type": "application/json"}
    async with _abs_session(abs_url) as client:
        try:
            async with client.post(url, headers=headers, json=json, timeout=_TIMEOUT) as resp:
                resp.raise_for_status()
                return await _write_reply(resp)
        except aiohttp.ClientResponseError as e:
            log.error(f"[abs_client] HTTP error on POST {path}: {e}")
            return {"error": f"ABS returned {e.status}: {e.message}"}
        except Exception as e:
            log.error(f"[abs_client] POST {path} failed: {_unreachable(e)}")
            return {"error": _unreachable(e)}


async def abs_patch(
    abs_url: str, abs_api_key: str, path: str, json: dict | None = None
) -> dict:
    """PATCH request to ABS API (progress updates use PATCH, not POST)."""
    url = f"{abs_url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {abs_api_key}", "Content-Type": "application/json"}
    async with _abs_session(abs_url) as client:
        try:
            async with client.patch(url, headers=headers, json=json, timeout=_TIMEOUT) as resp:
                resp.raise_for_status()
                return await _write_reply(resp)
        except aiohttp.ClientResponseError as e:
            log.error(f"[abs_client] HTTP error on PATCH {path}: {e}")
            return {"error": f"ABS returned {e.status}: {e.message}"}
        except Exception as e:
            log.error(f"[abs_client] PATCH {path} failed: {_unreachable(e)}")
            return {"error": _unreachable(e)}


async def get_all_library_items(
    abs_url: str, abs_api_key: str, library_id: str, page_size: int = 500
) -> list | dict:
    """Fetch ALL items in a library, paginating as needed.

    Returns a list of raw library-item dicts, or a dict with an "error" key on
    failure (so callers can detect/absorb ABS errors the same way as abs_get).
    """
    items: list[dict] = []
    page = 0
    while True:
        res = await abs_get(
            abs_url, abs_api_key, f"/api/libraries/{library_id}/items",
            params={"limit": page_size, "page": page},
        )
        if "error" in res:
            return res
        results = res.get("results", [])
        items.extend(results)
        total = res.get("total", 0)
        if not results or len(items) >= total:
            break
        page += 1
        if page > 50:  # safety bound
            break
    return items


def _item_matches_query(item: dict, query: str) -> bool:
    meta = item.get("media", {}).get("metadata", {})
    haystack = " ".join(
        str(meta.get(k, "")) for k in ("title", "authorName", "narratorName", "seriesName")
    ).lower()
    return query.lower() in haystack


async def get_book_library_items(abs_url: str, abs_api_key: str) -> list | dict:
    """Every item in the book library (the first non-podcast library), or a dict with "error"."""
    # Resolve (and cache) the book/audiobook library ID. ABS (and MA's ABS
    # integration) label these libraries in varying ways ("book", "audiobook",
    # ...), so we skip podcast libraries and use the first non-podcast library
    # rather than matching an exact mediaType string.
    book_lib_id = _cache_get(abs_url, "book_lib_id")
    if not book_lib_id:
        libs = await abs_get(abs_url, abs_api_key, "/api/libraries")
        if "error" in libs:
            return libs
        for lib in libs.get("libraries", []):
            mt = (lib.get("mediaType") or "").lower()
            if "podcast" in mt:
                continue
            book_lib_id = lib.get("id")
            if book_lib_id:
                break
        if not book_lib_id:
            return {"error": "No book library found"}
        _cache_set(abs_url, "book_lib_id", book_lib_id)

    return await get_all_library_items(abs_url, abs_api_key, book_lib_id)


async def search_library(
    abs_url: str, abs_api_key: str, query: str, limit: int = 10
) -> dict:
    """Search the book library for items matching the query.

    NOTE: Some ABS servers ignore the `query` param on the library-items
    endpoint and simply return the entire library. To guarantee correct
    results we fetch the full library once and filter client-side.
    """
    items = await get_book_library_items(abs_url, abs_api_key)
    if isinstance(items, dict) and "error" in items:
        return items

    matches = [it for it in items if _item_matches_query(it, query or "")]
    return {"results": matches[:limit]}


async def search_books(
    abs_url: str, abs_api_key: str, title: str = "", author: str = "", provider: str = "google"
) -> dict:
    """Search external metadata providers for books (iTunes, Audible, Google, OpenLibrary)."""
    params = {"provider": provider}
    if title:
        params["title"] = title
    if author:
        params["author"] = author
    return await abs_get(abs_url, abs_api_key, "/api/search/books", params=params)


async def search_podcasts(
    abs_url: str, abs_api_key: str, term: str
) -> dict:
    """Search iTunes for podcasts."""
    return await abs_get(abs_url, abs_api_key, "/api/search/podcast", params={"term": term})


async def search_authors(
    abs_url: str, abs_api_key: str, query: str
) -> dict:
    """Search Audnexus/Audible for authors."""
    return await abs_get(abs_url, abs_api_key, "/api/search/authors", params={"q": query})


async def search_all(
    abs_url: str, abs_api_key: str, query: str, limit: int = 30
) -> dict:
    """Generic search: books + podcasts + authors from external metadata providers."""
    import asyncio

    results = {"books": [], "podcasts": [], "authors": []}

    async def _gather():
        tasks = [
            search_books(abs_url, abs_api_key, title=query),
            search_podcasts(abs_url, abs_api_key, term=query),
            search_authors(abs_url, abs_api_key, query=query),
        ]
        return await asyncio.gather(*tasks, return_exceptions=True)

    book_res, podcast_res, author_res = await _gather()

    for r in [book_res, podcast_res, author_res]:
        if isinstance(r, Exception):
            log.warning(f"[abs_client] Generic search sub-error: {r}")

    if isinstance(book_res, dict) and "error" not in book_res:
        books = book_res if isinstance(book_res, list) else book_res.get("results", book_res.get("books", []))
        results["books"] = books[:limit]

    if isinstance(podcast_res, dict) and "error" not in podcast_res:
        pods = podcast_res if isinstance(podcast_res, list) else podcast_res.get("results", podcast_res.get("podcasts", []))
        results["podcasts"] = pods[:limit]

    if isinstance(author_res, dict) and "error" not in author_res:
        author_list = author_res if isinstance(author_res, list) else [author_res]
        if "authors" in author_res:
            author_list = author_res["authors"]
        results["authors"] = [a for a in author_list if a] if isinstance(author_list, list) else []

    return results


async def get_library_items(
    abs_url: str, abs_api_key: str, library_id: str = "", limit: int = 25, page: int = 0
) -> dict:
    """Get items from a specific ABS library."""
    path = f"/api/libraries/{library_id}/items" if library_id else "/api/libraries/items"
    return await abs_get(abs_url, abs_api_key, path, params={"limit": limit, "page": page})


async def get_book(abs_url: str, abs_api_key: str, book_id: str) -> dict:
    """Get full details for a specific audiobook."""
    return await abs_get(abs_url, abs_api_key, f"/api/items/{book_id}", params={"expanded": "1"})


async def get_progress(abs_url: str, abs_api_key: str, user_id: str = "me") -> dict:
    """Get the user's playback progress for all books.

    ``GET /api/me``: the user object carries every ``mediaProgress`` record.
    There is no bare ``/api/me/progress`` (only ``/api/me/progress/{item}``);
    it answers 404, which made every listing show 0%. Verified live against
    ABS 2.33. ``user_id`` kept for call-site compatibility.
    """
    return await abs_get(abs_url, abs_api_key, "/api/me")


async def get_book_progress(
    abs_url: str, abs_api_key: str, item_id: str, user_id: str = "me"
) -> dict:
    """Get playback progress for a specific book."""
    return await abs_get(abs_url, abs_api_key, f"/api/me/progress/{item_id}")


async def update_progress(
    abs_url: str,
    abs_api_key: str,
    item_id: str,
    current_time: float,
    duration: float,
    is_complete: bool = False,
    episode_id: str | None = None,
) -> dict:
    """Update playback progress for a book or podcast episode (route is PATCH).

    ABS exposes per-episode progress at ``/api/me/progress/{item}/{episode}``;
    without ``episode_id`` the book-level route is used (docs/MEDIA_UPSTREAM_API_NOTES.md).

    ABS's field is ``isFinished`` (its MediaProgress model and every progress
    record it returns); the ``isComplete`` this used to send was ignored, so
    "Mark finished" left the book in progress. ``progress`` is sent too, so the
    percentage ABS shows and sorts by matches the position just saved.
    """
    path = f"/api/me/progress/{item_id}"
    if episode_id:
        path = f"{path}/{episode_id}"
    fraction = 1.0 if is_complete else (max(0.0, min(1.0, current_time / duration)) if duration else 0.0)
    return await abs_patch(
        abs_url,
        abs_api_key,
        path,
        json={
            "currentTime": current_time,
            "duration": duration,
            "progress": fraction,
            "isFinished": is_complete,
        },
    )


async def play_item(abs_url: str, abs_api_key: str, item_id: str) -> dict:
    """Start a playback session for a library item (POST /api/items/:id/play)."""
    return await abs_post(abs_url, abs_api_key, f"/api/items/{item_id}/play", json={})


async def start_playback_session(
    abs_url: str, abs_api_key: str, item_id: str, episode_id: str | None = None
) -> dict:
    """Start a playback session for a library item (ABS 2.x).

    Books:  POST /api/items/{item_id}/play
    Podcasts: POST /api/items/{item_id}/play/{episode_id}

    ABS 2.x removed the legacy /api/items/:id/stream route; audio is now
    served through the returned session: /public/session/:sid/track/:i.
    """
    path = f"/api/items/{item_id}/play"
    if episode_id:
        path += f"/{episode_id}"
    return await abs_post(abs_url, abs_api_key, path)


def get_session_track_url(session_id: str, user: str, track_index: int = 0) -> str:
    """Build a device-safe gateway URL for an ABS playback-session track.

    Routes through the gateway's ``/api/media/stream/abs-session`` endpoint
    authenticated with a short-lived signed media token (``?mt=``, Section 7.4) so the
    raw ABS API key never reaches a device (or Home Assistant history).
    Podcast episodes live at track index 0; books at index 1.
    """
    # HA/Cast/Roku fetch this URL from the LAN: use the externally routable
    # host (Caddy publishes :11435), never the docker-internal `gateway` alias.
    base = f"http://{EXECUTION_EXTERNAL_HOST}:11435" if EXECUTION_EXTERNAL_HOST else GATEWAY_INTERNAL_URL or "http://localhost:11435"
    token, _exp = sign(user, ttl=DEVICE_TOKEN_TTL_SECONDS)
    return (
        f"{base.rstrip('/')}/api/media/stream/abs-session/{session_id}/{track_index}"
        f"?user={quote(user)}&mt={token}"
    )


async def get_libraries(abs_url: str, abs_api_key: str) -> dict:
    """List all ABS libraries."""
    return await abs_get(abs_url, abs_api_key, "/api/libraries")


async def create_user(abs_url: str, abs_api_key: str, username: str, password: str) -> dict:
    """Create an Audiobookshelf account, which answers with that account's token.

    An administrator makes the account (``POST /api/users``) and ABS hands back the
    user object *with its token*, so one call both registers the person and yields
    the credential Jarvis files on their behalf. There is no separate endpoint to
    mint a token on 2.33 (``POST /api/users/{id}/token`` is a 404).

    A new account arrives **inactive**: its token exists but answers 401 until the
    account is activated, which the admin web UI does as a second step. So the
    activation is done here, and the token from creation is carried through.
    """
    created = await abs_post(abs_url, abs_api_key, "/api/users", {
        "username": username,
        "password": password,
        "type": "user",
        "permissions": {
            "download": True,
            "update": True,
            "delete": False,
            "upload": True,
            "createEreader": True,
            "accessAllLibraries": True,
            "accessAllTags": True,
            "accessExplicitContent": False,
        },
    })
    user = dict((created or {}).get("user") or {})
    if user and user.get("isActive") is not True:
        token = user.get("token")
        user_id = user.get("id")
        if not user_id:
            user["activation_error"] = "Audiobookshelf did not return an account id to activate"
            user["isActive"] = False
        else:
            patched = await abs_patch(abs_url, abs_api_key, f"/api/users/{user_id}", {"isActive": True})
            if (patched or {}).get("error"):
                user["activation_error"] = patched["error"]
                user["isActive"] = False
            else:
                user.update((patched or {}).get("user") or {})
                user["isActive"] = True
        # Activation answers with the account, not with its token: keep the one
        # creation handed back, or the account would be made and left unusable.
        if token:
            user["token"] = token
    if not user:
        return created
    return {"user": user}


async def get_users(abs_url: str, abs_api_key: str) -> dict:
    """List the server's users, and the API token each one carries.

    ``/api/users`` answers with a token per user and is root/admin only, which is
    what lets one administrator credential hand every household member their own
    (``GET /api/users`` -> ``{"users": [...]}``, or ``{"error": ...}``).
    """
    return await abs_get(abs_url, abs_api_key, "/api/users")


async def update_user(abs_url: str, abs_api_key: str, user_id: str, payload: dict) -> dict:
    """Update one Audiobookshelf account (PATCH /api/users/{id}).

    Used for admin actions like turning an account on/off or setting a new
    password. Returns the server's answer (``{"success": ..., "user": ...}`` on
    success, or ``{"error": ...}``).
    """
    return await abs_patch(abs_url, abs_api_key, f"/api/users/{quote(str(user_id), safe='')}", payload)


async def authorize_token(abs_url: str, abs_api_key: str) -> dict:
    """Validate API token and get user/server info.

    Unused. Verified live against ABS 2.x with a working key: both ``/authorize``
    and ``/api/authorize`` return 404, so there is no path here to fix. Left as
    found rather than "corrected" to a route that also does not exist.
    """
    return await abs_get(abs_url, abs_api_key, "/authorize")


async def get_items_in_progress(abs_url: str, abs_api_key: str) -> dict:
    """Get user's in-progress items (better than /me/progress for continue listening)."""
    return await abs_get(abs_url, abs_api_key, "/api/me/items-in-progress")


async def get_listening_sessions(abs_url: str, abs_api_key: str, limit: int = 10) -> dict:
    """Get user's recent listening sessions."""
    return await abs_get(abs_url, abs_api_key, "/api/me/listening-sessions", params={"limit": limit})


async def sync_local_session(
    abs_url: str, abs_api_key: str, session_data: dict
) -> dict:
    """Sync a local (offline) playback session to the server.
    session_data should be a full PlaybackSession object with UUIDv4 id.
    """
    return await abs_post(abs_url, abs_api_key, "/api/session/local", json=session_data)


async def sync_session_position(
    abs_url: str, abs_api_key: str, session_id: str,
    current_time: float, time_listened: float, duration: float
) -> dict:
    """Sync position during active playback."""
    return await abs_post(
        abs_url, abs_api_key, f"/api/session/{session_id}/sync",
        json={"currentTime": current_time, "timeListened": time_listened, "duration": duration}
    )


async def close_session(
    abs_url: str, abs_api_key: str, session_id: str,
    current_time: float | None = None, duration: float | None = None
) -> dict:
    """Close a playback session, optionally with final position."""
    payload = {}
    if current_time is not None:
        payload["currentTime"] = current_time
    if duration is not None:
        payload["duration"] = duration
    return await abs_post(abs_url, abs_api_key, f"/api/session/{session_id}/close", json=payload if payload else None)


async def batch_update_progress(
    abs_url: str, abs_api_key: str, progress_updates: list[dict]
) -> dict:
    """Batch update progress for multiple items.
    Each update: {"libraryItemId": str, "currentTime": float, "duration": float, "isFinished": bool}
    """
    return await abs_patch(
        abs_url, abs_api_key, "/api/me/progress/batch/update",
        json={"progress": progress_updates}
    )


async def search_library_items(
    abs_url: str, abs_api_key: str, library_id: str, query: str, limit: int = 10
) -> dict:
    """Server-side search within a library (GET /api/libraries/:id/search)."""
    return await abs_get(
        abs_url, abs_api_key, f"/api/libraries/{library_id}/search",
        params={"q": query, "limit": limit},
    )


async def get_author(abs_url: str, abs_api_key: str, author_id: str, include: str | None = None) -> dict:
    """GET /api/authors/:id: ``include="items"`` returns the author's libraryItems."""
    params = {"include": include} if include else None
    return await abs_get(abs_url, abs_api_key, f"/api/authors/{author_id}", params=params)


async def get_personalized_shelves(abs_url: str, abs_api_key: str, library_id: str) -> dict:
    """User-personalized shelves for a library (GET /api/libraries/:id/personalized)."""
    return await abs_get(abs_url, abs_api_key, f"/api/libraries/{library_id}/personalized")


async def get_library_collections(abs_url: str, abs_api_key: str, library_id: str) -> dict:
    """Get collections in a library."""
    return await abs_get(abs_url, abs_api_key, f"/api/libraries/{library_id}/collections")


async def get_library_series(abs_url: str, abs_api_key: str, library_id: str) -> dict:
    """Get series in a library."""
    return await abs_get(abs_url, abs_api_key, f"/api/libraries/{library_id}/series")


async def get_user_playlists(abs_url: str, abs_api_key: str, library_id: str) -> dict:
    """Get user's playlists for a library.

    ABS mounts this router under ``/api``; verified live: with a working key,
    ``/api/libraries/{id}/playlists`` returns 200 and the bare path 404s.
    """
    return await abs_get(abs_url, abs_api_key, f"/api/libraries/{library_id}/playlists")


async def get_podcast_episode(
    abs_url: str, abs_api_key: str, item_id: str, episode_id: str
) -> dict:
    """Get details for a specific podcast episode.

    Unused, and ABS 2.x does not expose episodes as standalone items
    (``GET /api/items/{episodeId}`` is a 404; see
    ``docs/MEDIA_UPSTREAM_API_NOTES.md``); episodes come from the expanded
    podcast's ``media.episodes``. Left as found rather than pointed at a route
    that would still not work.
    """
    return await abs_get(abs_url, abs_api_key, f"/items/{item_id}/episodes/{episode_id}")

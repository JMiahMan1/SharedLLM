# services/execution/ha_client.py
"""
Asynchronous Home Assistant REST client using aiohttp.
"""
import logging
import re
import time
from contextlib import asynccontextmanager

import aiohttp

from services.execution import credential_alerts, ha_health, ha_snapshot
from services.execution.http_client import get_session, host_of

log = logging.getLogger("execution.ha_client")

# HA is on the LAN: a connect that has not completed in 5 s is not going to. The
# total stays long because some services (scripts, TTS) legitimately take time.
_TIMEOUT = aiohttp.ClientTimeout(total=45.0, connect=5.0)
#: Music Assistant can take ~30-45 s to resolve an artist/playlist's tracks before
#: playback starts, so ``media_player.play_media`` gets a longer timeout than the
#: default 45 s - above HomeHub's combined-play wrapper (70 s) and well under the
#: gateway's 120 s cap.
_PLAY_MEDIA_TIMEOUT = aiohttp.ClientTimeout(total=75.0, connect=5.0)


def _note(ha_url: str, exc: BaseException | None = None) -> None:
    """Tell ha_health how a call went: answered (any HTTP status) or unreachable."""
    if exc is None or isinstance(exc, aiohttp.ClientResponseError):
        ha_health.record_answer(ha_url)
    elif ha_health.is_unreachable_error(exc):
        ha_health.record_unreachable(ha_url, exc)


@asynccontextmanager
async def _ha_session(ha_url: str, verify: bool = True):
    """Yield the pooled HA session WITHOUT closing it (reused across calls)."""
    yield await get_session(host_of(ha_url), verify=verify)


def authorize_action(user_context: dict, domain: str, action: str) -> bool:
    """
    Validates if a user is authorized to perform a specific action.

    Only *physical security* actions live here, because they stay admin-only no
    matter who the entity is assigned to: opening a garage or disarming an alarm
    is not a household-permission decision. Everything else is gated per entity
    by `entity_access.verify_entity_access`, which honours entity protection --
    that is why `climate` is deliberately absent from this table. A setpoint is
    only as sensitive as the thermostat it belongs to.
    """
    is_admin = user_context.get("is_admin", False)
    # A voice can be imitated or replayed, so recognising one never opens the
    # house, whoever it sounds like.
    # A satellite assigned to someone stands in for them without proving who speaks: the same rule.
    by_voice = user_context.get("identified_by") in ("voice", "device")

    # SENSITIVE ACTIONS (Admins Only)
    sensitive_actions = {
        "lock": ["unlock", "open"],
        "cover": ["open"],
        "alarm_control_panel": ["alarm_disarm"],
    }

    if domain in sensitive_actions and action in sensitive_actions[domain] and (by_voice or not is_admin):
        reason = "recognised by voice" if by_voice else "non-admin"
        log.warning(f"[Security] BLOCK: {reason} user '{user_context.get('user')}' attempted '{action}' on '{domain}'")
        return False

    return True

def sanitize_entity_id(domain: str, llm_target: str) -> str:
    """
    Ensures the entity_id is well-formed for Home Assistant.
    Example: 'piano-lamp' -> 'light.piano_lamp'
    """
    if not llm_target:
        return ""

    # If already has a dot, assume it's domain.name and sanitize the name part
    if "." in llm_target:
        prefix, name = llm_target.split(".", 1)
        # Verify prefix matches domain or use domain if prefix is generic
        target_domain = prefix if prefix in ("light", "switch", "media_player", "climate", "cover", "sensor", "binary_sensor") else domain
    else:
        target_domain = domain
        name = llm_target

    # Strip non-alphanumeric, replace with underscore
    sanitized_name = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')
    return f"{target_domain}.{sanitized_name}"

def _error_message(body: str) -> str:
    """The hub's (or HA's) own words from an error body: its "message", else the text, short."""
    import json

    text = (body or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        return text[:300]
    if isinstance(data, dict):
        return str(data.get("message") or data.get("detail") or text)[:300]
    return text[:300]


async def call_service(
    ha_url: str,
    ha_token: str,
    domain: str,
    service: str,
    entity_id: str = "",
    service_data: dict | None = None,
    return_response: bool = False,
    origin: str | dict | None = None,
    source_device: str | None = None,
    timeout: aiohttp.ClientTimeout | None = None,
) -> dict:
    """Call a Home Assistant service and return the response JSON.

    ``origin`` names who asked (``weather rule Close the garage`` or a structured
    origin dict) and travels as ``X-Jarvis-Origin`` so the device history records it.
    """
    if not ha_url:
        log.error("[ha_client] ha_url is None or empty. Cannot call service.")
        return {"ok": False, "error": "Home Assistant URL not configured for this user."}

    headers = {"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"}
    if origin:
        import json as _json
        headers["X-Jarvis-Origin"] = _json.dumps(origin) if isinstance(origin, dict) else str(origin)[:120]
    if source_device:
        headers["X-Jarvis-Source-Device"] = str(source_device)
    url = f"{ha_url.rstrip('/')}/api/services/{domain}/{service}"
    if return_response:
        url += "?return_response"
    payload: dict = {}
    if entity_id:
        payload["entity_id"] = entity_id
    if service_data:
        payload.update(service_data)

    skip = ha_health.skip_reason(ha_url)
    if skip:
        log.warning(f"[ha_client] {domain}.{service} -> {entity_id or '(no target)'} skipped: {skip}")
        return {"ok": False, "error": skip, "ha_down": True}

    async with _ha_session(ha_url) as client:
        try:
            log.info(f"HA CALL: {domain}.{service} -> {entity_id or '(no target)'} | url={url} | payload={payload}")
            # ``media_player.play_media`` (track resolution + playback start) gets the
            # longer play-media timeout; everything else keeps the default 45 s, and an
            # explicit timeout always wins.
            effective_timeout = timeout
            if effective_timeout is None:
                effective_timeout = (_PLAY_MEDIA_TIMEOUT
                                     if domain == "media_player" and service == "play_media"
                                     else _TIMEOUT)
            async with client.post(url, headers=headers, json=payload, timeout=effective_timeout) as resp:
                _note(ha_url)
                if resp.status >= 400:
                    # The hub says why ({"message": ...}): "No playable items found" is an answer,
                    # "400 Bad Request" is not.
                    raise aiohttp.ClientResponseError(
                        resp.request_info, resp.history, status=resp.status,
                        message=_error_message(await resp.text()) or str(resp.reason or ""))
                log.info(f"[ha_client] {domain}.{service} OK (HTTP {resp.status})")
                if return_response:
                    service_response = await resp.json()
                    return {"ok": True, "status_code": resp.status, "service_response": service_response}
                return {"ok": True, "status_code": resp.status}
        except aiohttp.ClientResponseError as e:
            log.error(f"[ha_client] {domain}.{service} -> {entity_id or '(no target)'}: HTTP {e.status}: {e.message}")
            detail = e.message or str(e)
            if e.status in (401, 403):
                return {"ok": False, "error": "Your Home Assistant token is invalid or expired. Please update it in Jarvis.", "status_code": e.status}
            return {"ok": False, "error": f"HA returned {e.status}: {detail}", "status_code": e.status}
        except (aiohttp.ClientError, TimeoutError) as e:
            # A timeout used to fall to the generic branch below and return str(e),
            # which is "" for aiohttp's timeouts: the router saw no "unreachable",
            # skipped its direct fallback, and the person got an empty error.
            reason = ha_health.describe(e)
            log.error(f"[ha_client] Request error: {reason}")
            _note(ha_url, e)
            return {"ok": False, "error": f"{ha_health.UNREACHABLE}: {reason}"}
        except Exception as e:
            log.error(f"[ha_client] Unexpected error: {e}")
            return {"ok": False, "error": str(e) or type(e).__name__}

async def get_state(ha_url: str, ha_token: str, entity_id: str, account: str = "") -> dict | None:
    """Retrieve the current state of an HA entity."""
    if not ha_url:
        log.error("[ha_client] ha_url is None or empty. Cannot get state.")
        return None

    if ha_health.skip_reason(ha_url):
        return None
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/states/{entity_id}"

    async with _ha_session(ha_url) as client:
        try:
            log.debug(f"[ha_client] GET {url}")
            async with client.get(url, headers=headers, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                if resp.status == 404:
                    return None
                resp.raise_for_status()
                payload = await resp.json()
                await credential_alerts.auth_ok("home_assistant", account or "stored login")
                return payload
        except Exception as e:
            _note(ha_url, e)
            status = getattr(e, "status", None)
            if status in (401, 403):
                await credential_alerts.auth_failed("home_assistant", account or "stored login", f"HTTP {status}")
            log.error(f"[ha_client] get_state({entity_id}) failed: {type(e).__name__}: {ha_health.describe(e)}")
            return None

async def get_all_states(ha_url: str, ha_token: str, account: str = "") -> list:
    """Retrieve all entity states from HA."""
    return await get_states(ha_url, ha_token, account)

async def get_config(ha_url: str, ha_token: str) -> dict:
    """Retrieve the core configuration from HA."""
    if not ha_url:
        return {}
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/config"
    if ha_health.skip_reason(ha_url):
        return {}
    async with _ha_session(ha_url) as client:
        try:
            async with client.get(url, headers=headers, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                resp.raise_for_status()
                return await resp.json()
        except Exception as e:
            _note(ha_url, e)
            log.error(f"[ha_client] get_config failed: {ha_health.describe(e)}")
            return {}

async def get_config_entries(ha_url: str, ha_token: str, domain: str = "") -> list:
    """Retrieve config entries from HA, optionally filtered by domain."""
    if not ha_url:
        return []
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/config/config_entries/entry"
    if domain:
        url += f"?domain={domain}"
    if ha_health.skip_reason(ha_url):
        return []
    async with _ha_session(ha_url) as client:
        try:
            async with client.get(url, headers=headers, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                resp.raise_for_status()
                return await resp.json()
        except Exception as e:
            _note(ha_url, e)
            log.error(f"[ha_client] get_config_entries failed: {ha_health.describe(e)}")
            return []

async def find_mass_config_entry(ha_url: str, ha_token: str) -> str:
    """Find the Music Assistant config entry ID from HA."""
    entries = await get_config_entries(ha_url, ha_token, "music_assistant")
    for entry in entries:
        if entry.get("domain") == "music_assistant":
            entry_id = entry.get("entry_id", "")
            log.info(f"[ha_client] Found MA config entry: {entry_id}")
            return entry_id
    return ""

async def get_states(ha_url: str, ha_token: str, account: str = "", strict: bool = False) -> list:
    """Retrieve all states from HA.

    ``strict`` makes a failed read raise instead of returning an empty list.
    Most callers only want the states and treat an outage as "nothing to do",
    but a route that answers a person has to be able to tell an unreachable
    Home Assistant from a house with no entities - otherwise it says "found 0
    matching entities", which is a claim about their home.
    """
    if not ha_url:
        log.error("[ha_client] ha_url is None or empty. Cannot get states.")
        if strict:
            raise RuntimeError("Home Assistant URL is not configured")
        return []

    skip = ha_health.skip_reason(ha_url)
    if skip:
        if strict:
            raise ConnectionError(skip)
        return []
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/states"

    async with _ha_session(ha_url) as client:
        try:
            log.info(f"[ha_client] GET {url}")
            async with client.get(url, headers=headers, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                resp.raise_for_status()
                payload = await resp.json()
                await credential_alerts.auth_ok("home_assistant", account or "stored login")
                if isinstance(payload, list):
                    ha_snapshot.remember(ha_url, payload)
                return payload
        except Exception as e:
            _note(ha_url, e)
            status = getattr(e, "status", None)
            if status in (401, 403):
                await credential_alerts.auth_failed("home_assistant", account or "stored login", f"HTTP {status}")
            log.error(f"[ha_client] get_states failed: {type(e).__name__}: {ha_health.describe(e)}")
            if strict:
                raise
            return []  # Ensure empty list on error

async def get_history(ha_url: str, ha_token: str, entity_id: str, days: int = 1) -> list:
    """Retrieve history for a specific entity from HA."""
    if not ha_url:
        log.error("[ha_client] ha_url is None or empty. Cannot get history.")
        return []

    import datetime
    start_time = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/history/period/{start_time}"
    params = {"filter_entity_id": entity_id, "no_attributes": ""}
    if ha_health.skip_reason(ha_url):
        return []

    async with _ha_session(ha_url) as client:
        try:
            log.info(f"[ha_client] GET {url}")
            async with client.get(url, headers=headers, params=params, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                resp.raise_for_status()
                data = await resp.json()
                # HA returns a list of lists (one per entity)
                return data[0] if data else []
        except Exception as e:
            _note(ha_url, e)
            log.error(f"[ha_client] get_history({entity_id}) failed: {ha_health.describe(e)}")
            return []

async def get_logbook(ha_url: str, ha_token: str, entity_id: str, days: int = 1) -> list:
    """Retrieve logbook entries for a specific entity from HA."""
    if not ha_url:
        log.error("[ha_client] ha_url is None or empty. Cannot get logbook.")
        return []

    import datetime
    start_time = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/logbook/{start_time}"
    params = {"entity": entity_id}
    if ha_health.skip_reason(ha_url):
        return []

    async with _ha_session(ha_url) as client:
        try:
            log.info(f"[ha_client] GET {url} | entity={entity_id}")
            async with client.get(url, headers=headers, params=params, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                resp.raise_for_status()
                return await resp.json()
        except Exception as e:
            _note(ha_url, e)
            log.error(f"[ha_client] get_logbook({entity_id}) failed: {ha_health.describe(e)}")
            return []


async def hub_get_json(ha_url: str, ha_token: str, path: str, params: dict | None = None) -> dict | list | None:
    """GET a JSON endpoint from the home hub (HomeHub or HA)."""
    if not ha_url:
        return None
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}{path}"
    if ha_health.skip_reason(ha_url):
        return None
    async with _ha_session(ha_url) as client:
        try:
            async with client.get(url, headers=headers, params=params, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                if resp.status >= 400:
                    return None
                return await resp.json(content_type=None)
        except Exception as e:
            _note(ha_url, e)
            log.error(f"[ha_client] hub_get_json({path}) failed: {ha_health.describe(e)}")
            return None

_AREA_TEMPLATE = """
    [
      {%- for state in states %}
      {
        "eid": "{{ state.entity_id }}",
        "a": "{{ area_name(state.entity_id) or '' }}"
      }{{ "," if not loop.last }}
      {%- endfor %}
    ]
    """
_TEMPLATE_DENIED_WARNED: set[str] = set()


async def _render_areas(ha_url: str, ha_token: str) -> dict:
    """entity_id -> area name through HA's template API. Raises on HTTP errors."""
    skip = ha_health.skip_reason(ha_url)
    if skip:
        raise ConnectionError(skip)
    headers = {"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"}
    try:
        async with _ha_session(ha_url) as client, client.post(
            f"{ha_url.rstrip('/')}/api/template", headers=headers, json={"template": _AREA_TEMPLATE}, timeout=_TIMEOUT
        ) as resp:
            _note(ha_url)
            resp.raise_for_status()
            raw_data = await resp.json(content_type=None)
    except Exception as e:
        _note(ha_url, e)
        raise
    if isinstance(raw_data, list):
        return {item["eid"]: item["a"] for item in raw_data if item.get("a")}
    return {}


async def get_areas(ha_url: str, ha_token: str, account: str = "") -> dict:
    """Retrieve mapping of entity_id to area_name using HA Template API.

    Home Assistant serves ``/api/template`` to admin users only, so a family
    member's perfectly valid token gets 401 here. That is a permission answer,
    not a dead login: it must not raise a credential alert (it did, about once a
    minute, and flapped against the calls that succeeded). Areas are household
    metadata every user already sees through ``/api/states``, so the household
    token (``HA_TOKEN``, an admin's) answers instead when it serves the same HA.
    """
    if not ha_url:
        return {}
    try:
        areas = await _render_areas(ha_url, ha_token)
        await credential_alerts.auth_ok("home_assistant", account or "stored login")
        return areas
    except Exception as e:
        if getattr(e, "status", None) not in (401, 403):
            log.error(f"[ha_client] get_areas failed: {e}")
            return {}
    from services import config

    household_url, household_token = "", ""
    if config.home_assistant_enabled():
        household_url, household_token = config.HA_URL or "", config.HA_TOKEN or ""
    if household_token and household_token != ha_token and host_of(household_url) == host_of(ha_url):
        try:
            return await _render_areas(household_url, household_token)
        except Exception as e:
            log.error(f"[ha_client] get_areas failed with the household token too: {e}")
            return {}
    if ha_url not in _TEMPLATE_DENIED_WARNED:
        _TEMPLATE_DENIED_WARNED.add(ha_url)
        log.warning(
            "[ha_client] %s: area names need an HA admin token for /api/template; "
            "set HA_TOKEN to an admin's long-lived token to resolve rooms by area",
            ha_url,
        )
    return {}

async def get_hidden_entities(ha_url: str, ha_token: str) -> set[str]:
    """Entity ids the hub has hidden (a duplicate device's copy, services/homehub/duplicates.py).

    They still work; Jarvis only leaves them out of its lists. A plain Home Assistant has no such route (404)
    and hides nothing here. Any other failure is logged and answers an empty set: the lists then show the
    hidden copies too, which is the state before anything was hidden, never a missing device.
    """
    if not ha_url or ha_health.skip_reason(ha_url):
        return set()
    headers = {"Authorization": f"Bearer {ha_token}"}
    url = f"{ha_url.rstrip('/')}/api/homehub/hidden_entities"
    try:
        async with _ha_session(ha_url) as client, client.get(url, headers=headers, timeout=_TIMEOUT) as resp:
            if resp.status == 404:
                return set()
            resp.raise_for_status()
            data = await resp.json(content_type=None)
    except Exception as e:
        log.warning("[ha_client] could not read the hub's hidden entities, showing every copy: %s",
                    ha_health.describe(e))
        return set()
    ids = data.get("entity_ids") if isinstance(data, dict) else None
    return {str(x) for x in ids or [] if isinstance(x, str)}


_ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
# media_player -> remote lookups barely change; one HA round-trip per key press
# would make the Remote page's d-pad feel sluggish.
_REMOTE_CACHE: dict[tuple[str, str], tuple[float, str]] = {}
_REMOTE_CACHE_TTL = 600.0


async def _render_template(ha_url: str, ha_token: str, template: str) -> str | None:
    headers = {"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"}
    url = f"{ha_url.rstrip('/')}/api/template"
    if ha_health.skip_reason(ha_url):
        return None
    async with _ha_session(ha_url) as client:
        try:
            async with client.post(url, headers=headers, json={"template": template}, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                resp.raise_for_status()
                return (await resp.text()).strip()
        except Exception as e:
            _note(ha_url, e)
            log.warning(f"[ha_client] template render failed: {type(e).__name__}: {ha_health.describe(e)}")
            return None


def _remote_by_name(all_states: list, media_entity_id: str) -> str | None:
    """A remote.* entity whose name matches the media player's (heuristic)."""
    media_friendly = ""
    for state in all_states:
        if state.get("entity_id") == media_entity_id:
            media_friendly = (state.get("attributes", {}).get("friendly_name") or "").lower()
            break
    media_short = media_entity_id.split(".")[-1].replace("_", " ")
    for state in all_states:
        eid = state.get("entity_id", "")
        if not eid.startswith("remote."):
            continue
        friendly = (state.get("attributes", {}).get("friendly_name") or "").lower()
        if (media_friendly and media_friendly in friendly) or (media_short and media_short in friendly):
            return eid
    base = media_entity_id.replace("media_player.", "remote.", 1)
    if any(state.get("entity_id") == base for state in all_states):
        return base
    return None


async def find_companion_remote(ha_url: str, ha_token: str, media_entity_id: str) -> str:
    """The ``remote.*`` entity that sends keys to the same device as a media player.

    The two are rarely named alike (``media_player.den_tv`` may be driven by
    ``remote.den_tv_remote``, ``media_player.playroom_tv`` by
    ``remote.upstairs_roku``), and Home Assistant answers a service call to a
    non-existent entity with success -- so guessing the name made remote keys
    vanish silently. Ask HA's device registry first, then match by name, and only
    then fall back to the same-named entity.
    """
    key = (ha_url, media_entity_id)
    hit = _REMOTE_CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _REMOTE_CACHE_TTL:
        return hit[1]

    from services.execution import capability_index

    idx = await capability_index.routing_index(ha_url, ha_token, "companion remote")
    if idx is not None:
        # The hub's index: an entity that sends remote keys, on the same device, else in the same area.
        near = idx.nearby(media_entity_id, any_of=("remote_command",))
        if not near:
            raise LookupError(f"The hub has no remote control for {media_entity_id} on its device or in its area")
        _REMOTE_CACHE[key] = (now, near[0])
        return near[0]

    remote: str | None = None
    if _ENTITY_ID_RE.match(media_entity_id):
        rendered = await _render_template(
            ha_url,
            ha_token,
            "{% set d = device_id('" + media_entity_id + "') %}"
            "{% if d %}{{ device_entities(d) | select('match', 'remote\\.') | first | default('', true) }}{% endif %}",
        )
        if rendered and _ENTITY_ID_RE.match(rendered) and rendered.startswith("remote."):
            remote = rendered
    if not remote:
        remote = _remote_by_name(await get_states(ha_url, ha_token), media_entity_id)
    remote = remote or media_entity_id.replace("media_player.", "remote.", 1)
    _REMOTE_CACHE[key] = (now, remote)
    return remote


async def resolve_entity_by_name(ha_url: str, ha_token: str, device_name: str, domain: str = "media_player", media_type: str | None = None) -> str | None:
    """
    Resolve a human-readable device name to an HA entity_id.
    Searches all states for entities matching the device_name in their friendly_name or entity_id.
    Prefers exact matches over partial matches. Name-match score always dominates:
    capability bonuses only break ties between candidates with the same name-match
    score, so a well-named entity is never beaten by an unrelated capable one.

    When media_type is provided:
    - "music": prefers entities with Music Assistant Queue (active_queue attribute)
    - "video": prefers entities with Cast capability (Default Media Receiver) or Android TV (device_class=tv)
    """
    if not ha_url or not device_name:
        return None

    states = await get_states(ha_url, ha_token)
    if not states:
        return None

    search = device_name.lower().strip()
    candidates = []

    for state in states:
        entity_id = state.get("entity_id", "")
        if not entity_id.startswith(f"{domain}."):
            continue

        friendly_name = state.get("attributes", {}).get("friendly_name", "").lower()
        eid_base = entity_id.lower().replace(f"{domain}.", "")

        # Name-match score. This always outranks capability bonuses so an
        # unrelated but capable entity can never beat a well-named one.
        name_score = 0

        # Exact friendly name match (highest priority)
        if friendly_name == search:
            name_score += 100
        # Exact entity_id base match (e.g., "den_tv" matches "media_player.den_tv")
        elif eid_base == search.replace(" ", "_"):
            name_score += 90
        # Starts with search (e.g., "den tv" matches "den tv cast")
        elif friendly_name.startswith(search):
            name_score += 50
        elif eid_base.startswith(search.replace(" ", "_")):
            name_score += 40
        # Contains search (fallback)
        elif search in friendly_name:
            name_score += 10
        elif search.replace(" ", "_") in eid_base:
            name_score += 5

        # Bonus for word-level matches
        for word in search.split():
            if word in friendly_name:
                name_score += 3
            if word in eid_base:
                name_score += 2

        # Penalty for numeric suffixes (e.g., "den_tv_2" when searching "den tv")
        if search.replace(" ", "_") in eid_base and eid_base != search.replace(" ", "_") and any(c.isdigit() for c in eid_base.split("_")[-1:]):
            name_score -= 5

        # Capability bonuses break ties between equal name scores only.
        bonus = 0
        attrs = state.get("attributes", {})
        device_class = attrs.get("device_class", "")
        if device_class == "tv":
            bonus += 200
        elif device_class == "speaker":
            bonus += 50

        # Context-aware bonuses based on media_type
        if media_type == "music":
            # Prefer Music Assistant Queue entities for music playback
            if attrs.get("active_queue"):
                bonus += 500
            if attrs.get("mass_player_type"):
                bonus += 200
        elif media_type == "video":
            # Prefer Cast-capable or Android TV entities for video
            if attrs.get("app_name") == "Default Media Receiver":
                bonus += 500
            if attrs.get("app_name") == "com.google.android.apps.mediashell":
                bonus += 400
            if device_class == "tv":
                bonus += 300

        if name_score > 0 or bonus > 0:
            candidates.append((name_score, bonus, entity_id))

    if not candidates:
        return None

    # Name match dominates; capability bonuses only break ties.
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


async def get_services(ha_url: str, ha_token: str) -> list[dict]:
    """Fetch available Home Assistant service domains and services from /api/services."""
    if not ha_url or not ha_token:
        return []
    headers = {"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"}
    url = f"{ha_url.rstrip('/')}/api/services"
    if ha_health.skip_reason(ha_url):
        return []
    async with _ha_session(ha_url) as client:
        try:
            async with client.get(url, headers=headers, timeout=_TIMEOUT) as resp:
                _note(ha_url)
                if resp.status == 200:
                    data = await resp.json()
                    return data if isinstance(data, list) else []
        except Exception as e:
            _note(ha_url, e)
            log.debug(f"[ha_client] get_services failed: {e}")
    return []


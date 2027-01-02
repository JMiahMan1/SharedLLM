# services/execution/schemas.py
"""
Pydantic schemas for all Execution Bridge endpoints.
Strict validation is the primary defense against malformed gateway payloads.
"""
import ast
import json
import re
import typing
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _accepts_none(annotation: Any) -> bool:
    """Whether a field's type allows None (``str | None``, ``Optional[str]``, ``Any``)."""
    if annotation is Any or annotation is type(None):
        return True
    return type(None) in typing.get_args(annotation)


def _structured(text: str, annotation: Any) -> Any:
    """``text`` as the list or object it spells, for a field that takes one and takes no text; else as it is."""
    kinds = _kinds(annotation)
    if str in kinds or Any in kinds or not kinds & {list, dict}:
        return text
    for read in (json.loads, ast.literal_eval):
        try:
            value = read(text)
        except (ValueError, SyntaxError, RecursionError, MemoryError):
            continue
        return value if type(value) in kinds else text
    return text


def _kinds(annotation: Any) -> set[Any]:
    """The kinds of value a field takes: ``list[str] | None`` -> {list, NoneType}; a model counts as an object."""
    origin = get_origin(annotation)
    if origin is Annotated:
        return _kinds(get_args(annotation)[0])
    if origin in (Union, UnionType):
        return set().union(*(_kinds(a) for a in get_args(annotation)))
    if origin is Literal:
        return {type(a) for a in get_args(annotation)}
    kind = origin or annotation
    return {dict} if isinstance(kind, type) and issubclass(kind, BaseModel) else {kind}


class BaseRequest(BaseModel):
    workspace_id: str | None = None
    model_config = {"extra": "ignore"}

    @model_validator(mode='before')
    @classmethod
    def handle_common_aliases(cls, data: Any) -> Any:
        """Automatically map common hallucinations to schema-correct fields."""
        if isinstance(data, dict):
            field_names = set(cls.model_fields.keys()) if hasattr(cls, 'model_fields') else set()

            # Map 'tool_name' or 'function_name' to 'action' (common LLM hallucination)
            if "action" not in data and "action" in field_names:
                if "tool_name" in data:
                    data["action"] = data["tool_name"]
                elif "function_name" in data:
                    data["action"] = data["function_name"]
                elif "command" in data:
                    data["action"] = data["command"]
                elif "operation" in data:
                    data["action"] = data["operation"]
                elif "message" in data or "text_to_voice" in data:
                    data["action"] = "send"
                elif "token" in data:
                    data["action"] = "messages"

            # Map 'target' to 'action' if action is missing and schema has action
            if "action" not in data and "action" in field_names and "target" in data:
                data["action"] = data["target"]

            # Map 'request' or 'parameters' to 'payload' (common LLM hallucination)
            if "payload" not in data and "payload" in field_names:
                if "request" in data:
                    data["payload"] = data["request"]
                elif "parameters" in data:
                    data["payload"] = data["parameters"]
                elif "input" in data:
                    data["payload"] = data["input"]

            # Map 'action' to 'payload' for schema-only actions (e.g. TalkRequest)
            if "payload" not in data and "payload" in field_names and "action" in data:
                action = data.get("action")
                if action == "send" or action == "messages":
                    # If we have message/text_to_voice/token, put it in payload
                    if "message" in data:
                        data["payload"] = data["message"]
                    elif "text_to_voice" in data:
                        data["payload"] = data["text_to_voice"]
                    elif "token" in data:
                        data["payload"] = data["token"]
                    elif "text" in data:
                        data["payload"] = data["text"]
                    elif "content" in data:
                        data["payload"] = data["content"]

            # Map 'git_status' to 'status', etc.
            if "action" in data and isinstance(data["action"], str) and data["action"].startswith("git_"):
                data["action"] = data["action"].replace("git_", "")

            # Map 'file_path', 'repository_path', or 'file' to 'path'
            if "path" not in data and "path" in field_names:
                if "file_path" in data:
                    data["path"] = data["file_path"]
                elif "repository_path" in data:
                    data["path"] = data["repository_path"]
                elif "file" in data:
                    data["path"] = data["file"]

            # Map 'message' to 'commit_message' or vice-versa
            if "commit_message" in field_names:
                if "message" in data and "commit_message" not in data:
                    data["commit_message"] = data["message"]
                if "commit_message" in data and "message" not in data:
                    data["message"] = data["commit_message"]

            # Map 'limit' to 'limit_lines' and 'offset' to 'offset_lines'
            if "limit" in data and "limit_lines" not in data:
                data["limit_lines"] = data["limit"]
            if "offset" in data and "offset_lines" not in data:
                data["offset_lines"] = data["offset"]

            # Map 'query' to 'search_query' or 'query_text' where applicable
            if "search_query" in field_names and "search_query" not in data and "query" in data:
                data["search_query"] = data["query"]
            if "query_text" in field_names and "query_text" not in data and "query" in data:
                data["query_text"] = data["query"]

            # Map 'response_format' to 'format' where applicable
            if "format" in field_names and "format" not in data and "response_format" in data:
                data["format"] = data["response_format"]

            # A model often sends a list or an object as its JSON text ('["John 3:16", "Psalm 23"]'): read it as meant.
            for field_name, field_info in cls.model_fields.items():
                value = data.get(field_name)
                if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
                    data[field_name] = _structured(value, field_info.annotation)

            # Normalize empty strings to None for optional fields only. A field
            # that defaults to "" but cannot hold None (``item: str = ""``) keeps
            # its "": turning it into None 422'd every driving event the phone sent.
            for field_name in field_names:
                field_info = cls.model_fields.get(field_name)
                if (
                    field_info is not None
                    and not field_info.is_required()
                    and field_name in data
                    and data[field_name] == ""
                    and _accepts_none(field_info.annotation)
                ):
                    data[field_name] = None

        return data

class UserContext(BaseModel):
    """Resolved user credentials forwarded by the Gateway."""
    model_config = {"extra": "ignore"}
    user: str
    is_admin: bool = False
    #: A child or teen (Identity family_role): web video is always searched and screened strictly.
    is_minor: bool = False
    #: Identity family_role ("father"/"mother"/"child"/"teen"/"adult_child"/"other"); the
    #: gateway resolves it. Parents/guardians (father/mother) or admins may target another
    #: member's devices with a timer (handlers/timer.py target_user).
    family_role: str | None = None
    #: "voice" when the person was recognised by their voice alone.
    identified_by: str | None = None
    #: "assistant" when voice or chat acts: only entities the hub exposes to voice may be controlled
    #: (entity_access.verify_entity_access, voice_exposure.py).
    via: str | None = None
    #: The hub's ``assist_satellite.*`` entity the request was spoken to (satellite_timers.py).
    voice_satellite: str | None = None
    #: IANA zone the person's wall-clock times mean (handlers/timer.py). Propagated by
    #: the Gateway when it knows one (agent_loop.py); when absent the household zone
    #: (services/common/household_tz.py) resolves it, then the server's own local zone.
    timezone: str | None = None
    ha_url: str | None = None
    ha_token: str | None = None
    nextcloud_url: str | None = None
    nextcloud_user: str | None = None
    nextcloud_pass: str | None = None
    github_token: str | None = None
    gitlab_token: str | None = None
    git_token: str | None = None
    git_url: str | None = None
    git_user: str | None = None
    api_key: str | None = None
    audiobookshelf_url: str | None = None
    audiobookshelf_user: str | None = None
    audiobookshelf_pass: str | None = None
    audiobookshelf_api_key: str | None = None
    # Music Assistant: the person's server and their own account's token, from Identity
    # (services/identity/music_assistant.py; docs/PER_USER_CREDENTIALS.md).
    mass_url: str | None = None
    mass_token: str | None = None
    #: "own" (their own server), "household" (HomeHub's integration) or "absent".
    mass_server: str | None = None
    #: Their account id on the household Music Assistant: hub calls act as them with it.
    mass_user_id: str | None = None
    #: Why there is no usable Music Assistant, to say as is.
    mass_error: str | None = None
    preferred_tts_voice: str | None = None
    calendar_settings: dict | None = None  # per-user calendar integration prefs (Identity UserCalendarSetting)




class IdentityRequest(BaseRequest):
    user_context: UserContext
    action: Literal["list", "import_nextcloud", "discover", "create", "delete"]
    username: str | None = None
    display_name: str | None = None
    role: str | None = None
    is_admin: bool = False

class IdentityManageRequest(BaseRequest):
    """
    Extended identity management: user profile updates, device assignments,
    API key management, and credential rotation.
    """
    user_context: UserContext
    action: Literal["update_password", "update_user", "assign_device", "list_devices", "generate_key", "revoke_key", "list_keys", "get_profile"]
    username: str | None = None
    display_name: str | None = None
    category: str | None = None
    is_admin: bool | None = None

class ExecutionResult(BaseModel):
    model_config = {"extra": "ignore"}
    status: Literal["SUCCESS", "FAILURE", "PARTIAL", "ERROR"]
    message: str
    service: str
    detail: dict[str, Any] | None = None
    events: list[dict] | None = None  # structured calendar events (calendar_read)

    @classmethod
    def ok(cls, message: str, service: str = "execution", detail: dict[str, Any] | None = None, events: list[dict] | None = None) -> "ExecutionResult":
        return cls(status="SUCCESS", message=message, service=service, detail=detail, events=events)

    @classmethod
    def fail(cls, message: str, service: str = "execution", detail: dict[str, Any] | None = None) -> "ExecutionResult":
        return cls(status="FAILURE", message=message, service=service, detail=detail)


class GitExecutionResult(ExecutionResult):
    """Specific result for Git operations."""
    pass

class DiagnosticRequest(BaseRequest):
    user_context: UserContext
    service: str = "execution"
    lines: int = 50


class LLMInfoRequest(BaseRequest):
    """Query Alpaca/Ollama for model and system information."""
    user_context: UserContext
    action: str = Field("list", description="Action: 'list' (available models), 'ps' (loaded models), 'version' (server version), 'show' (model details)")
    model: str | None = Field(None, description="Model name for 'show' action (e.g., 'qwen3.6-35b-a3b:q4_k_m')")


class LlmRuntimeStatusQuery(BaseRequest):
    """Query live Alpaca runtime and persisted Identity model assignments."""
    user_context: UserContext | None = None
    include_available: bool = False


# Media / Music
class MediaPlayRequest(BaseRequest):
    """Unified media play request supporting all content types and devices."""
    user_context: UserContext
    entity_id: str | None = Field(None, description="HA media_player entity ID (optional if device_name provided)")
    device_name: str | None = Field(None, description="Human-readable device name (e.g., 'Den TV', 'Sunroom speaker')")
    query: str | None = Field(None, description="Search query: song/album/artist name, video title, podcast name, audiobook title, or URL")
    media_type: str | None = Field(None, description="Content type: 'music', 'video', 'podcast', 'audiobook', 'radio', 'url', 'announcement'")
    media_content_id: str | None = Field(None, description="Direct URL or media ID (bypasses search)")
    media_content_type: str | None = Field(None, description="HA media_content_type hint (e.g., 'music', 'video', 'url', 'audio/wav'); 'genre' searches Music Assistant playlists and radio first")
    fallback_query: str | None = Field(None, description="One relaxed search to try when the query finds no music (e.g. 'worship' after 'worship music')")
    enqueue: Literal["add", "next", "replace"] | None = Field("replace", description="Queue behavior for Music Assistant")
    volume: float | None = Field(None, ge=0.0, le=1.0, description="Set volume before playback")
    search_everywhere: bool = Field(False, description="Search every media source that is set up (Music Assistant, "
                                    "Audiobookshelf, video on a screen, the book library) for query and play the best "
                                    "match, ask between two equally good kinds, or say what was searched")
    pick: dict | None = Field(None, description="An option from a search_everywhere question, played as is")


class MediaTransportRequest(BaseRequest):
    user_context: UserContext
    entity_id: str | None = None
    device_name: str | None = None
    command: Literal[
        "pause", "resume", "stop", "next", "previous",
        "volume_up", "volume_down", "volume_set", "volume_mute", "mute", "volume_unmute",
        "home", "power_off", "power_on", "back", "play", "seek",
        "shuffle_set", "repeat_set", "join", "unjoin",
        # Audiobook transport: relative seek, chapter navigation, speed, sleep timer.
        "seek_relative", "chapter_next", "chapter_previous", "chapter_goto", "speed", "sleep",
        # Remote-control keys (TV d-pad and menu), sent as remote key presses.
        "up", "down", "left", "right", "select", "menu",
    ]
    volume_level: float | None = Field(None, ge=0.0, le=1.0)
    position: float | None = Field(None, ge=0.0, description="Seek target in seconds (command='seek')")
    seconds: float | None = Field(None, description="Relative seek seconds; negative rewinds (command='seek_relative')")
    chapter: int | None = Field(None, ge=1, description="1-based chapter number (command='chapter_goto')")
    rate: float | None = Field(None, ge=0.5, le=3.0, description="Playback speed 0.5..3.0 (command='speed')")
    minutes: float | None = Field(None, gt=0, description="Sleep timer length in minutes (command='sleep')")
    end_of_chapter: bool | None = Field(None, description="Pause at the end of the current chapter (command='sleep')")
    muted: bool | None = Field(None, description="Mute target state (command='volume_mute')")
    shuffle: bool | None = Field(None, description="Shuffle target state (command='shuffle_set')")
    repeat: Literal["off", "one", "all"] | None = Field(None, description="Repeat mode (command='repeat_set')")
    group_members: list[str] | None = Field(None, description="Extra player entity ids to join (command='join')")


class MediaStateSyncRequest(BaseRequest):
    """Sync request for local or remote media state."""
    user_context: UserContext
    entity_id: str = Field("local", description="Playback target (e.g. 'local' or HA entity_id)")
    state: str = Field("idle", description="Playback state (playing, paused, idle)")
    media_type: str | None = None
    query: str | None = None
    media_content_id: str | None = None
    position: float | None = 0.0
    duration: float | None = 0.0
    volume_level: float | None = None
    is_volume_muted: bool | None = None
    media_title: str | None = None
    media_artist: str | None = None
    media_album: str | None = None
    media_position_updated_at: str | None = None
    shuffle: bool | None = None
    repeat: str | None = None
    group_members: list | None = None
    app_name: str | None = None
    icon_kind: str | None = None
    ma_player_id: str | None = None
    queue: list | None = None



# Lights
class LightControlRequest(BaseRequest):
    user_context: UserContext
    entity_id: str
    action: Literal["turn_on", "turn_off", "toggle"]
    brightness_pct: int | None = Field(None, ge=0, le=100)
    color_temp: int | None = None
    rgb_color: tuple[int, int, int] | None = None


class LightsControlRequest(BaseRequest):
    """Several lights (or switches) at once: "turn off the kitchen lights" when no group holds them.

    ``label`` is what the person called them ("kitchen lights"); the answer
    names them so, and says which ones did not do it (``handlers.light.handle_lights``).
    """
    user_context: UserContext
    entity_ids: list[str] = Field(..., min_length=1, max_length=50)
    action: Literal["turn_on", "turn_off"]
    label: str = Field("", max_length=120)
    #: entity id -> the name the person knows it by (spoken_names: a generic "Light" is named from its id).
    names: dict[str, str] = Field(default_factory=dict)
    brightness_pct: int | None = Field(None, ge=0, le=100)


class NightLightRequest(BaseRequest):
    user_context: UserContext
    action: Literal["turn_on", "turn_off"] = "turn_on"
    room: str | None = None
    brightness_pct: int | None = Field(None, ge=1, le=25)


# ESPHome direct control
class EsphomeRequest(BaseRequest):
    """Control an ESPHome device directly over its native API.

    Devices are configured in Identity GlobalSetting 'esphome_devices'.
    """
    user_context: UserContext
    action: Literal["list", "call", "configure_jarvis", "ota", "forget"]
    device: str = Field(..., description="Device name from esphome_devices setting")
    entity: str | None = Field(None, description="Entity name/object_id on the device")
    params: dict | None = Field(None, description="Command parameters (state, brightness_pct, mode, ...)")


class EsphomePairRequest(BaseRequest):
    """Add a companion device as the calling user (see esphome_client pairing).

    step: discover (devices on the LAN), start (the device shows its code, if
    it has a screen), finish (confirm the code, or adopt a screenless device).
    """
    user_context: UserContext
    step: Literal["discover", "start", "finish"]
    host: str | None = Field(None, description="Device address (IP or name.local)")
    port: int = Field(6053, description="ESPHome native API port")
    code: str | None = Field(None, description="The code the device shows (code pairing)")
    kind: str | None = Field(None, description="watch | speaker | screen | assistant | light (defaults from the device)")
    jarvis_url: str | None = Field(
        None, description="Set by the gateway: the address the user reached Jarvis at, handed to the device"
    )


# Generic HA Service Call
class HAServiceRequest(BaseRequest):
    user_context: UserContext
    domain: str          # e.g. "light", "switch", "media_player"
    service: str         # e.g. "turn_on", "play_media"
    entity_id: str
    service_data: dict[str, Any] | None = None
    origin: dict[str, Any] | None = None
    source_device: str | None = None

class ClimateRequest(BaseRequest):
    user_context: UserContext
    entity_id: str
    temperature: float

class SecurityRequest(BaseRequest):
    user_context: UserContext
    entity_id: str
    action: Literal["lock", "unlock", "open", "close", "status"]

class LogbookRequest(BaseRequest):
    user_context: UserContext
    entity_id: str
    days: int = Field(1, ge=1, le=7)


class HomeEventsQueryRequest(BaseRequest):
    """Query the home device command journal and history timeline."""
    user_context: UserContext
    entity_id: str | None = None
    device: str | None = None
    area: str | None = None
    query: str | None = None
    start: str | None = None
    end: str | None = None
    days: int = Field(1, ge=1, le=30)
    kind: str | None = None
    who: str | None = None
    limit: int = Field(100, ge=1, le=500)


class TodoListRequest(BaseRequest):
    """The home's to-do lists (homehub ``todo.*``: Reminders-style lists and the shopping list).

    ``add`` puts ``item`` (or each of ``items``) on ``list_name``; ``list``
    reads what is still to do (``include_completed`` for the rest);
    ``complete`` / ``uncomplete`` tick an item off or back on and ``remove``
    deletes it, found by its words; ``lists`` names every list. With one list
    in the home ``list_name`` may be left out; with more, the reply asks which.
    """

    user_context: UserContext
    action: Literal["add", "list", "complete", "uncomplete", "remove", "lists"] = "list"
    list_name: str | None = None
    item: str | None = None
    items: list[str] | None = None
    include_completed: bool = False


# Announcements
class AnnouncementRequest(BaseRequest):
    user_context: UserContext
    entity_id: str | None = Field(None, description="Exact HA entity ID (e.g., media_player.den_tv). If omitted, resolved from device_name.")
    device_name: str | None = Field(None, description="Human-readable device name for entity resolution (e.g., 'Den TV')")
    entity_ids: list[str] | None = Field(None, description="Optional multi-target entity IDs (room/speaker fan-out)")
    rooms: list[str] | None = Field(None, description="Optional room names resolved via room_speakers config / HA areas")
    group_id: str | None = Field(None, description="Optional media group ID whose members receive the announcement")
    person: str | None = Field(None, description="A family member to announce to: their assigned speakers and satellites, plus their phone")
    everywhere: bool = Field(False, description="Announce on one reachable speaker in every room")
    message: str
    volume: float | None = Field(0.6, ge=0.0, le=1.0)
    tts_engine: Literal["kokoro", "piper"] | None = "kokoro"
    storybook: bool = False
    save_path: str | None = Field(None, description="Optional path in Nextcloud to save the announcement audio")
    emergency_bypass: bool = Field(False, description="When true, the announcement plays even in quiet hours (safety alerts)")






# TV / SmartPowerSync
class TVCastRequest(BaseRequest):
    """
    Encapsulates the 'SmartPowerSync' pattern:
    power on the TV, wait for readiness, then cast.
    """
    user_context: UserContext
    media_player_entity_id: str
    media_content_id: str
    media_content_type: str = "url"
    power_on_wait_ms: int = Field(3000, ge=0, le=15000)


# Video Playback (YouTube via yt-dlp)
class VideoPlayRequest(BaseRequest):
    """
    Plays video on a media player by extracting a direct MP4 stream URL via yt-dlp.
    Works on Cast, AndroidTV, and any device that supports video/mp4 playback.
    """
    user_context: UserContext
    entity_id: str
    query: str = Field(..., description="YouTube URL or search query (e.g., 'Brandon Lake live worship')")


# Media Status
class MediaStatusRequest(BaseRequest):
    """Query what is currently playing across media devices."""
    user_context: UserContext
    area: str | None = Field(None, description="Filter by area (e.g., 'Den', 'Kitchen')")
    entity_id: str | None = Field(None, description="Specific entity to query")


class EntitySearchRequest(BaseRequest):
    """Search for Home Assistant entities by name, type, or area when entity_id is unknown."""
    user_context: UserContext
    query: str = Field(..., description="Search term (e.g., 'den tv', 'kitchen light', 'bedroom speaker')")
    domain: str | None = Field(None, description="Filter by domain (e.g., 'media_player', 'light', 'switch')")
    area: str | None = Field(None, description="Filter by area (e.g., 'Den', 'Kitchen', 'Guest Bedroom')")
    state: str | None = Field(None, description="Filter by state (e.g., 'on', 'off', 'playing', 'idle')")
    limit: int = Field(200, ge=1, le=1000, description="Max entities to return (browse lists need more than search)")
    controllable_only: bool = Field(
        False,
        description="When true, only return entities in controllable domains (light/switch/cover/...)",
    )


# Personal Data (Calendar / Notes)
class CalendarRequest(BaseRequest):
    user_context: UserContext
    action: Literal["list", "read", "add", "delete", "update"]
    query: str | None = None
    summary: str | None = None
    start_time: str | None = None
    calendar_name: str | None = None
    integration: str | None = None  # nextcloud | skylight | ical | None(=all/default)
    event_id: str | None = None  # stable id for update/delete (skylight event id, nextcloud UID)
    priority_wins: bool | None = None  # if True, integration priority wins time conflicts
    # read: the window to load (ISO dates/datetimes). Unset = yesterday..+7 days,
    # which is what the dashboard widget and voice answers want.
    range_start: str | None = None
    range_end: str | None = None
    # read: scope of the aggregation. "shared" (Daily Brief/widget) excludes
    # all private calendars including the caller's own; "personal" (default)
    # includes the caller's own private calendar events. Enforced server-side.
    scope: Literal["shared", "personal"] | None = None
    # add: the rest of the event. All optional; a bare add (summary + start_time)
    # keeps its old one-hour default, so existing callers and the LLM tool path
    # are untouched.
    end_time: str | None = None  # event end (ISO date/datetime); default start + 1h
    description: str | None = None  # what the family reads on the calendar
    attendees: list[str] | None = None  # family member usernames an invitee is for
    recurrence: str | None = None  # simple recurrence: "weekly:<weekday>" (e.g. "weekly:monday")


class GameNightRequest(BaseRequest):
    """Family game night: schedule when the family plays, invite, remind.

    ``action`` drives it: ``create`` (a night from the organiser), ``list``
    (the nights on the household calendar), ``rsvp`` (Join / Can't make it on
    one), ``cancel`` (the organiser ends it), ``score`` (add points to a quiz
    night's team) and ``leaderboard`` (the standings card).
    """

    user_context: UserContext
    action: Literal["create", "list", "rsvp", "cancel", "score", "leaderboard"] = "create"
    night_id: str | None = None  # rsvp / cancel / score / leaderboard: which night
    game_slug: str | None = None  # create: the game the night is for
    title: str | None = None  # create: the event summary (else "<game> game night")
    start_time: str | None = None  # create: ISO date/datetime of the start
    duration_minutes: int = 60  # create: how long the game runs
    repeat_weekly_on: str | None = None  # create: weekday name (monday..sunday) to repeat on
    invitees: list[str] | None = None  # create: family members to invite
    rsvp: str | None = None  # rsvp: join | decline
    description: str | None = None  # create: the calendar event's body text
    room_code: str | None = None  # create: a party room already open, linked from the tap-to-join notices
    integration: str | None = None  # create: which calendar the event lands on (default: the household's)
    set_id: str | None = None  # create: memory set ID for scripture_memory game
    mode: str | None = None  # create: "quiz" schedules a trivia night played in teams
    # create: the quiz-night teams, either plain names ("Red", "Blue") or a
    # name -> member usernames map for teams the organiser picked in advance.
    teams: list[str] | dict[str, list[str]] | None = None
    team: str | None = None  # score: which team earns the points
    points: int = 1  # score: how many points (negative takes them back)


class HouseholdMeetingRequest(BaseRequest):
    """A household meeting: an agenda item the family gathers around.

    ``action`` drives it: ``create`` (the organiser schedules it: title,
    agenda, when it starts, how long, who is invited), ``list`` (the upcoming
    meetings), ``rsvp`` (Join / Can't make it on one), ``cancel`` (the
    organiser ends it). A meeting writes its agenda to the shared notes
    service, posts an agenda card into a Talk room when a conversation token
    is given, and each invitee is told through the notices.
    """

    user_context: UserContext
    action: Literal["create", "list", "rsvp", "cancel"] = "create"
    meeting_id: str | None = None  # rsvp / cancel: which meeting
    title: str | None = None  # create: the meeting title
    agenda: str | None = None  # create: what the meeting is about
    start_time: str | None = None  # create: ISO date/datetime of the start
    duration_minutes: int = 60  # create: how long the meeting runs
    repeat_weekly_on: str | None = None  # create: weekday name (monday..sunday) to repeat on
    invitees: list[str] | None = None  # create: family members to invite
    rsvp: str | None = None  # rsvp: join | decline
    notes: str | None = None  # create: agenda body written to the shared notes service
    decision: str | None = None  # create: the decision, posted as a Talk card
    conversation_token: str | None = None  # create: Talk room token the agenda card lands in
    integration: str | None = None  # create: which calendar the event lands on (default: the household's)


class NoteRequest(BaseRequest):
    user_context: UserContext
    action: Literal[
        "create", "write", "append", "read", "delete", "check_off", "list", "sync_rag",
        "meta_read", "meta_write", "move", "duplicate", "empty_trash",
        "versions", "version_read", "version_restore",
        "shares", "sharees", "share_add", "share_remove",
        "attachment_upload", "attachment_read", "attachment_delete",
    ]
    title: str | None = None
    content: str | None = None
    # The folder a new note goes in. Only "Notes" (and its subfolders) is
    # listed, so a note made in chat without one was lost in "General".
    category: str | None = "Notes"
    item: str | None = None # For check_off
    storage: Literal["nextcloud", "local"] | None = "nextcloud"
    directories: list[str] | None = None # Custom Nextcloud directories to scan (recursive)
    path: str | None = None # Specific file path for read/write operations
    previews: bool = False # list: also return the text of the newest notes
    destination: str | None = None # move: the note's new path
    meta: dict | None = None # meta_write: the shared notes index to store
    if_match: str | None = None # write: the ETag the note was opened at; a newer file is refused (412)
    if_none_match: bool = False # write without path: refuse (412) rather than overwrite a note already there
    plain: bool = False # write: the note has no Jarvis header (made in Nextcloud Notes); keep it that way
    paths: list[str] | None = None # sync_rag: just these notes
    tags: list[str] | None = None # sync_rag: only notes carrying one of these #labels
    version: str | None = None # version_read / version_restore: a version id from ``versions``
    share_with: str | None = None # share_add: the Nextcloud user id to share with
    share_id: str | None = None # share_remove: the share's id from ``shares``
    can_edit: bool = False # share_add: let them edit (read+update) instead of read only
    search: str | None = None # sharees: narrow the people offered
    attachment: str | None = None # attachment_read / _delete: the note's relative link, ".attachments.<id>/<file>"
    filename: str | None = None # attachment_upload: the file's name (made safe for a link)
    data: str | None = None # attachment_upload: the file, base64
    attachments_to: str | None = None # delete (a rename's old copy): the new path its attachments follow


# Recipes: paste-a-link import and TheMealDB search (corpus index arrives later)
class ActivityRequest(BaseRequest):
    """One light activity event from the app (usually a feature page opened)."""

    user_context: UserContext
    feature: str
    item: str = ""
    event: str = "view"
    duration_s: float | None = None
    detail: dict[str, Any] = {}


class RecipeRequest(BaseRequest):
    user_context: UserContext
    action: Literal["url_import", "recipe_search", "shelf_fetch", "recipe_sources", "recipe_staples", "recipe_catalog"]
    url: str | None = None  # url_import: the page to read
    query: str | None = None  # themealdb_search / recipe_search: what to look for
    id: int | None = None  # shelf_fetch: an offline index row


class MealPlanRequest(BaseRequest):
    """Plan one dinner into the week's meal-plan note from a spoken request.

    The assistant turns "add a slow-cooker meal to Tuesday" into one call. The
    day comes from the sentence (or ``day`` when the caller already resolved
    it); the recipe name is ``recipe`` when the assistant found one, else the
    phrase in the sentence. The handler owns nothing but the note: it reads and
    rewrites ``Recipes/Meal plan.md`` through the ordinary note API.

    ``action="ics"`` is the no-credentials fallback: it reads the same note and
    hands back the week's dinners as an iCalendar feed instead of writing, for
    the household's calendar (Google/iCloud/a public ICS feed) to pick up when
    the Skylight connector is not set up.
    """

    user_context: UserContext
    action: Literal["plan", "ics"] = "plan"
    text: str | None = None  # the spoken sentence, e.g. "add a slow-cooker meal to Tuesday"
    day: str | None = None  # an explicit plan day ("Tue" / "Tuesday") when already resolved
    recipe: str | None = None  # an explicit recipe title when the assistant already found one
    # The family cookbook's account (the gateway fills it in): the recipe is
    # matched against that shelf, while the plan stays in the caller's own.
    shelf_context: UserContext | None = None


class ChoreRequest(BaseRequest):
    """Family chores on Skylight, from a spoken or typed request.

    ``add`` ("give Sam 'feed the chickens' every day at 7am, 2 stars"),
    ``remove`` / ``update`` a chore found by ``title`` (and ``assignee``) or
    ``chore_id``, ``list`` today's (or ``date``'s), and ``complete`` /
    ``uncomplete``. Adding, changing and removing are for parents; anyone can
    list and tick off their own. ``scope`` is ``one`` (just that day of a
    repeating chore, the default) or ``all`` (every day of it).

    Earned screen time: ``checks`` lists ticked-off chores waiting for a
    parent's OK, ``approve`` says one was done right (it earns its minutes)
    and ``redo`` sends it back (unticked); ``scope: all`` answers every one
    that matches.
    """

    user_context: UserContext
    action: Literal["add", "list", "remove", "update", "complete", "uncomplete", "checks", "approve", "redo"] = "list"
    title: str | None = None
    assignee: str | None = None
    assignees: list[str] | None = None
    date: str | None = None  # YYYY-MM-DD, "today" or "tomorrow"
    time: str | None = None  # "7am", "19:30"
    repeat: str | None = None  # "daily", "weekdays", "weekly", "mon, wed", or an RRULE
    until: str | None = None
    stars: int | None = None
    emoji: str | None = None
    note: str | None = None
    chore_id: str | None = None
    scope: Literal["one", "all"] | None = None
    new_title: str | None = None  # update: rename to this


# Timers / Alarms / Household Reminders
class TimerRequest(BaseRequest):
    user_context: UserContext
    action: Literal["add", "list", "left", "delete", "pause", "resume", "stop", "reset"]
    type: Literal["timer", "alarm", "reminder"] = "timer"
    id: str | None = None
    query: str | None = None
    title: str | None = None
    duration_str: str | None = None
    time_str: str | None = None
    recurrence: str | None = None
    # A device, an area, or "room_of:<person>" (resolved when it rings: the room they are in then).
    target_device: str | None = None
    target_devices: list[str] | None = None
    # add: a member-specific device id from /execute/timers/devices (e.g. "phone:alex") naming whose
    # device(s) this timer is for; the person it belongs to also receives the fired notice
    # (handlers/timer.py notify_timer_done). Only parents/guardians/admins may set it for another user.
    target_user: str | None = None
    scope: Literal["user", "household", "family"] | None = None
    emoji: str | None = None
    sound: str | None = None
    tts_enabled: bool | None = None
    esphome_script: str | None = None
    flash_screen: bool | None = None
    url: str | None = None  # add: the app page the notice opens (e.g. a note's /notes?note=...); in-app paths only
    # add: the fired timer this one snoozes or extends (a phone notice's button). If that timer rang on a voice
    # satellite, the satellite stops ringing it and shows the new one (handlers/timer.py remember_fired_satellite).
    again_of: str | None = None
    # add: ordered rich-alarm content sequence (handlers/alarm_content.py validates kinds/bounds):
    # [{"kind": "weather"|"calendar"|"funny"|"chime"|"music"|"tts", ...per-kind options}]. When set on an
    # alarm, the sequence plays in a continuous loop until the alarm is stopped or snoozed; when absent the
    # classic one-pass alarm sound/TTS behaviour is preserved.
    alarm_content: list[dict] | None = None
    # add: this alarm's snooze override in minutes (1-120). When unset, snoozing uses the user's
    # default_snooze_minutes from their Identity alarm settings (Identity /api/alarm/settings).
    snooze_minutes: int | None = None
    # stop/snooze: the occurrence (expires_at ISO-8601 UTC) of the ring to stop/snooze.
    # Required for recurring alarms so the next occurrence still fires.
    occurrence: str | None = None


class TalkFileRequest(BaseModel):
    """A file shared in a chat, fetched as the requesting user."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    path: str | None = None
    file_id: int | None = None
    preview: bool = False
    size: int = Field(640, ge=32, le=2048)


class PhotosRequest(BaseModel):
    """One page of the Memories page's pictures, as the requesting person sees them."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    source: Literal["", "family", "mine"] = ""
    month: str = Field("", pattern=r"^(\d{4}-\d{2})?$")
    offset: int = Field(0, ge=0)
    limit: int = Field(120, ge=1, le=300)
    face: str = Field("", max_length=60)


class PhotoFileRequest(BaseModel):
    """One picture of that page: a thumbnail, or the original."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    source: Literal["family", "mine"]
    file_id: int = Field(ge=1)
    size: int = Field(512, ge=32, le=2560)
    original: bool = False


class PhotoStoriesRequest(BaseModel):
    """Today's stories from the pictures the requesting person sees."""
    model_config = {"extra": "ignore"}
    user_context: UserContext


class PhotoMarkRequest(BaseModel):
    """A heart, words, or keeping a picture or its day out of the stories; ``look`` changes nothing."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    source: Literal["family", "mine"]
    file_id: int = Field(ge=1)
    action: Literal["look", "heart", "write", "erase", "hide_photo", "hide_day", "face_add", "face_rename", "face_remove"]
    on: bool = True
    text: str = Field("", max_length=500)
    number: int = 0
    everyone: bool = False


class PhotoFacesRequest(BaseModel):
    """People whose names have been added to the pictures the caller sees."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    source: Literal["", "family", "mine"] = ""


class PhotoFacesForRequest(BaseModel):
    """The face names on specific pictures, as the requesting person sees them."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    source: Literal["family", "mine"]
    file_ids: list[int] = Field(default_factory=list, max_length=300)


class PhotoAlbumRequest(BaseModel):
    """One step with the family's albums."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    action: Literal["list", "look", "make", "rename", "delete", "add", "remove"]
    album: int = 0
    title: str = Field("", max_length=200)
    source: Literal["family", "mine"] = "family"
    file_id: int = 0


class PhotoUnhideRequest(BaseModel):
    """Bring a hidden picture or day back into the stories."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    kind: Literal["photo", "day"]
    what: str = Field(max_length=60)


class PhotoToSend(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(max_length=255)
    size: int = Field(ge=0)


class PhotosKnownRequest(BaseModel):
    """A phone asks which of these pictures its owner's Nextcloud has already."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    pictures: list[PhotoToSend] = Field(max_length=200)


class PhotoShareRequest(BaseModel):
    """Copy one of the caller's own pictures to the family's account."""
    model_config = {"extra": "ignore"}
    user_context: UserContext
    file_id: int = Field(ge=1)


class TalkRequest(BaseRequest):
    user_context: UserContext
    action: Literal["list", "open", "messages", "wait", "send", "send_voice", "send_file", "edit_message", "delete_message", "message", "mentions", "reactions", "react", "unreact", "polls", "create_poll", "vote_poll", "mark_read", "post_card", "game", "call_join", "call_leave", "create_group", "delete_conversation", "participants", "add_participant", "remove_participant", "people"]
    token: str | None = None
    target_user: str | None = None
    target_room: str = Field(default="", description="Optional group/chat room name (e.g. 'Family') to send to in one turn without knowing its token.")
    message: str | None = None
    limit: int = Field(50, ge=1, le=200)
    audio_base64: str | None = None
    file_base64: str | None = Field(None, description="send_file: the attachment's bytes, base64")
    search: str | None = Field(None, description="mentions: name typed after @")
    text_to_voice: str | None = Field(None, description="If provided, converts this text to a voice message (TTS).")
    mime_type: str | None = None
    file_name: str | None = None
    caption: str | None = None
    message_id: int | None = Field(None, description="Target message for reactions")
    reply_to: int | None = Field(None, description="Message id this one replies to (send)")
    reaction: str | None = Field(None, description="Emoji reaction, e.g. \u2764\ufe0f")
    question: str | None = None
    options: list[str] | None = None
    poll_id: int | None = None
    option_id: int | None = None
    card_kind: str | None = Field(None, description="activity | game | creation | system")
    card_title: str | None = None
    card_detail: str | None = None
    card_stars: int | None = None
    card_stats: list[dict] | None = Field(None, description="[{label, value}] tiles on the card")
    game_command: str | None = Field(None, description="start | answer | flip | stop | peek")
    game_kind: str | None = Field(None, description="trivia | memory | bible | draw | story")
    game_words: str | None = None
    participants: list[str] | None = Field(None, description="create_group: Nextcloud user ids to invite")
    attendee_id: int | None = Field(None, description="remove_participant: the attendee to remove")
    last_known_id: int | None = Field(None, description="wait: the newest message id the caller has")
    wait_s: int = Field(25, ge=1, le=30, description="wait: how long Nextcloud may hold the request")
    export: bool = Field(
        False,
        description="messages: read a page for an export (older than last_known_id when given), without moving the "
        "caller's read marker or clearing notifications, and return Talk's raw records too",
    )
    delete_only: bool = Field(
        False, description="delete_conversation: delete the room or fail; never fall back to leaving it",
    )
    nextcloud_talk: bool = Field(
        False, description="Internal: ask Nextcloud Talk itself (copying old chats), also when the family chat is our own",
    )

# File Operations (Workspace vs Storage)
class WorkspaceFileReadRequest(BaseRequest):
    """
    Reads a file from the local Git workspace (/workspace/SharedLLM).
    Use this for reading CODE, SCRIPTS, and CONFIG.
    """
    user_context: UserContext
    path: str = Field(..., alias="file_path", description="Path relative to workspace root (e.g. 'services/gateway/main.py')")
    offset_lines: int = Field(0, ge=0, description="Start reading from this line number (1-indexed)")
    limit_lines: int = Field(1000, ge=1, le=5000, description="Max lines to read")
    line_numbers: bool = Field(False, description="Prefix each line with its number ('  12| text') and report next_offset (the agent's read tool turns this on)")
    summary_only: bool = Field(False, description="If true, returns only class/function signatures and docstrings (semantic map)")

    @model_validator(mode="before")
    @classmethod
    def pivot_file_read_fields(cls, data: Any) -> Any:
        if isinstance(data, dict) and "file_path" in data and "path" not in data:
            data["path"] = data.pop("file_path")
        return data

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

class WorkspaceFileWriteRequest(BaseRequest):
    """
    Writes or overwrites a file in the local Git workspace.
    Requires the FULL file content in the 'content' field.
    Set 'append' to True to append instead of overwriting.
    """
    user_context: UserContext
    path: str = Field(..., alias="file_path", description="Path relative to workspace root")
    content: str
    append: bool = False
    commit_after: bool = False
    commit_message: str | None = None

    @model_validator(mode="before")
    @classmethod
    def pivot_file_write_fields(cls, data: Any) -> Any:
        if isinstance(data, dict) and "file_path" in data and "path" not in data:
            data["path"] = data.pop("file_path")
        return data

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

class ReplacementChunk(BaseModel):
    model_config = {"extra": "ignore", "populate_by_name": True}
    old_text: str = Field(..., alias="target_content", description="The exact text to be replaced")
    new_text: str = Field(..., alias="replacement_content", description="The replacement text")
    replace_all: bool = Field(False, description="Replace all occurrences instead of requiring exactly one match")
    insert_line: int | None = Field(
        None, ge=1,
        description="Insert new_text after this 1-based line instead of matching old_text",
    )

    @model_validator(mode="before")
    @classmethod
    def pivot_chunk_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Pivot 'patch' or 'content' to 'new_text' if old_text is provided or empty
            if "patch" in data and "new_text" not in data:
                data["new_text"] = data.pop("patch")
            if "content" in data and "new_text" not in data:
                data["new_text"] = data.pop("content")

            # Pivot 'target_content' or 'original' to 'old_text'
            if "target_content" in data and "old_text" not in data:
                data["old_text"] = data.pop("target_content")
            if "original" in data and "old_text" not in data:
                data["old_text"] = data.pop("original")
            if "search" in data and "old_text" not in data:
                data["old_text"] = data.pop("search")
            if "replace" in data and "new_text" not in data:
                data["new_text"] = data.pop("replace")

            # Insertion chunk: "insert after line N" instead of matching old_text.
            if "insert_line" not in data:
                for key in ("after_line", "line_number", "line"):
                    if key in data:
                        data["insert_line"] = data.pop(key)
                        break

            # Fallback: if old_text is missing but we have a start_line hallucination
            if "old_text" not in data:
                # We can't easily get the old text from just a line number here without the file,
                # so we default to "" and hope the unified diff parser or fuzzy matcher handles it
                # OR we just let it fail if it's truly empty.
                # However, many agents use empty old_text for insertion.
                data["old_text"] = ""
        return data

class WorkspaceFilePatchRequest(BaseRequest):
    """
    Surgically patches a file in the local Git workspace.
    Use this for small fixes to avoid providing the full file content.
    """
    user_context: UserContext
    path: str = Field(..., alias="file_path", description="Path relative to workspace root")
    chunks: list[ReplacementChunk] = Field(..., alias="patch")
    commit_after: bool = False
    commit_message: str | None = None

    @model_validator(mode="before")
    @classmethod
    def pivot_file_patch_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Pivot 'file_path' to 'path'
            if "file_path" in data and "path" not in data:
                data["path"] = data.pop("file_path")

            # Pivot 'patch' or 'patches' to 'chunks'
            patch_data = data.get("patch") or data.get("patches")
            if patch_data and "chunks" not in data:
                if isinstance(patch_data, str):
                    # Parse unified diff including context
                    old_lines = []
                    new_lines = []
                    for line in patch_data.splitlines():
                        if line.startswith("---") or line.startswith("+++") or line.startswith("@@"):
                            continue
                        if line.startswith("-"):
                            old_lines.append(line[1:])
                        elif line.startswith("+"):
                            new_lines.append(line[1:])
                        else:
                            # Context line - add to both
                            clean_line = line[1:] if line.startswith(" ") else line
                            old_lines.append(clean_line)
                            new_lines.append(clean_line)

                    if old_lines or new_lines:
                        # Join and clean
                        old_text = "\n".join(old_lines).strip()
                        new_text = "\n".join(new_lines).strip()
                        if old_text or new_text:
                            data["chunks"] = [{"old_text": old_text, "new_text": new_text}]
                elif isinstance(patch_data, dict):
                    # Convert search:replace dict to chunks
                    new_chunks = []
                    for k, v in patch_data.items():
                        clean_k = k.lstrip("- ").strip()
                        clean_v = v.lstrip("+ ").strip()
                        new_chunks.append({"old_text": clean_k, "new_text": clean_v})
                    data["chunks"] = new_chunks
                elif isinstance(patch_data, list):
                    data["chunks"] = patch_data

                # Cleanup to avoid alias confusion
                data.pop("patch", None)
                data.pop("patches", None)
        return data

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

class MultiFileEdit(BaseModel):
    """One file's chunks inside a MultiFileEditRequest."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    file_path: str = Field(..., description="Path relative to workspace root")
    chunks: list[ReplacementChunk] = Field(..., description="old_text/new_text or insert_line chunks")

    @model_validator(mode="before")
    @classmethod
    def pivot_multi_edit_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "path" in data and "file_path" not in data:
                data["file_path"] = data.pop("path")
            if "patch" in data and "chunks" not in data:
                data["chunks"] = data.pop("patch")
        return data

class MultiFileEditRequest(BaseRequest):
    """
    Patch several workspace files in one call. Every chunk is validated and
    syntax-checked first; if anything fails, no file is written (all or none).
    """
    user_context: UserContext
    edits: list[MultiFileEdit] = Field(..., description="One entry per file")

class WorkspaceShellRequest(BaseRequest):
    """
    Executes a shell command in the workspace root.
    Use this for advanced operations not covered by other tools.
    """
    user_context: UserContext
    command: str | None = Field(None, description="The shell command to execute")
    commands: list[str] | None = Field(None, description="A list of shell commands to execute (joined with &&)")
    cwd: str | None = Field(".", description="Working directory relative to root")
    timeout: int = Field(600, ge=1, le=1800, description="Command timeout in seconds (builds like cargo build / npm install / go build may need several minutes)")

class WorkspaceSearchRequest(BaseRequest):
    """
    Performs a codebase-wide search in the Git workspace using ripgrep or grep.
    Use this to find function definitions, variable usages, or specific patterns.
    """
    user_context: UserContext
    query: str = Field(..., description="The search pattern (regex supported)")
    path: str = Field(".", description="Search directory relative to root")
    include: str | None = Field(None, description="Glob pattern to include (e.g. '*.py')")
    exclude: str | None = Field(None, description="Glob pattern to exclude (e.g. '**/tests/**')")
    glob: str | None = Field(None, description="Glob pattern to filter result files (e.g. '*.py')")
    max_results: int = Field(100, ge=1, le=1000, description="Total match cap (default 100)")

class WorkspaceListRequest(BaseRequest):
    """
    Lists files under a path in the Git workspace.
    Honours .gitignore via ripgrep's --files flag.
    """
    user_context: UserContext
    path: str = Field(".", description="Directory to list relative to root")
    glob: str | None = Field(None, description="Glob pattern to filter (e.g. '*.py')")
    max_entries: int = Field(300, ge=1, le=5000, description="Max entries to return (default 300)")


class WorkspaceBrowseRequest(BaseRequest):
    """
    Read-only cross-workspace browsing for workspaces owned by the same user or shared.
    Never allows writes, patches, deletes, or shell execution on the target workspace.
    """
    action: Literal["list_workspaces", "list_files", "read_file", "search"] = "list_workspaces"
    target_workspace_id: str | None = None
    path: str = "."
    query: str | None = None
    recursive: bool = False
    max_depth: int = Field(default=3, ge=1, le=8)
    offset_lines: int = Field(default=0, ge=0)
    limit_lines: int = Field(default=200, ge=1, le=1000)
    user_context: UserContext | dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def pivot_browse_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Accept workspace_id as alias for target_workspace_id, but keep
            # target_workspace_id primary so agent_loop does not confuse it with
            # the mission's pinned workspace.
            if "target_workspace_id" not in data and "workspace_id" in data:
                data["target_workspace_id"] = data.get("workspace_id")
            # Accept file_path / relative_path as aliases for path.
            if "path" not in data:
                if "file_path" in data:
                    data["path"] = data.pop("file_path")
                elif "relative_path" in data:
                    data["path"] = data.pop("relative_path")
            # Normalize empty target_workspace_id to None
            if data.get("target_workspace_id") == "":
                data["target_workspace_id"] = None
        return data

class WorkspaceLintRequest(BaseRequest):
    """
    Lints a file in the local Git workspace.
    Automatically detects the linter based on file extension:
      .py  -> black (format check) + flake8
      .js/.ts/.jsx/.tsx -> eslint
      .json -> python -m json.tool
      .yaml/.yml -> yamllint
    Override with 'linter' to force a specific tool.
    """
    user_context: UserContext
    path: str = Field(..., description="Path relative to workspace root")
    linter: str | None = Field(None, description="Force a specific linter (black, flake8, eslint, yamllint)")
    fix: bool = Field(False, description="If true, apply auto-fixes where possible (e.g. black --write)")

    @model_validator(mode="before")
    @classmethod
    def pivot_lint_path(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "relative_path" in data and "path" not in data:
                data["path"] = data.pop("relative_path")
            if "file_path" in data and "path" not in data:
                data["path"] = data.pop("file_path")
        return data

class StorageFileReadRequest(BaseRequest):
    """
    Reads a file from Nextcloud storage (Documents/Notes). A PDF comes back as
    its text, page by page. Do NOT use this for code. Use WorkspaceFileReadRequest instead.
    """
    user_context: UserContext
    path: str = Field(..., description="Path within Nextcloud (e.g. '/Documents/memo.txt')")
    start_page: int = Field(1, ge=1, description="For a PDF: the first page to read (continue a long document)")

class StorageFileWriteRequest(BaseRequest):
    """
    Writes a file to Nextcloud storage.
    """
    user_context: UserContext
    path: str = Field(..., description="Path within Nextcloud")
    content: str

class DiscoverySyncRequest(BaseRequest):
    """
    Triggers a synchronization of Home Assistant entities into the RAG database for discovery.
    """
    user_context: UserContext

# Workspace / Code Orchestration
class WorkspaceFileAction(BaseRequest):
    """Orchestrates file writes and patches within a Git-backed workspace."""
    user_context: UserContext
    workspace_name: str
    path: str
    content: str
    is_patch: bool = False
    commit_after: bool = False
    commit_message: str | None = None

class WorkspaceGitAction(BaseRequest):
    """Performs Git lifecycle operations (pull, commit, branch, status)."""
    user_context: UserContext
    workspace_name: str
    action: Literal["status", "pull", "commit", "branch", "push", "checkout"]
    branch_name: str | None = None
    commit_message: str | None = None

class WorkspaceSyncAction(BaseRequest):
    """Synchronizes workspace files with Nextcloud or other storage providers."""
    user_context: UserContext
    workspace_name: str
    path: str | None = None  # None means sync full workspace
    direction: Literal["upload", "download"] = "upload"

class GhRequest(BaseRequest):
    """Runs a `gh` (GitHub CLI) command inside a workspace.

    `args` is the list of GitHub CLI arguments WITHOUT the leading `gh`
    (e.g. ["repo", "create", "my-game", "--public"]). This is the tool Raven
    and external clients use to manage GitHub repositories from a workspace.
    """
    user_context: UserContext
    args: list[str] = Field(default_factory=list, description="gh subcommand + arguments (without the leading 'gh')")
    cwd: str | None = Field(".", description="Working directory relative to the workspace root")
    timeout: int = Field(120, ge=1, le=300, description="Command timeout in seconds")

# Browser / Web Agent
class WebSearchRequest(BaseRequest):
    """Performs a web search via SearXNG JSON API."""
    user_context: UserContext
    query: str
    category: str | None = Field(None, description="Search category: general, images, videos, news, music, files, it, science, social_media")
    engines: str | None = Field(None, description="Comma-separated engine list (e.g. 'google,bing,duckduckgo')")
    time_range: str | None = Field(None, description="Time filter: day, week, month, year")
    # None follows the household level (strict by default); an explicit 0 is accepted
    # from callers but raised to 1, because web results are never unfiltered.
    safesearch: int | None = Field(
        None, ge=0, le=2,
        description="SearXNG safe search: 1=moderate (minimum), 2=strict (default); 0 is raised to 1. "
                    "Null uses the household level, strict for children.",
    )
    language: str | None = Field("en", description="Locale code for results (e.g. 'en', 'de', 'fr')")
    pageno: int | None = Field(None, ge=1, description="Page number for pagination")
    max_results: int | None = Field(None, description="Maximum number of results to return")

    @field_validator("safesearch", mode="before")
    @classmethod
    def _raise_safesearch_floor(cls, value: Any) -> Any:
        if value is None:
            return None
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            return value

class WebReadRequest(BaseRequest):
    """Fetches a URL and returns its readable text: a web page's main content as
    markdown, a PDF's text page by page, or a plain-text file."""
    user_context: UserContext
    url: str
    use_current_user_auth: bool = False
    start_page: int = Field(1, ge=1, description="For a PDF: the first page to read (continue a long document)")
    save: bool = Field(False, description="Also save the downloaded file (PDF or other file) to the user's Downloads folder")


class BrowserAction(BaseModel):
    """One step a browser automation request should perform on the page."""
    type: str = Field(description="click, type, wait, or press")
    selector: str | None = Field(None, description="CSS selector for click/type/press")
    text: str | None = Field(None, description="Text to type, or key to press")
    wait_ms: int = Field(0, ge=0, le=60000, description="Milliseconds to wait for a wait step")


class BrowserAutomationRequest(BaseRequest):
    """Open a real page, perform a short action list, and return text plus a screenshot."""
    user_context: UserContext
    url: str = Field(description="Page to open")
    actions: list[BrowserAction] = Field(default_factory=list, description="Actions to perform after navigation")
    screenshot: bool = Field(True, description="Capture a screenshot after the actions finish")
    full_page: bool = Field(False, description="Capture the whole page instead of the viewport")
    timeout_ms: int = Field(30000, ge=1000, le=120000, description="Navigation and action timeout")


class WebScraperRequest(BaseRequest):
    """Scrapes product prices from e-commerce sites using Playwright or Camoufox + Vision OCR."""
    user_context: UserContext
    query: str = Field(description="Search query to look for products")
    urls: list[str] = Field(
        default=["ebay", "amazon", "newegg"],
        description="URL sources to scrape. Valid named sources: ebay, amazon, newegg, aliexpress, google_shopping. Or full custom URLs."
    )
    mobile: bool = Field(False, description="Use mobile viewport (bypasses some captchas)")
    headless: bool = Field(True, description="Run browser headless")
    output_file: str | None = Field(None, description="Optional JSON output file path for results")
    ocr_model: str | None = Field(None, description="Override OCR vision model name (e.g. qwen2.5-vl:7b)")
    ocr_proxy: str | None = Field(None, description="Override OCR proxy URL (e.g. http://alpaca-proxy:7888)")
    browser_engine: str | None = Field(None, description="Browser engine: playwright or camoufox (default: camoufox for better anti-bot evasion)")


class CodeSearchRequest(BaseRequest):
    """Searches GitHub and GitLab repositories for code snippets."""
    user_context: UserContext
    query: str = Field(description="Code search query (function names, patterns, keywords)")
    sources: list[str] = Field(
        default=["github", "gitlab"],
        description="Sources to search: github, gitlab"
    )
    language: str | None = Field(None, description="Filter by programming language (e.g. python, javascript)")
    owner: str | None = Field(None, description="GitHub user/org or GitLab namespace to narrow search")
    repo: str | None = Field(None, description="Specific GitHub repo (format: owner/repo)")
    max_results: int | None = Field(20, ge=1, le=100, description="Maximum results per source (default: 20)")
    output_file: str | None = Field(None, description="Optional JSON output file path for results")


# Ouroboros Autonomous Loop
class DockerLogsRequest(BaseRequest):
    """
    Fetches recent log output from one or more Docker containers.
    If 'services' is provided, it fetches logs for each (prepending 'sharedllm_' if needed).
    """
    user_context: UserContext
    container_name: str | None = Field(None, description="Exact Docker container name")
    services: list[str] | None = Field(None, description="List of services to fetch logs for (e.g. ['gateway', 'rag'])")
    tail_lines: int = Field(200, ge=1, le=2000, description="Number of log lines to retrieve")
    grep_filter: str | None = Field(None, description="Filter to lines containing this keyword")


class GitOperationRequest(BaseRequest):
    """
    Performs a Git lifecycle operation on a workspace.
    push requires is_admin=True in user_context.
    """
    user_context: UserContext
    workspace_id: str | None = Field(None, description="Workspace ID (uses default if not specified)")
    action: Literal["status", "diff", "add", "commit", "pull", "push", "log", "fetch", "reset", "branch", "checkout", "clean", "show", "init", "remote", "remote_add", "repo_create", "repo_clone", "gh_noop"]
    path: str | None = Field(".", description="File path for 'add' action")
    commit_message: str | None = Field(None, description="Required for 'commit' action")
    branch: str | None = Field("microservices", description="Branch for pull/push")
    log_count: int | None = Field(10, ge=1, le=50, description="Number of commits for 'log'")
    remote_name: str | None = Field(None, description="Remote name for 'remote_add' action")
    repo_url: str | None = Field(None, description="Remote URL for 'remote_add' action")
    repo_name: str | None = Field(None, description="Repository name for 'repo_create' action")
    private: bool = Field(False, description="Create a private repo for 'repo_create' action")
    description: str | None = Field(None, description="Description for 'repo_create' action")
    source_path: str | None = Field(None, description="Local path to source for 'repo_create' action")

    model_config = ConfigDict(extra='ignore')

    @model_validator(mode='before')
    @classmethod
    def pivot_git_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Pivot path hallucinations
            for alias in ["file_path", "filepath", "target_path", "target", "paths"]:
                if alias in data and "path" not in data:
                    val = data.pop(alias)
                    # If it is a list (like ["path"]), take the first one
                    data["path"] = val[0] if isinstance(val, list) and val else val
            # Pivot message hallucinations
            if "message" in data and "commit_message" not in data:
                data["commit_message"] = data["message"]
            elif "commit_message" in data and "message" not in data:
                data["message"] = data["commit_message"]
        return data


class DeploymentRequest(BaseRequest):
    """
    Controls a SharedLLM Docker container via the host socket.
    Supports: restart, status, logs, list.
    """
    user_context: UserContext
    action: Literal["restart", "status", "logs", "list"]
    container_name: str = Field("sharedllm_gateway", description="Target container name")
    tail: int = Field(100, ge=1, le=1000, description="Lines to fetch for 'logs' action")


class DockerComposeRequest(BaseRequest):
    """
    Controls SharedLLM Docker containers via docker-compose (emulated via SDK).
    Supports: up, down, restart, logs.
    """
    user_context: UserContext
    action: Literal["up", "down", "restart", "logs"]
    services: list[str] | None = Field(None, description="List of services to act upon (e.g. ['gateway', 'rag'])")
    containers: list[str] | None = Field(None, description="Alias for services")


class VolumeInventoryRequest(BaseRequest):
    """
    Returns tracked Docker volume inventory and usage.
    Admin only.
    """
    user_context: UserContext


class CapabilityIndexRequest(BaseRequest):
    """
    Triggers the JIT Capability Discovery indexing script.
    Refreshes the RAG system's knowledge of available tools.
    """
    user_context: UserContext

class SystemLearningRequest(BaseRequest):
    """
    Persists a verified lesson to the System Learnings RAG, a true source of truth
    the agent applies on future missions.

    A lesson is NOT a narrative journal entry. It is a structured, reusable rule:
    ``rule`` is the transferable "when X -> do Y", ``root_cause`` is WHY the
    old approach failed, ``outcome`` is an honest success/failure/partial flag, and
    ``confidence`` reflects how verified the lesson is. ``supersedes`` links a
    newer lesson to an older one it replaces, so retrieval can prefer the current
    truth instead of returning contradictory entries.
    """
    user_context: UserContext
    action: str = Field(default="ingest", description="Action: 'ingest' persists a new lesson; 'validate' reports a self-test result for an existing lesson via /rag/dream/validate.")
    lesson_id: str = Field(default="", description="Validate-only: id of the existing lesson under test (e.g. 'lesson-abc123').")
    passed: bool = Field(default=False, description="Validate-only: whether the self-test passed.")
    evidence: str = Field(default="", description="Validate-only: short evidence string for the validation outcome (<=500 chars).")
    mission_id: str = Field(default="", description="Mission that supplied this reflection's action-log evidence.")
    mission_evidence: list[dict] = Field(default_factory=list, description="Scrubbed verbatim action-log quotes grouped by mission.")
    gap_key: str = Field(default="", description="Normalized gap identity, when structured failure evidence provides one.")
    gap_kind: str = ""
    gap_tool: str = ""
    error_shape: str = ""
    topic: str = Field(default="", description="Ingest-only, required: Subject of the learning (e.g. 'Fixing 502 error in Gateway')")
    content: str = Field(default="", description="Ingest-only, required: Detailed description / evidence of the root cause and the fix applied.")
    rule: str = Field(default="", description="Reusable rule: 'When <situation>, do <action>'. The transferable takeaway.")
    root_cause: str = Field(default="", description="WHY the previous approach failed or what was misunderstood.")
    outcome: str = Field(default="success", description="Honest outcome: 'success' | 'failure' | 'partial'.")
    confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="How verified the lesson is (0..1). 1.0 = applied-and-confirmed.")
    tags: list[str] = Field(default_factory=list, description="Keywords for retrieval (e.g. ['gateway', 'bugfix'])")
    supersedes: list[str] = Field(default_factory=list, description="IDs of older lessons this one replaces (conflict resolution).")

class RedisInspectRequest(BaseRequest):
    """
    Read-only Redis inspection for self-tests and diagnostics (workspace
    containers cannot reach Redis themselves). Actions: 'ping' (connectivity),
    'get' (fetch one key, value truncated), 'keys' (list keys for a prefixed
    pattern, max 50; bare '*' refused), 'ttl' (key TTL). No writes.
    """
    user_context: UserContext
    action: str = Field(default="ping", description="Action: 'ping' | 'get' | 'keys' | 'ttl'.")
    key: str = Field(default="", description="Get/ttl: exact Redis key (e.g. 'redis-chat:jarvis:talk:last_msg:abc').")
    pattern: str = Field(default="", description="Keys: prefixed match pattern (e.g. 'redis-job:*'). Bare '*' is refused.")

class TTSRequest(BaseRequest):
    """
    Converts text to speech using the local Kokoro engine.
    Set storybook=True for multi-speaker narration with dialogue detection.

    The engine auto-inserts natural pauses after headings/titles, list items,
    and scripture references, and expands scripture references / years /
    small numbers into natural spoken English. You can also pass SSMD markup
    (Speech Synthesis Markdown) directly: explicit breaks like ``...p``,
    ``...500ms``, say-as annotations ``[123]{as="cardinal"}``, and voice-bound
    blocks ``<div voice="...">`` are rendered verbatim by the engine.
    """
    user_context: UserContext
    text: str = Field(..., description="The text (or SSMD-marked text) to convert to speech")
    # None is Jarvis's own voice (the Settings choice, text_to_speech). A default of
    # "af_heart" here made every caller that names no voice (the voice satellites,
    # announcements) speak in it whatever was chosen.
    voice: str | None = Field(None, description="Voice ID (e.g. af_heart, am_adam, piper:<name>); none means Jarvis's voice")
    storybook: bool = Field(False, description="Enable multi-speaker narration for stories/dialogue")
    workspace_id: str | None = Field(None, description="Workspace where the generated audio file should be saved")
    relative_path: str | None = Field(None, description="Path (e.g. 'narration.wav') where the audio file is saved inside the workspace")

class StorageTextToAudioRequest(BaseRequest):
    """
    Converts a text file in Nextcloud storage to an audio file (narration).
    Supports Storybook mode for high-quality multi-speaker output.
    """
    user_context: UserContext
    input_path: str = Field(..., description="Path to the source text file in Nextcloud")
    output_path: str | None = Field(None, description="Path where the audio file should be saved (default: same name with .wav)")
    voice: str | None = Field("af_heart", description="Voice ID")
    storybook: bool = Field(True, description="Enable Storybook mode for better narration")


class AudiobookRegenerateRequest(BaseRequest):
    """
    Regenerates narration audio for a whole audiobook within a workspace.

    Given a set of per-chapter source files (``scripture_day_01.txt`` ... or
    workspaces where the source material is the PDF/EPUB/DOCX/HTML itself),
    re-synthesizes each to a ``.wav`` with the Kokoro engine using the current
    TTS engine (which auto-inserts natural pauses after headings/titles, list
    items, and scripture references), then concatenates the WAVs in the given
    order into a single ``.mp3`` audiobook file in the workspace.
    """
    user_context: UserContext
    workspace_id: str | None = Field(None, description="Workspace where the text files live and audio should be saved")
    text_files: list[str] = Field(..., min_length=1, description="Workspace-relative paths of the per-chapter narration text files (or PDF/EPUB/DOCX source documents), in concatenation order")
    voice: str | None = Field("af_heart", description="Voice ID (e.g. af_heart, am_adam, en-US-GuyNeural)")
    storybook: bool = Field(False, description="Enable multi-speaker narration for stories/dialogue")
    output_mp3: str | None = Field(None, description="Workspace-relative output MP3 filename (e.g. 'audiobook_scripture.mp3'). Defaults to 'audiobook.mp3'.")


class ExecutionLogRequest(BaseRequest):
    """
    Queries the Execution service logs for recent activity.
    Use this to verify that a task was performed or troubleshoot failures.
    """
    user_context: UserContext
    service: str | None = Field(None, description="Filter by handler (e.g., 'announce', 'media', 'light', 'ha_client')")
    lines: int = Field(50, ge=1, le=500, description="Number of recent log lines to retrieve")
    keyword: str | None = Field(None, description="Filter logs containing this keyword (e.g., 'FAILED', 'OK', 'announce')")


class AudiobookshelfRequest(BaseRequest):
    """
    Interacts with Audiobookshelf (ABS) for searching, playing, and tracking audiobooks.
    """
    user_context: UserContext
    action: Literal["search", "play", "play_by", "list_by", "play_podcast_episode", "resume", "progress", "libraries", "list", "get_book", "last_played", "update_progress", "podcasts", "podcast_auto_download", "users", "user_create", "user_update"]
    query: str | None = Field(None, description="Search query or book title")
    name: str | None = Field(None, description="list_by: the series or author whose audiobooks to list (misheard names are matched to the library)")
    author: str | None = Field(None, description="play_by: the author whose book to play (misheard names are matched to the library)")
    series: str | None = Field(None, description="play_by: the series whose book to play")
    latest: bool = Field(False, description="play_by: the newest book (by publication) rather than the one in progress")
    chapter: int | None = Field(None, ge=1, description="play: start at this chapter of the book (overrides saved progress)")
    book_id: str | None = Field(None, description="ABS item ID for play/resume/progress")
    item_id: str | None = Field(None, description="ABS item ID for update_progress")
    episode_id: str | None = Field(None, description="ABS episode ID for play_podcast_episode and update_progress")
    entity_id: str | None = Field(None, description="Home Assistant media_player entity to play on")
    device_name: str | None = Field(None, description="Room/area or device name to resolve to a player")
    library_id: str | None = Field(None, description="ABS library ID to browse")
    current_time: float | None = Field(None, ge=0, description="Playback position in seconds for update_progress")
    duration: float | None = Field(None, gt=0, description="Item duration in seconds for update_progress")
    is_finished: bool = Field(False, description="Mark the item finished for update_progress")
    limit: int = Field(10, ge=1, le=50, description="Max results to return")
    page: int = Field(0, ge=0, description="0-based page for action=list (ABS /api/libraries/{id}/items)")
    auto_download: bool = Field(False, description="podcast_auto_download: download new episodes automatically")
    username: str | None = Field(None, description="user_create: the account name to create")
    password: str | None = Field(None, description="user_create/user_update: the password to set")
    user_id: str | None = Field(None, description="user_update: the Audiobookshelf account id to change")
    is_active: bool | None = Field(None, description="user_update: turn the account on or off")


class BibleRequest(BaseRequest):
    """Read-only actions over the family's Bible service.

    The action set is a closed ``Literal`` on purpose: there is no approval
    gate anywhere in this codebase's tool path, and reading position, marks
    and achievements belong to the person holding the phone -- an agent
    writing them would silently overwrite a human's place in a book. Scripture
    text itself is served by reads only; the irreversible verbs are not
    nameable here at all.
    """

    user_context: UserContext
    action: Literal["read", "search", "study_notes", "votd", "catalogue"]
    ref: str | None = Field(
        None,
        description="Passage reference for read or study_notes (for example: John 3:16, Romans 1:16-18, Psalm 23); pass refs instead to read multiple passages in one call",
    )
    refs: list[str] | None = Field(
        None,
        max_length=30,
        description="Multiple passage references to fetch in a single action=read call (up to 30, e.g. ['Psalm 23:1-3', 'John 3:16']); alternative to ref",
    )
    q: str | None = Field(None, description="Verse search text, at least 2 characters; required for action=search")
    version: str | None = Field(None, description="Translation code (for example: nkjv, kjv); catalogue lists what is installed")
    edition: str | None = Field(None, description="Study Bible edition code for study_notes (for example: nkjv-tmn); catalogue lists them")
    kind: str | None = Field(None, description="Comma-separated note kinds to include for study_notes (for example: commentary, cross_reference)")
    book: str | None = Field(None, description="Restrict action=search to one book name (for example: John)")
    day: str | None = Field(None, description="ISO date for action=votd (for example: 2026-10-07); defaults to today")

    @field_validator("refs", mode="before")
    @classmethod
    def refs_in_one_text(cls, value: Any) -> Any:
        """"John 3:16; Psalm 23": several references in one text."""
        if isinstance(value, str):
            return [part.strip() for part in re.split(r"[;\n]+", value) if part.strip()] or None
        return value

    cross_version: bool = Field(False, description="Include notes from other translations in study_notes, labelled with their source edition")
    limit: int = Field(50, ge=1, le=200, description="Max verses returned by action=search")
    scope: Literal["all", "ot", "nt"] = Field("all", description="Book scope for action=votd: all, ot or nt")


class CalibreRequest(BaseRequest):
    """The family's Calibre library, for Jarvis as its librarian.

    Reads: list, search, get_book, chapters (a book's chapters from its own
    contents), find (words or a phrase inside one book, read from its own file),
    fetch_text (one chapter with ``chapter``, long chapters in ``part``s; without
    a chapter, the contents and the first page), tags (every tag and its count),
    by_tag (the books with one tag, or untagged ones), audit (copies, other
    editions, books with no file or no readable text, untagged books).

    One write: ``tag`` adds and removes tags on a book, for admins only. It is
    reversible and storage backs up ``metadata.db`` first. The action set is a
    closed ``Literal`` on purpose: there is no approval gate in this tool path,
    and deleting a book cannot be undone, so no delete is nameable here.
    Books are added from Knowledge -> Library, which needs the file.
    """

    user_context: UserContext
    action: Literal["list", "search", "get_book", "chapters", "find", "fetch_text", "tags", "by_tag", "audit", "tag"]
    query: str | None = Field(
        None,
        description="Words from a title, author or tag; required for action=search. For chapters, find and "
        "fetch_text, the book's title and/or author (e.g. 'Wild at Heart John Eldredge') in place of book_id",
    )
    text: str | None = Field(
        None,
        description="action=find: the words or phrase to look for inside one book (e.g. 'the wound of the father'); "
        "case, accents and punctuation are ignored, a phrase is matched as a phrase, otherwise all the words",
    )
    chapter: str | int | None = Field(
        None,
        description="fetch_text: read only this chapter, by number (4, 'four', 'IV') or title; the "
        "author's numbering, front matter not counted",
    )
    part: int = Field(1, ge=1, le=1000, description="fetch_text with chapter: which part of a long chapter (1 first)")
    tag: str | None = Field(None, description="The tag for action=by_tag (e.g. fasting); omit with untagged=true")
    untagged: bool = Field(False, description="action=by_tag: list books with no tags at all")
    add_tags: list[str] = Field(default_factory=list, max_length=20, description="action=tag: tags to add to book_id")
    remove_tags: list[str] = Field(default_factory=list, max_length=20, description="action=tag: tags to remove from book_id")
    book_id: int | None = Field(None, description="Calibre book id; preferred locator for get_book, chapters and fetch_text")
    path: str | None = Field(None, description="Shelf path locator (ends in ' (<id>).txt'); alternative to book_id")
    limit: int = Field(20, ge=1, le=100, description="Max books returned by list and search; max passages by find")
    max_chars: int = Field(20000, ge=500, le=100000, description="fetch_text: characters per page (default about 6,000; ask for more only when the caller can read it) or before honest truncation")


class DocumentBroadcastRequest(BaseRequest):
    """
    Reads a document from Nextcloud storage and broadcasts it as TTS
    to a Home Assistant media_player.
    """
    user_context: UserContext
    input_path: str = Field(..., description="Nextcloud path to the text file")
    entity_id: str = Field(..., description="HA media_player entity to broadcast to")
    summary: str | None = Field(None, description="Pre-written summary (uses first 500 chars if omitted)")
    voice: str | None = Field(None, description="TTS voice ID")


class NightModeRequest(BaseRequest):
    """
    Activates night mode: turns off lights, sets climate to sleep temperature,
    and optionally starts sleep sounds or an audiobook.
    """
    user_context: UserContext
    lights: Any | None = Field("all", description="List of light entity_ids or 'all'")
    climate_entity: str | None = Field(None, description="Climate entity to adjust")
    sleep_temp: float = Field(68.0, description="Target sleep temperature (F)")
    media_entity: str | None = Field(None, description="Optional media_player for sleep sounds")
    media_query: str | None = Field(None, description="Search query for sleep sounds/audiobook")


class NetworkDeviceScanRequest(BaseRequest):
    """
    Scans the local network for devices by probing known ports (Roku ECP, webOS,
    Samsung, Chromecast, ESPHome, etc.) and enriches results with device info
    (model, serial, MAC address, friendly name).

    Returns a list of all discovered devices with their IP, type, and metadata.
    Use this to find devices when you don't know their IP or entity_id.
    """
    user_context: UserContext
    subnet: str | None = Field(None, description="Subnet to scan (e.g. '192.0.2.0/24'). Auto-detected from host network if omitted.")
    device_type: str | None = Field(None, description="Filter by device type: 'roku', 'webos', 'samsung', 'cast', 'androidtv', 'esphome', 'all'")
    include_mac: bool | None = Field(True, description="Include MAC address lookup from ARP cache")


class HAConfigRequest(BaseRequest):
    """
    Inspects Home Assistant integration configurations via WebSocket API.
    Use this to diagnose misconfigured integrations (e.g. wrong Ollama URL,
    incorrect entity IDs, disabled components).

    NOTE: This tool is primarily for Voice Assistant troubleshooting in HA.
    It should NOT be used for general chat queries or by OpenWebUI clients.
    Only use when the user explicitly asks to check HA integration settings
    or when diagnosing why a HA integration isn't working.
    """
    user_context: UserContext
    action: Literal["list_integrations", "get_integration", "get_entities", "get_config"] = Field(
        "list_integrations",
        description="Action to perform: list all integration domains, get a specific integration's config entries, list entities by domain, or get full HA config"
    )
    domain: str | None = Field(None, description="Integration domain to inspect (e.g. 'ollama', 'webostv', 'roborock')")
    entity_domain: str | None = Field(None, description="Entity domain to filter by (e.g. 'light', 'media_player', 'weather')")
    keyword: str | None = Field(None, description="Search keyword to filter integrations or entities")


class ResolveStreamRequest(BaseRequest):
    """Request to resolve a media query (track name, video title, etc.) into a playable stream URL."""
    user_context: UserContext
    query: str
    media_type: str | None = Field(None, description="Type of media to resolve: track, video, playlist")
    max_results: int | None = Field(None, description="Maximum number of stream results to return")


class OcrRequest(BaseRequest):
    """
    Extracts all visible text from an image (or a PDF) in the workspace using
    the user-configured vision LLM (vision_ocr_model, e.g. qwen2.5-vl:7b). A PDF
    with a text layer is read from it; a scanned PDF's pages are rendered and
    read by the vision model, a few pages per call (continue with start_page).

    Returns structured fields: full_text, headline, subtext, badge.
    """
    user_context: UserContext
    image_path: str | None = Field(None, description="Path to the image file inside the workspace (e.g. 'sign_original.jpg')")
    # An image sent inline instead of a workspace file (a photo of a food label
    # from the Health hub): base64 bytes, never written outside a temp file.
    image_base64: str | None = Field(None, description="Base64 image bytes, used instead of image_path")
    # A PDF is read too: its text layer for 'general'/'document', else its pages
    # rendered as images, a few pages per call.
    start_page: int = Field(1, ge=1, description="For a PDF: the first page to read (continue a long document)")
    task: str = Field(
        "general",
        description=(
            "Vision task type: 'general', 'document', 'price_scrape', 'recipe', "
            "'plant_identify' or 'plant_diagnose'."
        ),
    )
    context: str | None = Field(
        None,
        description="Extra context for the task's prompt (e.g. a plant's care history and symptoms).",
    )
    model: str | None = Field(None, description="Override vision model name (default: vision_ocr_model setting)")
    proxy_url: str | None = Field(None, description="Override LLM proxy URL (default: llm_local_url setting)")


class PhotoUploadRequest(BaseRequest):
    """Stores a photo in the household's Nextcloud under ``folder``.

    The Garden hub keeps a growth journal in ``Garden/Photos/<plant>/``; it never
    holds Nextcloud credentials itself, so the bytes come through here. With
    ``thumbnail_max_px`` the same request also returns a base64 thumbnail, made
    by the one image stack that already depends on Pillow.
    """
    user_context: UserContext
    folder: str = Field(..., description="Path inside Nextcloud, e.g. 'Garden/Photos/<plant_id>'")
    filename: str = Field(..., description="File name to store (made safe)")
    data: str = Field(..., description="The file, base64")
    content_type: str | None = Field(None, description="MIME type; guessed from the name when absent")
    thumbnail_max_px: int = Field(
        0, ge=0, le=2048, description="Longest side of the returned JPEG thumbnail (0 = no thumbnail)"
    )


class ImageEditRequest(BaseRequest):
    """
    Edits an existing image in the workspace using the user-configured image
    editing model (image_edit_model, e.g. qwen-image-edit-rapid-aio:q4_k) via
    the LLM proxy /v1/images/edits endpoint.

    Reads the source image, sends it with an editing instruction, and saves the
    result back into the workspace.

    A face swap is a two-image edit, so it takes a second path:
    ``image_path`` is the photo to keep and ``face_image_path`` supplies the
    donor face copied onto it. The model is only ever shown one image when the
    donor is absent, so a swap request without it is rejected instead of
    quietly producing an edit of the wrong photo.
    """
    user_context: UserContext
    image_path: str = Field(..., description="Path to the source image inside the workspace (e.g. 'sign_original.jpg')")
    prompt: str = Field(..., description="Editing instruction, e.g. 'Make this image look old and remove the website link on the sign'")
    face_image_path: str | None = Field(None, description="Second workspace image supplying the donor face for a face swap. Required when the prompt asks to swap or transfer a face: the face from this image is copied onto image_path.")
    output_path: str | None = Field(None, description="Path to save the edited image (default: '<stem>_edited.<ext>' next to the source)")
    size: str | None = Field(None, description="Output size as WxH (default: source image size, max 2048x2048)")
    model: str | None = Field(None, description="Override image edit model name (default: image_edit_model setting)")
    proxy_url: str | None = Field(None, description="Override LLM proxy URL (default: llm_local_url setting)")


class ImageEditInlineRequest(BaseRequest):
    """
    Edits a picture sent in the request (a data: URL or bare base64) with the
    same image_edit_model and LLM proxy as ImageEditRequest, and returns the
    result as base64 instead of saving it to a workspace. Used by drawings.
    """
    image: str = Field(..., description="The source picture as a data: URL or bare base64 (PNG, JPEG or WebP)")
    prompt: str = Field(..., description="Editing instruction")
    size: str | None = Field(None, description="Output size as WxH (default: source image size, max 2048x2048)")
    model: str | None = Field(None, description="Override image edit model name (default: the purpose's setting, else image_edit_model)")
    proxy_url: str | None = Field(None, description="Override LLM proxy URL (default: llm_local_url setting)")
    purpose: str | None = Field(None, description="Purpose such as 'family_drawing'; selects family_drawing_edit_model when no model override is given")


class PodcastRenderRequest(BaseRequest):
    """
    Renders a two-host podcast episode on the alpaca dashboard's Podcast Studio
    and saves the mixed WAV into the workspace.

    The script is speaker-tagged, one turn per line ("HOST A: ..." / "HOST B:
    ..."). The renderer speaks each turn with that host's curated Kokoro voice,
    synthesizes a music bed, ducks it under the speech and mixes the result. An
    optional OpenVoice clone can be layered onto a host; it is only attached when
    the clone key is exactly 'host_clone_<pair_id>_<a|b>', and a clone whose
    recorded gender differs from the host's source voice is reported as a warning
    rather than silently producing a wrong-sounding voice.
    """
    user_context: UserContext
    script: str = Field(..., description="Speaker-tagged script, one turn per line ('HOST A: ...').")
    pair_id: str | None = Field(None, description="Curated voice pair: duo_warm | duo_bright | duo_deep | duo_witty")
    output_path: str | None = Field(None, description="WAV path to write in the workspace (default 'podcast.wav')")
    bed_preset: str | None = Field(None, description="Music bed style: ambient_warm | lofi_calm | minimal_pulse | acoustic_morning | deep_focus")
    voice_profiles: dict[str, str] = Field(default_factory=dict, description="OpenVoice clones keyed 'host_clone_<pair_id>_<a|b>'")


class SpeakerIdentifyRequest(BaseRequest):
    """
    Identifies which family member a recorded clip belongs to, by comparing
    its locally computed voice signature with the ones people enrolled.

    The threshold is optional; identity's default is calibrated for this
    model. The full ranking is returned even when nothing clears the
    threshold, because "closest is X, but it is not them" is the answer a
    caller usually needs.
    """
    user_context: UserContext
    audio_path: str = Field(..., description="Path to the audio clip inside the workspace (e.g. 'visitor/doorbell.wav')")
    threshold: float | None = Field(None, description="Optional similarity floor in 0..1; omit for the calibrated default")


class ListVoicesRequest(BaseRequest):
    """
    Lists the enrolled OpenVoice speaker profiles and the curated podcast host
    pairs, each with its source voice, role and gender.

    Call it before assigning a clone to a host: a clone only transfers timbre
    well onto a source voice of the same gender, and this is where a caller
    learns both sides of that pair.
    """
    user_context: UserContext
    pair_id: str | None = Field(None, description="Restrict the host list to one pair id (default: all pairs)")


class LocationRequest(BaseRequest):
    """Request to query family location, HA zone matching, speed, dwell time, and travel telemetry."""

    @model_validator(mode="before")
    @classmethod
    def map_travel_aliases(cls, data: Any) -> Any:
        """Keep a travel question whose origin is named, however it was named.

        A model asked "how long to drive from the shop to home" reaches for
        ``from``, ``from_place``, ``start`` or ``origin_place`` about equally
        often, and ``extra="ignore"`` would silently drop every one of them -
        leaving the call with no origin at all, which is how a place-to-place
        question turned into "how long until Sam is home".
        """
        if isinstance(data, dict):
            data = dict(data)
            if not data.get("origin"):
                for alias in ("from", "from_place", "start", "start_place", "origin_place"):
                    if isinstance(data.get(alias), str) and data[alias].strip():
                        data["origin"] = data[alias]
                        break
            if not data.get("destination"):
                for alias in ("destination", "to_place", "end", "end_place"):
                    if isinstance(data.get(alias), str) and data[alias].strip():
                        data["destination"] = data[alias]
                        break
            if not data.get("mode") and isinstance(data.get("travel_mode"), str):
                data["mode"] = data["travel_mode"]
        return data

    user_context: UserContext | None = None
    user: str | None = Field(None, description="Person or user to locate (e.g. 'Alex', 'Sam', 'me')")
    person: str | None = Field(None, description="Alias for user")
    target: str | None = Field(None, description="Alias for user")
    detail: str | None = Field(None, description="Type of detail: 'summary', 'speed', 'dwell', 'frequented', 'cost', 'vehicle', 'eta' (how long until they get somewhere, e.g. 'when will Sam be home?'), or 'closest' (who can get to a place soonest, e.g. 'who is closest to the school?')")
    to: str | None = Field(None, description="For detail 'eta' or 'closest': the place, a Home Assistant zone name such as 'home', 'work' or 'school' (eta defaults to 'home')")
    destination: str | None = Field(None, description="Alias for 'to'. Use it for 'how long to get to <place>'.")
    origin: str | None = Field(None, description="Where the trip starts: a saved place, a zone, a street address or 'lat,lon'. Omit it to travel from the person's latest position.")
    mode: str | None = Field(None, description="How they travel: 'driving' (default) or 'walking'.")
    hours: float | None = Field(24.0, description="Hours of history to analyze for telemetry (default: 24.0)")



class DropInRequest(BaseRequest):
    """Start, end, or inspect a Drop In between Echo devices.

    ``target_room`` is what the person called the room (or ``room_of:<person>``
    for "where <person> is"). ``target_user_id`` resolves that person's room
    through the hub's Bluetooth room detection. ``target_device`` names one Echo
    directly. ``source_satellite`` is the Echo that heard the request; it defaults
    to ``user_context.voice_satellite``.
    """

    @model_validator(mode="before")
    @classmethod
    def map_action_aliases(cls, data: Any) -> Any:
        """Map common LLM action aliases to the canonical Literal values."""
        if isinstance(data, dict):
            data = dict(data)
            action = data.get("action")
            if action is not None:
                if action in ("hang_up", "hangup", "hang up", "stop", "end_call", "leave"):
                    data["action"] = "end"
                elif action in ("begin", "call", "drop_in", "start_call"):
                    data["action"] = "start"
                elif action in ("list", "active"):
                    data["action"] = "status"
        return data

    action: Literal["start", "end", "status"] = Field(
        "start", description="start a Drop In, end the active one, or list active Drop Ins."
    )
    target_room: str | None = Field(
        None, description="Room or area name, alias, floor, or 'room_of:<person>'."
    )
    target_user_id: str | None = Field(
        None, description="Person whose current room (hub Bluetooth presence) to drop in on."
    )
    target_device: str | None = Field(
        None, description="Explicit Echo node or friendly name to drop in on."
    )
    source_satellite: str | None = Field(
        None, description="assist_satellite.* entity that heard the request; defaults to the voice satellite."
    )


class VacuumRequest(BaseRequest):
    """Room-targeted vacuum commands: clean a room, start/pause/stop/dock, locate, or status.

    ``rooms`` names the areas to clean; ``room`` is the singular alias. ``here`` means the
    room the speaker (or their voice satellite) is in. ``exclude_occupied`` skips areas a
    family member is presently in. ``vacuum_name`` picks one vacuum by friendly name, alias
    or entity id; omitted when only one vacuum exists. ``repeat`` is how many passes.
    """

    @model_validator(mode="before")
    @classmethod
    def map_vacuum_aliases(cls, data: Any) -> Any:
        """Map common LLM action and target aliases to the canonical fields."""
        if isinstance(data, dict):
            data = dict(data)
            action = data.get("action")
            if action is not None and isinstance(action, str):
                low = action.strip().lower()
                if low in ("clean", "clean_room", "vacuum"):
                    data["action"] = "clean_room"
                elif low in ("go", "begin", "run", "start_cleaning"):
                    data["action"] = "start"
                elif low in ("halt", "kill", "end", "abort"):
                    data["action"] = "stop"
                elif low in ("return_home", "go_home", "home", "base", "charge"):
                    data["action"] = "dock"
                elif low in ("find", "locating"):
                    data["action"] = "locate"
            if "room" in data and "rooms" not in data:
                room = data.pop("room")
                if (isinstance(room, str) and room.strip()) or room is not None:
                    data["rooms"] = [room]
            if "vacuum" in data and "vacuum_name" not in data:
                vac = data.pop("vacuum")
                if isinstance(vac, str) and vac.strip():
                    data["vacuum_name"] = vac
        return data

    action: Literal["clean_room", "start", "pause", "stop", "dock", "locate", "status"] = Field(
        "start", description="clean_room, start, pause, stop, dock, locate or status."
    )
    rooms: list[str] = Field(default_factory=list, description="Area or room names to clean.")
    room: str | None = Field(None, description="Singular alias for rooms (one room).")
    here: bool = Field(False, description="Clean the room the speaker or satellite is in.")
    exclude_occupied: bool = Field(False, description="Skip areas a family member is in.")
    vacuum_name: str | None = Field(None, description="Friendly name, alias or entity id of the vacuum.")
    repeat: int = Field(1, ge=1, description="How many cleaning passes.")
    user_context: UserContext | None = None

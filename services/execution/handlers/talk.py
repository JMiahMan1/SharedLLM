import asyncio
import base64
import binascii
import difflib
import json
import logging
import re
import time
import urllib.parse
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from services.common.logging_utils import describe_exc
from services.common.sealed import is_sealed

try:
    from personal_data import missing_account_message, resolve_personal_data_provider
    from schemas import ExecutionResult, TalkRequest
    from tts import text_to_speech
except ImportError:
    from ..personal_data import missing_account_message, resolve_personal_data_provider
    from ..schemas import ExecutionResult, TalkRequest
    from ..tts import text_to_speech
from services.execution.handlers import family_chat

log = logging.getLogger("execution.talk")

TALK_UPLOAD_DIR = "Talk Uploads"
_JARVIS_TASKS: set[asyncio.Task] = set()
_GAME_TASKS: set[asyncio.Task] = set()
_TALK_RETRIES = 3
_TALK_RETRY_DELAY = 2


# Rooms the bot account could not join (a one-to-one room cannot take a third
# member; a non-moderator cannot add one), and until when not to try again.
_BOT_UNJOINABLE: dict[str, float] = {}
_BOT_RETRY_S = 600.0


def _jarvis_bot() -> Any | None:
    """Jarvis's own Nextcloud account, when one is configured.

    Without it every bot post (a game question, a verdict, an @Jarvis answer)
    went out under the account of whoever triggered it, so "✅ Sam got it!"
    was authored by Sam.
    """
    from services import config

    user = config.runtime_value("JARVIS_BOT_NC_USER", "JARVIS_BOT_NC_USER", "")
    password = config.runtime_value("JARVIS_BOT_NC_PASS", "JARVIS_BOT_NC_PASS", "")
    if not (config.NEXTCLOUD_URL and user and password):
        return None
    try:
        from personal_data import NextcloudPersonalDataProvider
    except ImportError:
        from ..personal_data import NextcloudPersonalDataProvider
    return NextcloudPersonalDataProvider(base_url=config.NEXTCLOUD_URL, username=user, password=password)


async def _post_as_jarvis(provider: Any, token: str, data: dict[str, Any]) -> tuple[bool, Any, str]:
    """Post a bot message to the room as Jarvis's own account.

    If the bot is not in the room yet, the person whose action led here adds
    it once. Where it cannot join, the message goes out under that person's
    account as before; its envelope still marks it as Jarvis's.
    """
    endpoint = f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(token)}"
    if isinstance(provider, family_chat.OwnChat):
        return await provider.as_jarvis().request("POST", endpoint, data=data)
    bot = _jarvis_bot()
    if bot is not None and _BOT_UNJOINABLE.get(token, 0.0) <= time.monotonic():
        ok, resp, message = await bot.request("POST", endpoint, data=data)
        if ok:
            return ok, resp, message
        added, _, _ = await provider.request(
            "POST",
            f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(token)}/participants",
            data={"newParticipant": bot.username, "source": "users"},
        )
        if added:
            ok, resp, message = await bot.request("POST", endpoint, data=data)
            if ok:
                log.info("[talk] Jarvis's account joined room %s", token)
                return ok, resp, message
        log.info("[talk] Jarvis's account cannot post in room %s; posting as the member", token)
        _BOT_UNJOINABLE[token] = time.monotonic() + _BOT_RETRY_S
    return await _talk_request_with_retry(provider, "POST", endpoint, data=data)


def _game_task_done(task: asyncio.Task) -> None:
    # Nobody awaits a background game answer, so surface its failure here
    # instead of letting the round silently stall.
    _GAME_TASKS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        log.error("[talk/game] Game answer failed", exc_info=task.exception())


async def _talk_request_with_retry(provider: Any, method: str, endpoint: str, *, params: dict | None = None, data: dict | None = None, timeout: int = 30) -> tuple[bool, Any, str]:
    """Retry provider.request() on connection errors up to _TALK_RETRIES times.

    A refused request (Talk answering with an OCS error, such as a wrong
    endpoint) is not retried, but it is logged. The handler only hands the UI
    a generic failure, so without this line Talk's actual status text (for
    example "Invalid query") was lost.
    """
    last_exc: Exception | None = None
    for attempt in range(_TALK_RETRIES):
        try:
            ok, payload, message = await provider.request(method, endpoint, params=params, data=data, timeout=timeout)
        except Exception as e:
            last_exc = e
            log.warning(f"[talk] request attempt {attempt + 1}/{_TALK_RETRIES} failed: {describe_exc(e)}")
            if attempt < _TALK_RETRIES - 1:
                await asyncio.sleep(_TALK_RETRY_DELAY)
            continue
        if not ok:
            log.warning("[talk] %s %s failed: %s", method, endpoint, message or "Talk refused the request")
        return ok, payload, message
    return False, None, f"Talk request failed after {_TALK_RETRIES} attempts: {describe_exc(last_exc) if last_exc else 'unknown'}"


def _decode_audio(audio_base64: str) -> bytes:
    """Decodes base64 audio, handling potential data URL prefixes and padding."""
    try:
        b64_data = audio_base64
        if "," in b64_data:
            b64_data = b64_data.split(",")[1]

        # Add padding if necessary
        missing_padding = len(b64_data) % 4
        if missing_padding:
            b64_data += '=' * (4 - missing_padding)

        return base64.b64decode(b64_data)
    except Exception as e:
        log.error(f"Audio decoding failed: {e}")
        return b""


def _conversation_summary(conversation: dict[str, Any]) -> dict[str, Any]:
    last_message = conversation.get("lastMessage") or {}
    return {
        "id": conversation.get("id"),
        "token": conversation.get("token"),
        "display_name": conversation.get("displayName") or conversation.get("name") or conversation.get("token"),
        "name": conversation.get("name"),
        "description": conversation.get("description"),
        "unread_messages": conversation.get("unreadMessages", 0),
        "last_activity": conversation.get("lastActivity"),
        "last_message": last_message.get("message"),
        # Who said it and when, so a conversation list can read
        # "Sam: Dinner at 6 | 5:02 PM" the way every messenger does.
        "last_message_actor": last_message.get("actorDisplayName"),
        "last_message_actor_id": last_message.get("actorId"),
        "last_message_timestamp": last_message.get("timestamp"),
        # The id lets a notifier tell a new message from one it already
        # announced; system lines ("Sam joined") are not worth a buzz.
        "last_message_id": last_message.get("id"),
        "last_message_system": bool(last_message.get("systemMessage")),
        # Talk room type: 1 one-to-one, 2 group, 3 public, 4 changelog.
        "type": conversation.get("type"),
        # Whether there is already a call to join, and whether this person is
        # allowed to start one. The call list uses both for its button.
        "has_call": bool(conversation.get("hasCall", False)),
        "can_start_call": bool(conversation.get("canStartCall", True)),
        "unread_mention": bool(conversation.get("unreadMention", False)),
        # Read receipts: everyone has read up to last_common_read; you have
        # read up to last_read (where the "new messages" line goes).
        "last_common_read": conversation.get("lastCommonReadMessage"),
        "last_read": conversation.get("lastReadMessage"),
        # Owners and moderators (1, 2) may delete a conversation and manage
        # its members; everyone else can only leave it.
        "can_moderate": conversation.get("participantType") in (1, 2),
        # Our own chat lists the groups Jarvis may write to; he reads only those he was invited to.
        "can_read": conversation.get("canRead") is not False,
    }


#: Open polls pinned above a conversation, newest first.
MAX_POLLS = 5


def _poll_summary(poll: dict[str, Any]) -> dict[str, Any]:
    """A Talk poll in the shape the chat shows: each option with its votes.

    Talk returns options as plain strings and the counts as
    ``{"option-0": n, ...}`` (empty while results are hidden until you vote).
    """
    votes = poll.get("votes") if isinstance(poll.get("votes"), dict) else {}
    options = [
        {"id": index, "label": str(label), "numVotes": int(votes.get(f"option-{index}", 0) or 0)}
        for index, label in enumerate(poll.get("options") or [])
    ]
    return {
        "id": poll.get("id"),
        "question": poll.get("question"),
        "status": poll.get("status"),
        "options": options,
        "num_voters": poll.get("numVoters"),
        "voted_self": poll.get("votedSelf") or [],
    }


def _participant_summary(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "attendee_id": p.get("attendeeId"),
        "actor_type": p.get("actorType"),
        "actor_id": p.get("actorId"),
        "display_name": p.get("displayName") or p.get("actorId"),
        "is_moderator": p.get("participantType") in (1, 2),
    }


def _message_summary(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": message.get("id"),
        "token": message.get("token"),
        "actor_type": message.get("actorType"),
        "actor_id": message.get("actorId"),
        "actor_display_name": message.get("actorDisplayName") or message.get("actorId") or "Unknown",
        "timestamp": message.get("timestamp"),
        "message_type": message.get("messageType"),
        "system_message": message.get("systemMessage"),
        "message": message.get("message"),
        "is_replyable": message.get("isReplyable", False),
        # Talk sends both with every message, so the feed can show reaction
        # chips without a request per message.
        "reactions": message.get("reactions") or {},
        "reactions_self": message.get("reactionsSelf") or [],
        "parent": _parent_summary(message.get("parent")),
        "parameters": _parameters_summary(message.get("messageParameters")),
        "last_edit_time": message.get("lastEditTimestamp"),
        "deleted": message.get("messageType") == "comment_deleted",
    }


#: Talk posts a reaction (and its removal) as a system message whose parent is
#: the message reacted to. Talk's own client hides them and updates the parent;
#: drawn as they were, each reaction became a stray centred emoji in the feed and
#: used up the history page. They stay out of the feed, but still count for
#: ``last_id``, so a long poll moves past them and tells the app to refetch.
_HIDDEN_SYSTEM_MESSAGES = frozenset({"reaction", "reaction_deleted", "reaction_revoked"})


def _is_hidden_update(message: dict[str, Any]) -> bool:
    return message.get("messageType") == "system" and message.get("systemMessage") in _HIDDEN_SYSTEM_MESSAGES


def _feed(data: Any) -> dict[str, Any]:
    """A page of Talk messages as the app reads it: the visible ones, the
    newest id seen (hidden updates included), and the messages that changed."""
    raw = [item for item in (data or []) if isinstance(item, dict)]
    ids = [int(item["id"]) for item in raw if isinstance(item.get("id"), int)]
    updated = sorted({
        int(item["parent"]["id"])
        for item in raw
        if _is_hidden_update(item) and isinstance(item.get("parent"), dict) and isinstance(item["parent"].get("id"), int)
    })
    return {
        "messages": [_message_summary(item) for item in raw if not _is_hidden_update(item)],
        "last_id": max(ids) if ids else None,
        "updated": updated,
    }


def _reaction_detail(data: Any, me: str | None) -> dict[str, Any]:
    """Talk's ``{emoji: [actors]}`` as counts, my own emoji, and who reacted.

    Talk answers an empty list (PHP's empty array) when nobody has reacted.
    Only an actor with my user id is me: two people never share a reaction.
    """
    counts: dict[str, int] = {}
    mine: list[str] = []
    reactors: dict[str, list[dict[str, Any]]] = {}
    me_id = (me or "").lower()
    if isinstance(data, dict):
        for emoji, actors in data.items():
            if not isinstance(actors, list) or not actors:
                continue
            people = [
                {
                    "actor_type": a.get("actorType"),
                    "actor_id": a.get("actorId"),
                    "display_name": a.get("actorDisplayName") or a.get("actorId") or "Someone",
                    "timestamp": a.get("timestamp"),
                }
                for a in actors
                if isinstance(a, dict)
            ]
            if not people:
                continue
            counts[str(emoji)] = len(people)
            reactors[str(emoji)] = people
            if me_id and any(p["actor_type"] == "users" and str(p["actor_id"] or "").lower() == me_id for p in people):
                mine.append(str(emoji))
    return {"reactions": counts, "reactions_self": mine, "reactors": reactors}


_PARAMETER_FIELDS = ("type", "id", "name", "mimetype", "size", "path", "link", "preview-available", "mention-id")


def _parameters_summary(parameters: Any) -> dict[str, dict[str, Any]]:
    """The rich objects a message's {placeholders} stand for.

    A shared file arrives as the text "{file}" and a mention as
    "{mention-user1}"; the objects say what to draw in their place. Talk sends
    an empty list instead of an empty object when there are none.
    """
    if not isinstance(parameters, dict):
        return {}
    return {
        key: {field: value[field] for field in _PARAMETER_FIELDS if field in value}
        for key, value in parameters.items()
        if isinstance(value, dict)
    }


def _parent_summary(parent: Any) -> dict[str, Any] | None:
    """The message a reply quotes, cut down to what a quote bubble shows."""
    if not isinstance(parent, dict) or not parent.get("id"):
        return None
    return {
        "id": parent.get("id"),
        "actor_display_name": parent.get("actorDisplayName") or parent.get("actorId") or "Unknown",
        "message": (parent.get("message") or "")[:280],
    }

def validate_jarvis_mention(message: str | None) -> bool:
    """Parses real-time text input configurations looking for the identifier prefix: @Jarvis."""
    if not message:
        return False
    return message.lstrip().lower().startswith("@jarvis")


async def _get_talk_model_from_settings() -> str:
    """Resolve assistant/librarian model from Identity settings for Talk. Never use 'auto'."""
    try:
        import aiohttp

        from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client, client.get(
            f"{IDENTITY_SVC}/api/settings",
            headers={"X-Internal-Secret": INTERNAL_SECRET}
        ) as resp:
            settings: dict[str, Any] = {}
            if resp.status == 200:
                settings = {item["key"]: item["value"] for item in await resp.json()}
            model = (
                settings.get("librarian_model")
                or settings.get("ollama_librarian_model")
                or settings.get("assistant_model")
            )
            if model:
                return model
    except Exception as e:
        log.warning(f"Failed to resolve Talk model from settings: {e}")
    raise RuntimeError("No assistant/librarian model configured in Identity settings")


async def _claim_jarvis_question(token: str, message_id: Any) -> None:
    """Mark an @Jarvis question as answered here (see JARVIS_TALK_CLAIM_KEY).

    Best effort: without Redis the worst case is the old double answer.
    """
    if message_id is None:
        return
    try:
        import redis.asyncio as redis

        from services.config import JARVIS_TALK_CLAIM_KEY, REDIS_URL

        r = redis.from_url(REDIS_URL, decode_responses=True)
        try:
            await r.set(JARVIS_TALK_CLAIM_KEY.format(token=token, message_id=message_id), "1", ex=86400)
        finally:
            await r.aclose()
    except Exception as e:  # never block the send on this
        log.warning(f"[Jarvis] could not claim question {message_id}: {e}")


def _assistant_post(answer: str) -> str:
    """Mark an answer as Jarvis's own words.

    Talk has no bot account here, so the answer is posted with the asker's
    login; without a mark it read as if they had written it. The envelope
    (same wire format as cards, see services/ui/src/lib/chatEnvelope.ts) lets
    the panel draw it as Jarvis while other Talk clients still show the text.
    """
    body = json.dumps({"kind": "assistant", "title": "Jarvis"})
    return f"{answer.strip()}\n\n{ENVELOPE_FENCE}\n{body}\n{ENVELOPE_FENCE}"


async def _room_context(provider: Any, token: str, limit: int = 20) -> list[dict[str, str]]:
    """The room's own recent messages, so answers follow what was said.

    The stored transcript only ever holds Jarvis Q&A; the family's chatter is
    in the room itself, so it is read straight from the conversation. Jarvis's
    own replies carry the envelope and are trimmed back to their text.
    """
    ok, data, _message = await _talk_request_with_retry(
        provider,
        "GET",
        f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(token)}",
        params={"lookIntoFuture": "0", "limit": str(limit)},
    )
    if not ok or not isinstance(data, list):
        return []
    turns: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        summary = _message_summary(item)
        if summary["deleted"] or summary["system_message"]:
            continue
        text = str(summary["message"] or "").strip()
        if is_sealed(text):
            # A private chat's ciphertext: nothing for the assistant to read.
            continue
        if not text:
            continue
        if ENVELOPE_FENCE in text:
            text = text.split(ENVELOPE_FENCE)[0].strip()
            if text:
                turns.append({"role": "assistant", "content": text})
        else:
            name = str(summary["actor_display_name"] or "family").strip()
            turns.append({"role": "user", "content": f"{name}: {text}"})
    return turns[-limit:]


_STEPS_COMMAND_RE = re.compile(r"^steps(?:\s+(?:for\s+)?@?([A-Za-z0-9_.-]+))?$", re.IGNORECASE)


def parse_steps_command(query: str) -> str | None:
    """Return the target username (or '' for self) when query is a steps command.

    Accepted forms: "steps", "steps @sam", "steps sam", "steps for sam".
    Returns None when the query is not a steps command.
    """
    m = _STEPS_COMMAND_RE.match((query or "").strip())
    if not m:
        return None
    target = (m.group(1) or "").strip().lower().lstrip("@")
    return target


async def _fetch_geo_json(path: str, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """GET a geo endpoint and return (status, json-dict)."""
    import aiohttp

    from services.common.http import get_client
    from services.config import GEO_SVC_URL, INTERNAL_SECRET

    url = f"{GEO_SVC_URL.rstrip('/')}{path}"
    async with get_client() as client, client.get(
        url,
        params=params,
        headers={"X-Internal-Secret": INTERNAL_SECRET},
        timeout=aiohttp.ClientTimeout(total=8.0),
    ) as resp:
        body = await resp.json(content_type=None)
        return resp.status, body if isinstance(body, dict) else {}


def _format_steps_reply(target: str, summary: dict[str, Any], goals: dict[str, Any] | None = None) -> str:
    """Format a human-friendly steps summary for chat."""
    name = str(summary.get("user_id") or target).strip() or target
    display = name[:1].upper() + name[1:] if name else "You"
    today = int(summary.get("steps_today") or 0)
    total = int(summary.get("steps_total") or 0)
    avg = int(summary.get("steps_average") or 0)
    workouts = int(summary.get("workout_count") or 0)
    distance = float(summary.get("workout_distance_miles") or 0.0)
    points = int(summary.get("points") or 0)
    badges = int(summary.get("achievements_earned") or 0)
    window = str(summary.get("window") or "week")
    days = int(summary.get("days") or 0)

    goal = 0
    if isinstance(goals, dict):
        try:
            goal = int(goals.get("daily_steps") or 0)
        except Exception:
            goal = 0

    lines = [f"Steps for {display}"]
    if goal > 0:
        pct = min(100, int((today / goal) * 100)) if goal else 0
        lines.append(f"Today: {today:,} / {goal:,} steps ({pct}% of goal)")
    else:
        lines.append(f"Today: {today:,} steps")
    if window == "today":
        window_label = "Today"
    elif window == "week":
        window_label = "This week"
    elif window == "month":
        window_label = "This month"
    else:
        window_label = f"Last {days} days" if days else "Total"
    if window != "today":
        lines.append(f"{window_label}: {total:,} steps (avg {avg:,}/day)")
    if workouts > 0:
        lines.append(f"Workouts: {workouts} ({distance:.1f} mi)")
    else:
        lines.append("Workouts: none logged yet")
    lines.append(f"Points: {points} | Badges: {badges}")
    return "\n".join(lines)


async def handle_steps_command(
    query: str,
    *,
    actor_user_id: str,
    viewer_is_admin: bool = False,
) -> str | None:
    """Handle `@Jarvis steps [@user]`.

    Returns a reply string when the query is a steps command, or None when it
    is not. Errors are returned as a friendly message (still a string) so the
    caller can post it without falling back to the LLM.
    """
    target = parse_steps_command(query)
    if target is None:
        return None

    clean_actor = (actor_user_id or "").split(".")[-1].lower().strip()
    clean_target = target or clean_actor
    if clean_target in {"me", "myself", "my"}:
        clean_target = clean_actor
    if not clean_target:
        return "I couldn't tell whose steps to look up."

    params: dict[str, Any] = {"user_id": clean_target, "window": "week", "viewer": clean_actor}
    try:
        status, summary = await _fetch_geo_json("/activity/summary", params)
    except Exception as e:
        log.warning("[talk] steps command geo lookup failed: %s", e)
        return "I couldn't reach the health data right now. Please try again in a moment."

    if status == 404:
        if clean_target == clean_actor:
            return "I don't have any step data for you yet."
        return f"I can't show {clean_target}'s steps because they haven't shared their activity with you."
    if status >= 400:
        log.warning("[talk] steps command geo returned %s: %s", status, summary)
        return "I couldn't load steps right now. Please try again in a moment."

    goals: dict[str, Any] | None = None
    try:
        g_status, g_body = await _fetch_geo_json("/goals", {"user_id": clean_target, "viewer": clean_actor})
        if g_status == 200 and isinstance(g_body.get("goals"), dict):
            goals = g_body["goals"]
    except Exception:
        goals = None

    return _format_steps_reply(clean_target, summary, goals)


async def run_jarvis_orchestration(query: str, token: str, user_context: Any, reply_to: int | None = None):
    """Invokes the execution loop orchestrator and delivers the result back to NextCloud Talk."""
    try:
        from services.gateway.history import get_room_history, update_room_history
        from services.gateway.orchestrator import process_full_orchestration, strip_json_from_response

        provider = await family_chat.own_chat(user_context) or resolve_personal_data_provider(user_context)
        if not provider:
            log.error("[Jarvis] Personal data provider not found for user context.")
            return

        creds = user_context.model_dump() if hasattr(user_context, "model_dump") else user_context.dict()

        # Fast path: built-in chat commands (no LLM). "@Jarvis steps" reports
        # health steps from geo for the caller, or for a consenting named user.
        steps_reply = await handle_steps_command(
            query,
            actor_user_id=str(creds.get("user") or ""),
        )
        if steps_reply is not None:
            ok, _data, message = await _post_as_jarvis(
                provider,
                token,
                {"message": _assistant_post(steps_reply), **({"replyTo": str(reply_to)} if reply_to else {})},
            )
            if not ok:
                log.error(f"[Jarvis] Failed to post steps answer to Nextcloud Talk: {message}")
            else:
                await update_room_history(token, "user", query)
                await update_room_history(token, "assistant", steps_reply)
            return

        # Family group chat framing: orchestrator appends the full tool guide and
        # the dynamic Active User, Device & True Capability Profile for this speaker.
        speaker = str(creds.get("user") or "").strip()
        system_prompt = (
            "You are Jarvis, the household's local companion running on SharedLLM.\n"
            "This family uses Jarvis Guardian for device bedtime/downtime and screen-time management.\n"
            "IMPORTANT: When someone asks why their phone says downtime/bedtime/locked, asks about their "
            "screen time, or asks you to unlock their phone, NEVER claim phone locks are only device passcodes. "
            "Check GuardianStatusRequest first.\n"
            "Follow the Active User, Device & True Capability Profile in the turn context strictly:\n"
            "- If the speaker is an Admin, you can check container/service logs, inspect or restart services "
            "(ControlPlaneRequest), check any family member's read-only Guardian status, run tasks or missions, "
            "and explain technical issues conversationally to the family.\n"
            "- If the speaker is NOT an admin, keep actions scoped to their own account (read-only Guardian "
            "status for themselves, checking Jarvis service health when an outage affects their question, "
            "creating/reading their own notes, checking off their own chores, adding their own calendar entries, "
            "to-dos, timers, and searches). Never expose admin logs or another person's Guardian info.\n"
            "- Guardian access from chat is ALWAYS read-only (you can never unlock a phone or change rules).\n"
            "Writing style: talk like a real, grounded person. NEVER use em dashes or en dashes, and avoid "
            "canned AI-isms or sycophantic openers (such as 'You're absolutely right', 'Great question', "
            "'Certainly!', 'I hear you loud and clear', 'No worries at all', 'fair and useful distinction', "
            "'delve', or 'happy to help')."
        )

        # The room's own recent messages lead; the stored transcript is the
        # fallback when the conversation cannot be read.
        room_context = await _room_context(provider, token) or await get_room_history(token)

        job_payload = {
            "query": query,
            "history": room_context,
            "model": await _get_talk_model_from_settings(),
            "creds": creds,
            "speaker": speaker,
            "surface": "family_group_chat",
            "system": system_prompt,
            "show_thinking": False,
            "include_curriculum": False,
            "queue_timeout": 120.0,
        }

        # Invoke the execution loop orchestrator
        ans = await process_full_orchestration(job_payload)

        # Output pipeline delivery back into the Nextcloud Talk room session stream
        from services.common.text_style import clean_jarvis_prose
        cleaned_ans = clean_jarvis_prose(strip_json_from_response(ans))

        ok, _data, message = await _post_as_jarvis(
            provider,
            token,
            # A reply to the question, so the answer sits under what was asked.
            {"message": _assistant_post(cleaned_ans), **({"replyTo": str(reply_to)} if reply_to else {})},
        )
        if not ok:
            log.error(f"[Jarvis] Failed to post answer to Nextcloud Talk: {message}")
        else:
            # Persist the exchange for the room's next question (and for the
            # gateway's Talk monitor, which reads the same transcript).
            await update_room_history(token, "user", query)
            await update_room_history(token, "assistant", cleaned_ans)
            log.info(f"[Jarvis] Successfully posted answer to room {token}")
    except Exception as e:
        from services.common.backend_health import BackendUnavailable

        # orchestrator.LocalAIOffline is raised from the breaker's BackendUnavailable.
        offline = next((c for c in (e, e.__cause__) if isinstance(c, BackendUnavailable)), None)
        if offline is not None:
            # The local AI is off: the breaker logged it once with its error id; one
            # line here, not a traceback per question.
            log.info(f"[Jarvis] Local AI offline (error id {offline.error_id}); told room {token}")
            reply = offline.message
        else:
            log.error(f"[Jarvis] Orchestration failed: {e}", exc_info=True)
            reply = "I could not answer that just now. Try again in a moment."
        # A silent failure left the room with a "Jarvis is thinking..." bubble
        # that never resolved. Say so, in the room, where the person asked.
        try:
            ok, _data, message = await _post_as_jarvis(
                provider,
                token,
                {
                    "message": _assistant_post(reply),
                    **({"replyTo": str(reply_to)} if reply_to else {}),
                },
            )
            if not ok:
                log.error(f"[Jarvis] Could not post the failure notice: {message}")
        except Exception as post_error:  # NameError included, if provider never bound
            log.error(f"[Jarvis] Could not post the failure notice: {post_error}")


CARD_KINDS = ("activity", "game", "creation", "system")

ENVELOPE_FENCE = "```jarvis-envelope"


def _encode_envelope(text: str, card: dict) -> str:
    """Append a Jarvis card to human-readable text.

    The wire format is duplicated in the UI (services/ui/src/lib/chatEnvelope.ts)
    and pinned by tests on both sides: a bot post is still a plain Talk string,
    so old clients keep reading the text and only Jarvis renders the card.
    """
    body = {
        "kind": card["kind"],
        "title": card["title"],
    }
    if card.get("detail"):
        body["detail"] = card["detail"]
    if card.get("stars") is not None:
        body["stars"] = card["stars"]
    if card.get("stats"):
        body["stats"] = [
            {"label": s["label"], "value": s["value"]}
            for s in card["stats"]
            if isinstance(s, dict) and "label" in s and "value" in s
        ]
    if card.get("from"):
        body["from"] = card["from"]
    return f"{text.strip()}\n\n{ENVELOPE_FENCE}\n{json.dumps(body)}\n{ENVELOPE_FENCE}"


def _game_wire(text: str, card: dict | None = None) -> str:
    """A family game's post, marked as Jarvis's own.

    Game posts go out under the account of whoever triggered them (the bot has
    no Talk login of its own), so without a mark "✅ Sam got it!" read as
    Sam's message. A card says ``from: jarvis``; plain text rides the same
    ``assistant`` envelope Jarvis's answers use.
    """
    if card:
        return _encode_envelope(text, {**card, "from": "jarvis"})
    return _encode_envelope(text, {"kind": "assistant", "title": "Jarvis"})


GAME_COMMANDS = ("start", "answer", "flip", "stop", "peek")
# "stop the game", "end game", "quit trivia": typed in a room with a game
# running, any player ends it, rather than it being judged as a guess.
_STOP_GAME = re.compile(
    r"^\s*(?:please\s+)?(?:stop|end|quit|cancel|finish)\s+(?:the\s+|this\s+)?"
    r"(?:game|trivia|quiz|memory|bible\s+trivia|draw(?:ing)?(?:\s*(?:&|and)\s*guess)?|story)\s*[.!]*\s*$",
    re.IGNORECASE,
)


def _stop_game(token: str, who: str) -> str | None:
    """End the room's game; the line Jarvis posts, or None when none is running."""
    from services.execution.handlers import family_games as games

    state = games.registry.get(token)
    if state is None:
        return None
    games.registry.drop(token)
    board = ", ".join(f"{p.name} {p.stars} ⭐" for p in state.leaderboard)
    by = f" {who} stopped it." if who else ""
    return f"🛑 Game over.{by}" + (f" Final board: {board}" if board else " Good game.")
GAME_KINDS = ("trivia", "bible", "memory", "draw", "story")


async def _bank_game_stars(user: str, total_stars: int, reason: str) -> None:
    """Record a game's stars in geo's ledger so they outlive the round.

    A geo outage must not break a game that is already being played, so a
    failure here is logged and swallowed; the game itself is unaffected.
    """
    if not user or user == "family" or total_stars <= 0:
        return
    try:
        import aiohttp

        from services.common.http import get_client
        from services.gateway.config import GEO_SVC, INTERNAL_SECRET

        async with get_client() as client, client.post(
            f"{GEO_SVC}/api/geo/stars",
            json={"user_id": user, "stars": 1, "reason": "game", "note": reason[:200], "granted_by": "game"},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as resp:
            if resp.status >= 400:
                log.warning("[talk] star banking rejected for %s: %s", user, resp.status)
    except Exception as exc:  # never break a game over telemetry
        log.warning("[talk] star banking failed for %s: %s", user, exc)


async def _talk_call(token: str, provider: Any, action: str) -> ExecutionResult:
    """Join or leave a Talk call and return the signalling details.

    Nextcloud serves a WebRTC call over its own signalling server, so this is
    the whole transport: no TURN of our own, no second media stack. The
    browser still needs a reachable STUN/TURN server for restrictive networks,
    which is reported back rather than hidden.
    """
    if not token:
        return ExecutionResult(status="FAILURE", message="Conversation token is required.", service=f"talk_{action}")

    verb = "POST" if action == "call_join" else "DELETE"
    ok, data, message = await _talk_request_with_retry(
        provider,
        verb,
        f"/ocs/v2.php/apps/spreed/api/v4/call/{urllib.parse.quote(token)}",
    )
    if not ok:
        return ExecutionResult(
            status="FAILURE",
            message=message or f"Could not {action.replace('call_', '')} the call.",
            service=f"talk_{action}",
        )

    payload = data if isinstance(data, dict) else {}
    call = payload.get("call") if isinstance(payload.get("call"), dict) else payload
    signaling = call.get("signaling") or {}
    return ExecutionResult(
        status="SUCCESS",
        message="In the call." if action == "call_join" else "Left the call.",
        service=f"talk_{action}",
        detail={
            "token": token,
            "call_id": call.get("callId") or call.get("call_id"),
            "call_token": call.get("callToken") or call.get("call_token"),
            "signaling": {
                "url": signaling.get("url"),
                "room_id": signaling.get("roomId") or signaling.get("room_id"),
                "server_version": (call.get("participantType") or call.get("participant_type")),
            } if isinstance(signaling, dict) else {},
            "in_call": action == "call_join",
        },
    )


async def _trivia_roster(provider: Any, token: str) -> tuple[dict[str, str], dict[str, str]]:
    """The players locked into a trivia session at its start.

    Built from the room's participant list so a display name and an actor id
    both resolve to the same person. Bots (including this one) never join;
    late joiners are not in the roster and sit the session out. If the list
    cannot be fetched the game starts open, exactly as before.
    """
    from services.execution.handlers import family_games as games

    ok, data, _message = await _talk_request_with_retry(
        provider,
        "GET",
        f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(token)}/participants",
    )
    if not ok or not isinstance(data, list):
        return {}, {}
    roster: dict[str, str] = {}
    roster_names: dict[str, str] = {}
    for person in data:
        if not isinstance(person, dict):
            continue
        member = _participant_summary(person)
        if (member["actor_type"] or "").strip().lower() == "bots":
            continue
        actor_id = str(member["actor_id"] or "").strip()
        display = str(member["display_name"] or actor_id).strip()
        canonical = games.normalize(actor_id or display)
        if not canonical:
            continue
        for alias in {actor_id, display}:
            alias_key = games.normalize(alias)
            if alias_key:
                roster[alias_key] = canonical
        roster_names[canonical] = display or actor_id or canonical
    return roster, roster_names


async def _run_game_command(req: TalkRequest, provider: Any) -> ExecutionResult:
    """Family games in the room: trivia and memory, no model involved.

    Games are disabled unless FAMILY_GAMES_ENABLED is set, so a deployment that
    does not want a bot answering in chat never accidentally does.
    """
    from services.execution.handlers import family_games as games

    if not games.env_flag("FAMILY_GAMES_ENABLED"):
        return ExecutionResult(
            status="FAILURE",
            message="Family games are not enabled on this deployment.",
            service="talk_game",
        )
    if not req.token:
        return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_game")

    command = (req.game_command or "start").strip().lower()
    if command not in GAME_COMMANDS:
        return ExecutionResult(
            status="FAILURE",
            message=f"game_command must be one of: {', '.join(GAME_COMMANDS)}",
            service="talk_game",
        )

    async def say(text: str, card: dict | None = None) -> None:
        await _post_as_jarvis(provider, req.token, {"message": _game_wire(text, card)})

    if command == "stop":
        who = (getattr(req.user_context, "user", None) or "").strip()
        stopped = _stop_game(req.token, who)
        if stopped is None:
            # Games live in this process's memory, so a restart (a deploy)
            # forgets a game while the room still shows it running: the chat
            # decides "in progress" from its history, which has no "Game over"
            # line. Refusing here left that banner stuck with a Stop button
            # that could never work. Close it in the room instead: the line
            # ends the game for every client, and stopping is idempotent.
            by = f" {who} closed it." if who else ""
            await say(f"🛑 Game over.{by} This game had already ended on Jarvis's side.")
            return ExecutionResult(status="SUCCESS", message="Game closed.", service="talk_game")
        await say(stopped)
        return ExecutionResult(status="SUCCESS", message="Game stopped.", service="talk_game")

    if command == "start":
        kind = (req.game_kind or "trivia").strip().lower()
        if kind not in GAME_KINDS:
            return ExecutionResult(
                status="FAILURE",
                message=f"game_kind must be one of: {', '.join(GAME_KINDS)}",
                service="talk_game",
            )
        detail: dict[str, Any] = {"kind": kind, "token": req.token}
        if kind == "memory":
            state = games.registry.start_memory(req.token)
            await say(games.memory_prompt(state))
        elif kind == "draw":
            # Draw & Guess: the room's participant list locks the players and
            # sets the drawing rotation; whoever started draws first.
            starter = (getattr(req.user_context, "user", None) or "").strip() or "family"
            roster, roster_names = await _trivia_roster(provider, req.token)
            state = games.registry.start_draw(
                req.token, roster=roster, roster_names=roster_names, starter=starter
            )
            await say(games.draw_prompt(state))
            # Return the secret word ONLY in the private HTTP response to the
            # starter (who is the round-1 artist) - never in the room message.
            detail["secret"] = state.secret
            detail["drawer"] = state.roster_names.get(state.drawer) or state.drawer
            detail["round"] = state.round
        elif kind == "story":
            # Choose-your-own-adventure: the room reads one bundled story aloud
            # together; anyone in the roster picks what happens next.
            roster, roster_names = await _trivia_roster(provider, req.token)
            state = games.registry.start_story(req.token, roster=roster, roster_names=roster_names)
            await say(games.story_prompt(state))
        else:
            pool = games.BIBLE_TRIVIA_QUESTIONS if kind == "bible" else games.TRIVIA_QUESTIONS
            roster, roster_names = await _trivia_roster(provider, req.token)
            state = games.registry.start_trivia(
                req.token, questions=pool, roster=roster, roster_names=roster_names
            )
            await say(games.trivia_prompt(state))
        return ExecutionResult(
            status="SUCCESS",
            message=f"Started a {kind} game.",
            service="talk_game",
            detail=detail,
        )

    if command == "peek":
        state = games.registry.get(req.token)
        if state is None or state.kind != "draw" or state.over:
            return ExecutionResult(
                status="FAILURE",
                message="No Draw & Guess round is running here.",
                service="talk_game",
            )
        who = (getattr(req.user_context, "user", None) or "").strip() or "family"
        caller_key = state.canonical(who)
        drawer_name = state.roster_names.get(state.drawer) or state.drawer
        if caller_key != state.drawer and games.normalize(who) != state.drawer:
            return ExecutionResult(
                status="FAILURE",
                message=f"Only {drawer_name} can see the secret word.",
                service="talk_game",
            )
        return ExecutionResult(
            status="SUCCESS",
            message=f"Your word to draw: {state.secret}",
            service="talk_game",
            detail={"secret": state.secret, "round": state.round, "drawer": drawer_name},
        )

    state = games.registry.get(req.token)
    if state is None:
        return ExecutionResult(
            status="FAILURE",
            message="No game is running here. Say 'start a game' first.",
            service="talk_game",
        )

    # The caller's own name, never the one in the request body: `card_detail`
    # is client-supplied, so trusting it let any member bank stars, count an
    # answer, or join a roster as somebody else.
    who = (getattr(req.user_context, "user", None) or "").strip() or "family"
    outcome = await _apply_game_answer(provider, req.token, who, req.message or "", req.game_words)
    if outcome is None:
        return ExecutionResult(
            status="FAILURE",
            message="No game is running here. Say 'start a game' first.",
            service="talk_game",
        )
    if outcome["kind"] == "trivia":
        message = "Answer correct." if outcome["result"]["correct"] else "Not this time."
    elif outcome["kind"] == "story":
        message = "Choice noted." if outcome["result"].get("valid") else "Not a choice."
    elif outcome["kind"] == "draw":
        message = "Guess correct!" if outcome["result"].get("correct") else "Guess noted."
    else:
        message = "Flip processed."
    return ExecutionResult(status="SUCCESS", message=message, service="talk_game", detail=outcome["result"])


async def _apply_game_answer(
    provider: Any,
    token: str,
    who: str,
    text: str,
    game_words: str | None = None,
) -> dict[str, Any] | None:
    """Apply a chat message as an answer to the game running in the room.

    Returns ``{"kind": ..., "result": ...}`` when a game consumed the text,
    or ``None`` when no game is running. Shared by the explicit game action
    and ordinary chat messages, so an answer typed in the app counts whether
    or not the system account is a member of the room.
    """
    judged = _judge_game_answer(token, who, text, game_words)
    if judged is None:
        return None
    outcome, announce = judged
    await announce(provider)
    return outcome


def _judge_game_answer(
    token: str,
    who: str,
    text: str,
    game_words: str | None = None,
) -> tuple[dict[str, Any], Callable[[Any], Awaitable[None]]] | None:
    """Score an answer *now* and return what to announce later.

    Every change to the game happens here, synchronously, so answers count in
    the order they reach the server. Judging after the player's own message
    had been posted let a slower post lose a race it had won: Sam's later
    "Moses" took the round from Alex's earlier one. ``announce`` only talks.
    """
    from services.execution.handlers import family_games as games

    if not text.strip() and not (game_words or "").strip():
        return None
    state = games.registry.get(token)
    if state is None:
        return None

    posts: list[tuple[str, dict | None]] = []
    follow_ups: list[Callable[[], Awaitable[Any]]] = []

    async def announce(provider: Any) -> None:
        async def say(message: str, card: dict | None) -> None:
            await _post_as_jarvis(provider, token, {"message": _game_wire(message, card)})

        outcomes = await asyncio.gather(
            *(say(message, card) for message, card in posts),
            *(follow_up() for follow_up in follow_ups),
            return_exceptions=True,
        )
        for failed in (o for o in outcomes if isinstance(o, BaseException)):
            log.warning("[talk/game] Game follow-up failed in %s: %s", token, failed)

    if state.kind == "trivia":
        result = games.apply_trivia_answer(state, who, text)
        outcome = {"kind": "trivia", "result": result}

        def next_round() -> str:
            # Advance and return what follows the round's verdict in the same
            # message: the next question, or the final board.
            advanced = games.advance_trivia(state)
            if advanced.get("finished"):
                board = ", ".join(f"{name} {stars} ⭐" for name, stars in advanced["leaderboard"])
                return f"🏆 Game over! {board}" if board else "🏆 Game over!"
            return games.trivia_prompt(state)

        if result.get("ignored"):
            # Not in this session's locked roster (a late joiner, or the shared
            # family account): the round carries on without them.
            pass
        elif result.get("late"):
            posts.append((f"⏩ {result['player']}, that was the last question's answer. A new one is up!", None))
        elif result.get("duplicate"):
            posts.append((f"One guess each! Still waiting on the others, {result['player']}.", None))
        elif result["correct"]:
            # Announce the win and the next question in one message; bank the
            # star and record the win alongside.
            question_text = state.question
            from services.execution import activity

            say_msg = f"✅ {result['player']} got it!\n\n{next_round()}"
            posts.append((say_msg, games.game_card(state, "Correct!", f"{result['player']} is on {result['stars']} ⭐")))
            follow_ups.append(lambda: _bank_game_stars(who, result["stars"], f"Trivia: {question_text}"))
            # Under the account that answered, like the stars: the display
            # name opened a second, split profile ("Alex" vs "alex").
            follow_ups.append(
                lambda: activity.record(who, "game", item=question_text, action="win", detail={"player": result["player"]})
            )
        elif result.get("round_complete") in ("all_wrong", "timeout"):
            # Read the answer before advancing: the next draw replaces it, and
            # the last question leaves no answers at all.
            answer = state.answers[0] if state.answers else ""
            reveal = f"The answer was {answer}." if answer else "Nobody got that one."
            posts.append((f"{reveal}\n\n{next_round()}", None))
        # A lone wrong answer stays quiet: the round keeps its secret.
        return outcome, announce

    if state.kind == "draw":
        result = games.apply_draw_guess(state, who, text)
        outcome = {"kind": "draw", "result": result}

        def next_round() -> str:
            # The round already advanced inside apply_draw_guess; this only
            # renders what follows the verdict: the next drawer's prompt, or
            # the final board.
            if result.get("finished"):
                board = ", ".join(f"{name} {stars} ⭐" for name, stars in result["leaderboard"])
                return f"🏆 Game over! {board}" if board else "🏆 Game over!"
            return games.draw_prompt(state)

        if result.get("ignored"):
            # The artist guessing their own word, or someone outside the
            # roster: the round carries on without them.
            pass
        elif result["correct"]:
            # Announce the win and the next round in one message; bank the
            # guesser's star and record the win alongside.
            from services.execution import activity

            say_msg = (
                f"✅ {result['player']} guessed it! It was {result['secret']}.\n"
                f"{result['drawer']} was drawing.\n\n{next_round()}"
            )
            posts.append((say_msg, games.game_card(state, "Guessed it!", f"{result['player']} is on {result['stars']} ⭐")))
            follow_ups.append(lambda: _bank_game_stars(who, 1, f"Draw & Guess: {result['secret']}"))
            drawer_key = str(result.get("drawer_key") or "").strip()
            if drawer_key and drawer_key not in ("anon", "family") and drawer_key.lower() != who.strip().lower():
                follow_ups.append(
                    lambda dk=drawer_key, sec=result["secret"]: _bank_game_stars(
                        dk, 1, f"Draw & Guess (artist): {sec}"
                    )
                )
            follow_ups.append(
                lambda: activity.record(
                    who,
                    "game",
                    item=result["secret"],
                    action="win",
                    detail={"player": result["player"], "drawer": result["drawer"]},
                )
            )
        elif result.get("round_complete") == "timeout":
            posts.append((f"⏰ Time! The word was {result['secret']}.\n\n{next_round()}", None))
        elif result.get("hint"):
            # Wrong guesses stay quiet, but a newly unlocked letter is worth
            # posting: it is the room's only feedback while the artist draws.
            posts.append((f"💡 Hint: {result['mask']}", None))
        if result.get("finished"):
            games.registry.drop(token)
        # A wrong guess with no new hint stays quiet, like a wrong trivia answer.
        return outcome, announce

    if state.kind == "story":
        from services.execution import activity

        result = games.apply_story_choice(state, who, text)
        outcome = {"kind": "story", "result": result}
        if result.get("ignored") or not result.get("valid"):
            # Not in the roster, the story is over, or the reply picks nothing:
            # the story waits quietly, exactly like a wrong trivia answer.
            pass
        elif result.get("ending"):
            # The last passage: post the ending, bank the chooser's star, and
            # close the game so the room's "in progress" banner clears.
            board = ", ".join(f"{name} {stars} ⭐" for name, stars in result["leaderboard"])
            say_msg = f"📖 The End! {result['passage']}"
            say_msg += f"\n\n🏆 Game over! {board}" if board else "\n\n🏆 Game over!"
            posts.append((say_msg, games.game_card(state, "The End", f"{result['player']} carried the story to its end")))

            follow_ups.append(lambda: _bank_game_stars(who, 1, f"Story: {result['title']}"))
            follow_ups.append(
                lambda: activity.record(
                    who,
                    "game",
                    item=result["title"],
                    action="win",
                    detail={"player": result["player"], "ending": True},
                )
            )
            games.registry.drop(token)
        else:
            # The story moved on: post the next passage and bank the chooser's
            # star, the way trivia banks a correct answer.
            posts.append((games.story_prompt(state), None))
            follow_ups.append(lambda: _bank_game_stars(who, 1, f"Story: {result['title']}"))
            follow_ups.append(
                lambda: activity.record(
                    who,
                    "game",
                    item=result["title"],
                    action="win",
                    detail={"player": result["player"]},
                )
            )
        return outcome, announce

    words = [w for w in (game_words or text).split() if w][:2]
    result = games.apply_memory_flip(state, who, words)
    card = games.game_card(
        state,
        "Pair found!" if result["matched"] else "Not a pair",
        f"{result['message']} {who} has {result['stars']} ⭐",
    )
    if state.over:
        board = ", ".join(f"{p.name} {p.stars} ⭐" for p in state.leaderboard)
        posts.append((f"{result['message']}\n\n🏆 All pairs found! {board}", card))
    else:
        posts.append((result["message"], card))
    return {"kind": "memory", "result": result}, announce


MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024


async def _share_into_room(
    provider: Any,
    token: str,
    data: bytes,
    *,
    mime_type: str,
    file_name: str,
    metadata: dict[str, Any],
    service: str,
    sent: str,
) -> ExecutionResult:
    """Upload ``data`` to the caller's Talk folder and share it into the room.

    This is how Talk itself posts a voice note, a photo or a file: the bytes
    live in the sender's Nextcloud and the room gets a share of them.
    """
    if isinstance(provider, family_chat.OwnChat):
        ok, shared, message = await provider.share_file(token, file_name, data, mime_type, str(metadata.get("caption") or ""))
        return ExecutionResult(
            status="SUCCESS" if ok else "FAILURE", message=sent if ok else message, service=service, detail=shared if ok else None,
        )
    safe_name = provider.sanitize_filename(file_name, f"attachment-{uuid4().hex[:8]}")
    remote_path = f"{TALK_UPLOAD_DIR}/{uuid4().hex[:6]}-{safe_name}"
    await provider.ensure_directory(TALK_UPLOAD_DIR)
    if not await provider.upload_file(remote_path, data, mime_type):
        return ExecutionResult(status="FAILURE", message="Failed to upload the file to Nextcloud.", service=service)
    share_data = {"shareType": "10", "shareWith": token, "path": f"/{remote_path}", "referenceId": uuid4().hex}
    if metadata:
        share_data["talkMetaData"] = json.dumps(metadata)
    ok, result, message = await _talk_request_with_retry(
        provider, "POST", "/ocs/v2.php/apps/files_sharing/api/v1/shares", data=share_data
    )
    if not ok:
        return ExecutionResult(status="FAILURE", message=message or "Failed to share the file into the chat.", service=service)
    return ExecutionResult(status="SUCCESS", message=sent, service=service, detail={"share": result, "path": f"/{remote_path}"})


async def fetch_talk_file(req: Any) -> tuple[int, str, bytes]:
    """The bytes of a file shared in a chat, as the requesting user sees it.

    ``path`` is where the share sits in that user's own files (Talk sends it
    with every file message); ``preview`` asks Nextcloud for a thumbnail
    instead, which also works for files with no path.
    """
    provider = await family_chat.own_chat(req.user_context) or resolve_personal_data_provider(req.user_context)
    if not provider:
        return 403, "text/plain", missing_account_message(req.user_context).encode()
    if req.preview:
        if not req.file_id:
            return 400, "text/plain", b"file_id is required for a preview"
        return await provider.preview(int(req.file_id), int(req.size or 640))
    path = (req.path or "").strip().lstrip("/")
    if not path or ".." in path.split("/"):
        return 400, "text/plain", b"A file path inside your Nextcloud is required"
    return await provider.download_file(path)


def _normalized_name(value: str) -> str:
    return " ".join(value.lower().split())


async def _autocomplete_people(provider: Any, search: str) -> tuple[list[tuple[str, str]] | None, str]:
    """Nextcloud users matching ``search``; ``None`` means the lookup failed."""
    ok, data, message = await _talk_request_with_retry(
        provider, "GET", "/ocs/v2.php/core/autocomplete/get",
        params={"search": search, "itemType": "call", "itemId": "new", "shareTypes[]": "0", "limit": "20"},
    )
    if not ok:
        return None, message or "Could not look up who that is."
    people: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in data or []:
        if not isinstance(item, dict) or not item.get("id") or item.get("source") not in (None, "users"):
            continue
        user_id = str(item["id"])
        if user_id in seen:
            continue
        seen.add(user_id)
        people.append((user_id, str(item.get("label") or user_id)))
    return people, ""


def _fuzzy_person_match(want: str, people: list[tuple[str, str]]) -> tuple[tuple[str, str] | None, bool]:
    """The unique closest person, or ``(None, True)`` when the best match is tied."""
    scored: list[tuple[float, tuple[str, str]]] = []
    for person in people:
        variants: list[str] = []
        for value in (person[0], person[1], person[1].split()[0] if person[1].split() else ""):
            variant = _normalized_name(value)
            if variant and variant not in variants:
                variants.append(variant)
        if not variants:
            continue
        close = difflib.get_close_matches(want, variants, n=len(variants), cutoff=0.75)
        if not close:
            continue
        score = max(difflib.SequenceMatcher(None, want, variant).ratio() for variant in close)
        scored.append((score, person))
    if not scored:
        return None, False
    best = max(score for score, _person in scored)
    winners = [person for score, person in scored if score == best]
    return (winners[0], False) if len(winners) == 1 else (None, True)


async def _direct_chat_with(provider: Any, person: str) -> tuple[str | None, str | None, str]:
    """The one-to-one conversation with a family member named as said ("Sam", "sam"); opened if new.

    Returns ``(token, their display name, error)``. The name is looked up among
    the Nextcloud users the caller can message: an exact id or display name, or
    a first name only one of them has.
    """
    spoken = " ".join(person.split())
    want = _normalized_name(person)
    people, why = await _autocomplete_people(provider, person)
    if people is None:
        return None, None, why

    exact = [p for p in people if want in (_normalized_name(p[0]), _normalized_name(p[1]))]
    first = [p for p in people if _normalized_name(p[1]).split()[:1] == [want]]
    substring = [p for p in people if want and (want in _normalized_name(p[0]) or want in _normalized_name(p[1]))]
    match = exact[:1] or (first if len(first) == 1 else []) or (substring if len(substring) == 1 else []) or (people if len(people) == 1 else [])

    if not match:
        # Whisper often adds or drops a letter ("Michelle" for "Michele"). A
        # shorter autocomplete search can reveal the intended account when the
        # full spoken name did not.
        candidates = list(people)
        seen = {user_id for user_id, _label in candidates}
        if not candidates:
            fallback_found = False
            for length in (3, 2):
                if len(spoken) <= length:
                    continue
                found, _error = await _autocomplete_people(provider, spoken[:length])
                if found:
                    fallback_found = True
                for candidate in found or []:
                    if candidate[0] not in seen:
                        seen.add(candidate[0])
                        candidates.append(candidate)
                if fallback_found:
                    break
            if not fallback_found:
                found, _error = await _autocomplete_people(provider, "")
                for candidate in found or []:
                    if candidate[0] not in seen:
                        seen.add(candidate[0])
                        candidates.append(candidate)

        fuzzy_match, tied = _fuzzy_person_match(want, candidates)
        if tied:
            names = ", ".join(label for _id, label in candidates[:5])
            return None, None, f"Several people match {person!r}: {names}. Which one?"
        if fuzzy_match:
            match = [fuzzy_match]

    if not match:
        names = ", ".join(label for _id, label in people[:5])
        return None, None, (f"Several people match {person!r}: {names}. Which one?" if people
                            else f"No one called {person!r} can be messaged.")
    user_id, display = match[0]
    ok, data, message = await _talk_request_with_retry(
        provider, "POST", "/ocs/v2.php/apps/spreed/api/v4/room", data={"roomType": "1", "invite": user_id},
    )
    token = data.get("token") if ok and isinstance(data, dict) else None
    if not token:
        return None, None, message or f"Could not open a chat with {display}."
    return str(token), display, ""


def _room_name_key(value: str) -> str:
    """A comparable room name, without a spoken ``chat``/``group``/``room`` suffix."""
    text = " ".join(value.lower().split())
    suffixes = (" chat", " group", " room")
    while text:
        for suffix in suffixes:
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip()
                break
        else:
            break
    return text


async def _room_by_name(provider: Any, room_name: str) -> tuple[str | None, str | None, str]:
    """Find a group conversation by its spoken name and return its token."""
    want = _room_name_key(room_name)
    if not want:
        return None, None, "A room name is required."
    ok, data, message = await _talk_request_with_retry(
        provider, "GET", "/ocs/v2.php/apps/spreed/api/v4/room", params={"includeStatus": "true"},
    )
    if not ok:
        return None, None, message or "Could not load conversations."

    rooms: list[tuple[str, str, str]] = []
    for room in data or []:
        if not isinstance(room, dict) or not room.get("token"):
            continue
        moved = room.get("isMoved")
        if moved is True or str(moved).strip().lower() in {"true", "1"}:
            continue
        if str(room.get("type", "")) == "1" or room.get("isPrivate") is True:
            continue
        display = str(room.get("displayName") or room.get("name") or room["token"])
        key = _room_name_key(display)
        if key:
            rooms.append((str(room["token"]), display, key))

    exact = [room for room in rooms if room[2] == want]
    if exact:
        return exact[0][0], exact[0][1], ""
    want_tokens = want.split()
    substring = [room for room in rooms if want in room[2] or room[2] in want_tokens]
    if len(substring) == 1:
        return substring[0][0], substring[0][1], ""
    if len(substring) > 1:
        names = ", ".join(room[1] for room in substring[:5])
        return None, None, f"Several conversations match {room_name!r}: {names}. Which one?"

    scored: list[tuple[float, tuple[str, str, str]]] = []
    for room in rooms:
        close = difflib.get_close_matches(want, [room[2]], n=1, cutoff=0.78)
        if close:
            scored.append((difflib.SequenceMatcher(None, want, close[0]).ratio(), room))
    if scored:
        best = max(score for score, _room in scored)
        winners = [room for score, room in scored if score == best]
        if len(winners) == 1:
            return winners[0][0], winners[0][1], ""
        names = ", ".join(room[1] for room in winners[:5])
        return None, None, f"Several conversations match {room_name!r}: {names}. Which one?"
    return None, None, f"No conversation called {room_name!r} could be found."


def _voice_satellite_label(satellite: str | None) -> str:
    """A readable room label for the Echo that heard a shared voice message."""
    name = (satellite or "").strip()
    if name.startswith("assist_satellite."):
        name = name[len("assist_satellite."):]
    name = name.replace("_", " ").strip()
    return name.title() or "Home speaker"


async def handle_talk(req: TalkRequest) -> ExecutionResult:
    # Our own chat service answers in Talk's shape (setting family_chat_backend); everything below works with either.
    own = None if req.nextcloud_talk else await family_chat.own_chat(req.user_context)
    provider = own or resolve_personal_data_provider(req.user_context)
    used_bot_fallback = own is not None and own.is_jarvis
    if provider is None:
        if req.user_context.user == "household" or req.user_context.via == "assistant":
            provider = _jarvis_bot()
            used_bot_fallback = provider is not None
        if provider is None:
            return ExecutionResult(status="FAILURE", message=missing_account_message(req.user_context), service="talk")

    action = req.action
    log.info("[talk] action=%s user=%s token=%s target=%s", action, req.user_context.user, req.token, req.target_user)

    try:
        if action == "list":
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                "/ocs/v2.php/apps/spreed/api/v4/room",
                params={"includeStatus": "true"},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to load conversations.", service="talk_list")
            conversations = [_conversation_summary(item) for item in (data or [])]
            return ExecutionResult(
                status="SUCCESS",
                message=f"Loaded {len(conversations)} conversation(s).",
                service="talk_list",
                detail={"conversations": conversations},
            )

        if action == "open":
            if req.token:
                ok, data, message = await _talk_request_with_retry(
                    provider,
                    "GET",
                    f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(req.token)}",
                )
            elif req.target_user:
                ok, data, message = await _talk_request_with_retry(
                    provider,
                    "POST",
                    "/ocs/v2.php/apps/spreed/api/v4/room",
                    data={"roomType": "1", "invite": req.target_user},
                )
            else:
                return ExecutionResult(status="FAILURE", message="A conversation token or target user is required.", service="talk_open")
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to open conversation.", service="talk_open")
            return ExecutionResult(
                status="SUCCESS",
                message=f"Opened conversation {_conversation_summary(data).get('display_name')}.",
                service="talk_open",
                detail={"conversation": _conversation_summary(data)},
            )

        if action in ("call_join", "call_leave"):
            return await _talk_call(req.token, provider, action)

        if action == "game":
            return await _run_game_command(req, provider)

        if action == "post_card":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_post_card")
            kind = (req.card_kind or "").strip()
            title = (req.card_title or "").strip()
            if kind not in CARD_KINDS:
                return ExecutionResult(
                    status="FAILURE",
                    message=f"card_kind must be one of: {', '.join(CARD_KINDS)}",
                    service="talk_post_card",
                )
            if not title:
                return ExecutionResult(status="FAILURE", message="card_title is required.", service="talk_post_card")
            card = {
                "kind": kind,
                "title": title[:120],
                "detail": (req.card_detail or "").strip()[:200] or None,
                "stars": req.card_stars,
                "stats": req.card_stats or None,
            }
            wire = _encode_envelope(req.message or title, card)
            ok, _data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}",
                data={"message": wire},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to post the card.", service="talk_post_card")
            return ExecutionResult(
                status="SUCCESS",
                message=f"Posted a {kind} card.",
                service="talk_post_card",
                detail={"card": card},
            )

        if action == "mark_read":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_mark_read")
            # Nextcloud marks a room read by pointing the caller's read marker
            # at "now"; unread counts then clear everywhere the user reads.
            ok, _data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}/read",
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to mark the conversation as read.", service="talk_mark_read")
            return ExecutionResult(
                status="SUCCESS",
                message="Marked as read.",
                service="talk_mark_read",
                detail={"token": req.token, "unread_messages": 0},
            )

        if action == "messages":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_messages")
            params = {"lookIntoFuture": "0", "limit": str(req.limit)}
            if req.export:
                # A page of history for an export (the private chat's move off Talk): older than the
                # lowest id already read, and reading it must not mark anything read or clear a notification.
                params.update({"setReadMarker": "0", "markNotificationsAsRead": "0", "includeLastKnown": "0"})
                if req.last_known_id:
                    params["lastKnownMessageId"] = str(req.last_known_id)
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}",
                params=params,
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to load messages.", service="talk_messages")
            detail: dict[str, Any] = _feed(data)
            messages = detail["messages"]
            raw = [item for item in (data or []) if isinstance(item, dict)]
            # Whether Talk has older messages than this page. Counted on the raw page, before the
            # hidden updates (reactions) are taken out: a full page of which some were reactions
            # still means there is more, and the app cannot tell that from the visible count.
            detail["has_more"] = len(raw) >= req.limit
            if req.export:
                detail.update({"export": True, "raw": raw})
            return ExecutionResult(
                status="SUCCESS",
                message=f"Loaded {len(messages)} message(s).",
                service="talk_messages",
                detail=detail,
            )

        if action == "wait":
            # Talk's long poll: Nextcloud holds the request until a message
            # newer than `last_known_id` exists (or `wait_s` passes), so a new
            # question reaches every phone the moment it is posted.
            if not req.token or not req.last_known_id:
                return ExecutionResult(status="FAILURE", message="Conversation token and last_known_id are required.", service="talk_wait")
            # No retries: a long poll that fails is simply asked again by the
            # app, and retrying a 25 s hold would outlast the gateway's wait.
            ok, data, message = await provider.request(
                "GET",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}",
                params={
                    "lookIntoFuture": "1",
                    "lastKnownMessageId": str(req.last_known_id),
                    "timeout": str(req.wait_s),
                    "limit": "100",
                },
                timeout=req.wait_s + 15,
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to wait for messages.", service="talk_wait")
            feed = _feed(data)
            return ExecutionResult(
                status="SUCCESS",
                message=f"{len(feed['messages'])} new message(s).",
                service="talk_wait",
                detail=feed,
            )

        if action == "reactions":
            if not req.token or req.message_id is None:
                return ExecutionResult(status="FAILURE", message="Conversation token and message_id are required.", service="talk_reactions")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                f"/ocs/v2.php/apps/spreed/api/v1/reaction/{urllib.parse.quote(req.token)}/{int(req.message_id)}",
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to load reactions.", service="talk_reactions")
            return ExecutionResult(
                status="SUCCESS",
                message="Reactions loaded.",
                service="talk_reactions",
                detail=_reaction_detail(data, getattr(provider, "username", None)),
            )

        if action == "react":
            if not req.token or req.message_id is None or not req.reaction:
                return ExecutionResult(status="FAILURE", message="Conversation token, message_id and reaction are required.", service="talk_react")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v1/reaction/{urllib.parse.quote(req.token)}/{int(req.message_id)}",
                data={"reaction": req.reaction},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to react.", service="talk_react")
            return ExecutionResult(
                status="SUCCESS",
                message="Reaction sent.",
                service="talk_react",
                detail=_reaction_detail(data, getattr(provider, "username", None)),
            )

        if action == "unreact":
            if not req.token or req.message_id is None or not req.reaction:
                return ExecutionResult(status="FAILURE", message="Conversation token, message_id and reaction are required.", service="talk_unreact")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "DELETE",
                f"/ocs/v2.php/apps/spreed/api/v1/reaction/{urllib.parse.quote(req.token)}/{int(req.message_id)}",
                params={"reaction": req.reaction},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to remove the reaction.", service="talk_unreact")
            return ExecutionResult(
                status="SUCCESS",
                message="Reaction removed.",
                service="talk_unreact",
                detail=_reaction_detail(data, getattr(provider, "username", None)),
            )

        if action == "polls":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_polls")
            # Talk has no "list a conversation's polls" call: a poll is a chat
            # message carrying a talk-poll object, and each poll is fetched by
            # its id. So find the poll ids in the recent history, newest first.
            room = urllib.parse.quote(req.token)
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{room}",
                params={"lookIntoFuture": "0", "limit": "200"},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to load polls.", service="talk_polls")
            poll_ids: list[int] = []
            for item in data or []:
                for param in (item.get("messageParameters") or {}).values() if isinstance(item, dict) else []:
                    if isinstance(param, dict) and param.get("type") == "talk-poll":
                        try:
                            pid = int(param.get("id"))
                        except (TypeError, ValueError):
                            continue
                        if pid not in poll_ids:
                            poll_ids.append(pid)
            polls = []
            for pid in poll_ids[:MAX_POLLS]:
                got, poll, _why = await _talk_request_with_retry(provider, "GET", f"/ocs/v2.php/apps/spreed/api/v1/poll/{room}/{pid}")
                if got and isinstance(poll, dict) and poll.get("status") == 0:
                    polls.append(_poll_summary(poll))
            return ExecutionResult(
                status="SUCCESS",
                message=f"{len(polls)} open poll(s).",
                service="talk_polls",
                detail={"polls": polls},
            )

        if action == "create_poll":
            if not req.token or not req.question or not req.options:
                return ExecutionResult(status="FAILURE", message="Conversation token, question and options are required.", service="talk_create_poll")
            options = [opt for opt in req.options if opt and opt.strip()][:4]
            if len(options) < 2:
                return ExecutionResult(status="FAILURE", message="A poll needs at least two options.", service="talk_create_poll")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v1/poll/{urllib.parse.quote(req.token)}",
                data={"question": req.question.strip(), "options": options, "resultMode": 0, "maxVotes": 1},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to create poll.", service="talk_create_poll")
            return ExecutionResult(
                status="SUCCESS",
                message="Poll created.",
                service="talk_create_poll",
                detail={"poll": _poll_summary(data) if isinstance(data, dict) else {}},
            )

        if action == "vote_poll":
            if not req.token or req.poll_id is None or req.option_id is None:
                return ExecutionResult(status="FAILURE", message="Conversation token, poll_id and option_id are required.", service="talk_vote_poll")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v1/poll/{urllib.parse.quote(req.token)}/{int(req.poll_id)}",
                data={"optionIds": [int(req.option_id)]},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to vote.", service="talk_vote_poll")
            return ExecutionResult(
                status="SUCCESS",
                message="Vote recorded.",
                service="talk_vote_poll",
                detail={"poll": _poll_summary(data) if isinstance(data, dict) else {}},
            )

        token = None
        sent_to = None
        sent_room = False
        if action == "send" and not req.token and req.message:
            target_room = (req.target_room or "").strip()
            if target_room:
                token, sent_to, why = await _room_by_name(provider, target_room)
                sent_room = token is not None
                if not token:
                    return ExecutionResult(status="FAILURE", message=why, service="talk_send")
            elif req.target_user:
                # "Send <person> a message": their one-to-one chat, from the person asking.
                token, sent_to, why = await _direct_chat_with(provider, req.target_user)
                if not token:
                    # The planner may put a group name in target_user ("family chat").
                    target_name = _normalized_name(req.target_user)
                    looks_like_room = _room_name_key(req.target_user) != target_name
                    if str(why or "").startswith("No one called ") or looks_like_room:
                        room_token, room_name, _room_why = await _room_by_name(provider, req.target_user)
                        if room_token:
                            token, sent_to = room_token, room_name
                            sent_room = True
                if not token:
                    return ExecutionResult(status="FAILURE", message=why, service="talk_send")
            if token:
                req = req.model_copy(update={"token": token})

        if action == "send":
            if not req.token or not req.message:
                return ExecutionResult(status="FAILURE", message="Conversation token and message are required.", service="talk_send")
            text = (req.message or "").strip()
            outgoing_message = req.message
            if (
                (req.user_context.user == "household" or used_bot_fallback)
                and req.message
                and not req.message.startswith("[From ")
            ):
                label = _voice_satellite_label(req.user_context.voice_satellite)
                outgoing_message = f"[From {label}] {req.message}"
            # A private chat's encrypted message is passed through untouched:
            # never a game answer, a stop word or a question for Jarvis.
            sealed = is_sealed(text)
            stop_line = _stop_game(req.token, req.user_context.user) if not sealed and _STOP_GAME.match(text) else None
            # A short message can be an answer to a family game running here.
            # It is judged on arrival, before the post below, so the first
            # answer to reach the server is the one that counts.
            judged = (
                _judge_game_answer(req.token, req.user_context.user, text)
                if not sealed and stop_line is None and text and len(text) <= 120 and not text.startswith("/") and not validate_jarvis_mention(req.message)
                else None
            )
            ok, data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}",
                data={"message": outgoing_message, **({"replyTo": str(req.reply_to)} if req.reply_to else {})},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Failed to send message.", service="talk_send")

            # Check for @Jarvis mention and run background task
            if not sealed and validate_jarvis_mention(req.message):
                query = req.message.lstrip()[len("@Jarvis"):].strip()
                question_id = data.get("id") if isinstance(data, dict) else None
                await _claim_jarvis_question(req.token, question_id)
                # Keep a reference: an unreferenced task can be garbage-collected
                # mid-answer, and Jarvis would silently never reply.
                task = asyncio.create_task(run_jarvis_orchestration(query, req.token, req.user_context, reply_to=question_id))
                _JARVIS_TASKS.add(task)
                task.add_done_callback(_JARVIS_TASKS.discard)
            elif stop_line is not None:
                task = asyncio.create_task(_post_as_jarvis(provider, req.token, {"message": _game_wire(stop_line)}))
                _GAME_TASKS.add(task)
                task.add_done_callback(_game_task_done)
            elif judged is not None:
                # The verdict is already in; the bot's reply follows the
                # player's own message, without holding up their send.
                task = asyncio.create_task(judged[1](provider))
                _GAME_TASKS.add(task)
                task.add_done_callback(_game_task_done)

            return ExecutionResult(
                status="SUCCESS",
                message=(
                    f"Sent the message to {sent_to}."
                    if sent_room and sent_to
                    else f"Sent {sent_to} the message in your chat with them." if sent_to else "Chat message sent."
                ),
                service="talk_send",
                detail={"message_record": _message_summary(data)},
            )

        if action == "send_voice":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_send_voice")

            audio_bytes = b""
            if req.text_to_voice:
                log.info(f"[talk] Generating TTS for: {req.text_to_voice}")
                try:
                    audio_bytes = await text_to_speech(req.text_to_voice)
                    req.mime_type = "audio/mpeg"
                    if not req.file_name:
                        req.file_name = f"tts-{uuid4().hex[:8]}.mp3"
                except Exception as e:
                    return ExecutionResult(status="FAILURE", message=f"TTS Generation failed: {e}", service="talk_send_voice")
            elif req.audio_base64:
                audio_bytes = _decode_audio(req.audio_base64)
            else:
                return ExecutionResult(status="FAILURE", message="Either text_to_voice or audio_base64 is required.", service="talk_send_voice")

            if not audio_bytes:
                return ExecutionResult(status="FAILURE", message="Failed to generate or decode audio.", service="talk_send_voice")

            extension = ".mp3" if (req.mime_type or "").endswith("mpeg") else (".m4a" if (req.mime_type or "").endswith("mp4") else ".webm")
            return await _share_into_room(
                provider,
                req.token,
                audio_bytes,
                mime_type=req.mime_type or "audio/webm",
                file_name=req.file_name or f"voice-{uuid4().hex}{extension}",
                metadata={"messageType": "voice-message", **({"caption": req.caption} if req.caption else {})},
                service="talk_send_voice",
                sent="Voice message sent." if own is not None else "Voice message sent to Nextcloud Talk.",
            )

        if action == "send_file":
            if not req.token or not req.file_base64:
                return ExecutionResult(status="FAILURE", message="Conversation token and file_base64 are required.", service="talk_send_file")
            try:
                file_bytes = base64.b64decode(req.file_base64, validate=True)
            except (binascii.Error, ValueError):
                return ExecutionResult(status="FAILURE", message="The attachment is not valid base64.", service="talk_send_file")
            if not file_bytes:
                return ExecutionResult(status="FAILURE", message="The attachment is empty.", service="talk_send_file")
            if len(file_bytes) > MAX_ATTACHMENT_BYTES:
                return ExecutionResult(
                    status="FAILURE",
                    message=f"Attachments are limited to {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB.",
                    service="talk_send_file",
                )
            return await _share_into_room(
                provider,
                req.token,
                file_bytes,
                mime_type=req.mime_type or "application/octet-stream",
                file_name=req.file_name or f"attachment-{uuid4().hex[:8]}",
                metadata={"caption": req.caption} if req.caption else {},
                service="talk_send_file",
                sent="File sent." if own is not None else "File shared to Nextcloud Talk.",
            )

        if action == "edit_message":
            if not req.token or req.message_id is None or not req.message:
                return ExecutionResult(status="FAILURE", message="Conversation token, message_id and message are required.", service="talk_edit")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "PUT",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}/{int(req.message_id)}",
                data={"message": req.message},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not edit the message.", service="talk_edit")
            return ExecutionResult(status="SUCCESS", message="Message edited.", service="talk_edit", detail={"message_record": _message_summary(data or {})})

        if action == "message":
            # One message as Talk records it (who sent it), for a check made on the server.
            if not req.token or req.message_id is None:
                return ExecutionResult(status="FAILURE", message="Conversation token and message_id are required.", service="talk_message")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}/{int(req.message_id)}/context",
                params={"limit": "1"},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not read the message.", service="talk_message")
            found = next(
                (item for item in (data or []) if isinstance(item, dict) and item.get("id") == int(req.message_id)),
                None,
            )
            if found is None:
                return ExecutionResult(status="FAILURE", message="No such message.", service="talk_message")
            return ExecutionResult(status="SUCCESS", message="Message loaded.", service="talk_message", detail={"message_record": _message_summary(found)})

        if action == "delete_message":
            if not req.token or req.message_id is None:
                return ExecutionResult(status="FAILURE", message="Conversation token and message_id are required.", service="talk_delete")
            ok, _data, message = await _talk_request_with_retry(
                provider,
                "DELETE",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}/{int(req.message_id)}",
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not delete the message.", service="talk_delete")
            return ExecutionResult(status="SUCCESS", message="Message deleted.", service="talk_delete")

        if action == "people":
            # Nextcloud users to start a chat with or add to one.
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                "/ocs/v2.php/core/autocomplete/get",
                params={"search": req.search or "", "itemType": "call", "itemId": req.token or "new", "shareTypes[]": "0", "limit": "20"},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not search people.", service="talk_people")
            people = [
                {"id": item.get("id"), "label": item.get("label") or item.get("id")}
                for item in (data or [])
                if isinstance(item, dict) and item.get("source") in (None, "users")
            ]
            return ExecutionResult(status="SUCCESS", message=f"{len(people)} match(es).", service="talk_people", detail={"people": people})

        if action == "create_group":
            name = (req.message or "").strip()
            invite = [p for p in (req.participants or []) if p]
            if not name:
                return ExecutionResult(status="FAILURE", message="A group needs a name.", service="talk_create")
            if not invite:
                return ExecutionResult(status="FAILURE", message="Add at least one person to the group.", service="talk_create")
            ok, data, message = await _talk_request_with_retry(
                provider, "POST", "/ocs/v2.php/apps/spreed/api/v4/room",
                # Our own chat wants to know at once who is in it: a child's group needs a parent.
                data={"roomType": "2", "roomName": name[:200], **({"participants": invite} if own is not None else {})},
            )
            if not ok or not isinstance(data, dict):
                return ExecutionResult(status="FAILURE", message=message or "Could not create the group.", service="talk_create")
            token = data.get("token")
            missed = []
            for person in invite if own is None else []:
                added, _d, why = await _talk_request_with_retry(
                    provider,
                    "POST",
                    f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(token)}/participants",
                    data={"newParticipant": person, "source": "users"},
                )
                if not added:
                    missed.append(f"{person} ({why or 'refused'})")
            return ExecutionResult(
                status="SUCCESS",
                message=f"Created {name}." + (f" Could not add: {', '.join(missed)}." if missed else ""),
                service="talk_create",
                detail={"conversation": _conversation_summary(data), "not_added": missed},
            )

        if action == "delete_conversation":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_delete")
            room = f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(req.token)}"
            ok, _data, message = await _talk_request_with_retry(provider, "DELETE", room)
            if ok:
                return ExecutionResult(status="SUCCESS", message="Conversation deleted.", service="talk_delete", detail={"deleted": True})
            if req.delete_only:
                return ExecutionResult(status="FAILURE", message=message or "Could not delete the conversation.", service="talk_delete")
            # Only owners and moderators may delete; anyone else leaves, which
            # removes it from their list and leaves it for everyone else.
            left, _d, why = await _talk_request_with_retry(provider, "DELETE", f"{room}/participants/self")
            if left:
                return ExecutionResult(status="SUCCESS", message="You left the conversation.", service="talk_delete", detail={"deleted": False, "left": True})
            return ExecutionResult(status="FAILURE", message=why or message or "Could not delete the conversation.", service="talk_delete")

        if action == "participants":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_participants")
            ok, data, message = await _talk_request_with_retry(
                provider, "GET", f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(req.token)}/participants"
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not load members.", service="talk_participants")
            members = [_participant_summary(p) for p in (data or []) if isinstance(p, dict)]
            return ExecutionResult(status="SUCCESS", message=f"{len(members)} member(s).", service="talk_participants", detail={"participants": members})

        if action == "add_participant":
            if not req.token or not req.target_user:
                return ExecutionResult(status="FAILURE", message="A conversation and a person are required.", service="talk_add")
            ok, _data, message = await _talk_request_with_retry(
                provider,
                "POST",
                f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(req.token)}/participants",
                data={"newParticipant": req.target_user, "source": "users"},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or f"Could not add {req.target_user}.", service="talk_add")
            return ExecutionResult(status="SUCCESS", message=f"Added {req.target_user}.", service="talk_add")

        if action == "remove_participant":
            if not req.token or req.attendee_id is None:
                return ExecutionResult(status="FAILURE", message="A conversation and a member are required.", service="talk_remove")
            ok, _data, message = await _talk_request_with_retry(
                provider,
                "DELETE",
                f"/ocs/v2.php/apps/spreed/api/v4/room/{urllib.parse.quote(req.token)}/attendees",
                params={"attendeeId": str(req.attendee_id)},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not remove that member.", service="talk_remove")
            return ExecutionResult(status="SUCCESS", message="Member removed.", service="talk_remove")

        if action == "mentions":
            if not req.token:
                return ExecutionResult(status="FAILURE", message="Conversation token is required.", service="talk_mentions")
            ok, data, message = await _talk_request_with_retry(
                provider,
                "GET",
                f"/ocs/v2.php/apps/spreed/api/v1/chat/{urllib.parse.quote(req.token)}/mentions",
                params={"search": req.search or "", "limit": "10"},
            )
            if not ok:
                return ExecutionResult(status="FAILURE", message=message or "Could not load mentions.", service="talk_mentions")
            people = [
                {"id": item.get("id"), "label": item.get("label"), "source": item.get("source"), "mention_id": item.get("mentionId") or item.get("id")}
                for item in (data or [])
                if isinstance(item, dict)
            ]
            return ExecutionResult(status="SUCCESS", message=f"{len(people)} match(es).", service="talk_mentions", detail={"mentions": people})

        return ExecutionResult(status="FAILURE", message=f"Action {action} not implemented.", service="talk")

    except Exception as exc:
        log.error("Talk error: %s", exc)
        return ExecutionResult(status="FAILURE", message=f"Talk error: {exc}", service="talk")

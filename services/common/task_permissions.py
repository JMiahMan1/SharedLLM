"""What someone may have done, by task: the ``tasks.*`` permissions of the role system.

Admin > Roles gives a role any of the tasks below. Everything Jarvis carries out through the
execution service belongs to one of them, and so do the tools that hand work to other parts of
the system. A tool or an action that is not named here counts as "change the system", so a new
tool starts out closed.

Who is held to them:

* an admin may do everything;
* someone whose roles name at least one task may do only the tasks named;
* someone whose roles name none is not limited by task, as before tasks existed;
* the household (nobody was recognised) is always limited, to ``HOUSEHOLD_TASKS`` when its role
  was not passed along.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

HOUSEHOLD = "household"

LOOK_UP, HOME, MEDIA, TIMERS = "tasks.look_up", "tasks.home", "tasks.media", "tasks.timers"
SETTINGS = "tasks.device_settings"
MESSAGES, ADD, CHANGE = "tasks.messages", "tasks.lists_add", "tasks.lists_change"
FILES, SYSTEM = "tasks.files", "tasks.system"

#: Permission key -> what it lets someone do, as the Roles page shows it.
TASKS: dict[str, str] = {
    LOOK_UP: "Look things up: lists, calendar, notes, the web, the Bible and house history",
    HOME: "Switch things in the home: lights, heating, scenes and the vacuum",
    MEDIA: "Play music, books and video",
    TIMERS: "Set, pause and stop timers",
    MESSAGES: "Announce, drop in and send messages",
    ADD: "Add to lists, calendar, notes and chores, and tick things off",
    CHANGE: "Delete or rewrite lists, calendar, notes, chores and messages",
    SETTINGS: "Change how a device is set up: its options, groups and automations",
    FILES: "Work with files, code and workspaces, and make pictures and audio",
    SYSTEM: "Change the system: settings, accounts, updates and restarts",
}

#: Whoever is at home: nothing that deletes, rewrites or changes the system. This is also the most
#: the household's role can be given; an admin can take tasks away, not add the others.
HOUSEHOLD_TASKS = frozenset({LOOK_UP, HOME, MEDIA, TIMERS, MESSAGES, ADD})


def _by_action(**tasks: str) -> dict[str, str]:
    """{"list": LOOK_UP, ...} from LOOK_UP="list read"."""
    names = {"look_up": LOOK_UP, "home": HOME, "media": MEDIA, "messages": MESSAGES, "add": ADD, "change": CHANGE,
             "settings": SETTINGS}
    return {action: names[task] for task, actions in tasks.items() for action in actions.split()}


#: Execution's path below ``/execute/`` -> its task, or the task of each of its actions.
TOOLS: dict[str, str | dict[str, str]] = {
    **dict.fromkeys(("light", "lights", "night_light", "climate", "vacuum", "security", "composite/night_mode"), HOME),
    "groups/lights": _by_action(look_up="list", settings="create delete add_member remove_member"),
    "groups/media": _by_action(look_up="list", settings="create delete add_member remove_member"),
    "groups/patterns": _by_action(look_up="list", home="apply", settings="create delete update"),
    "esphome": _by_action(look_up="list", home="call"),
    **dict.fromkeys(("media/play", "media/find", "media/resolve_stream", "media/transport", "media/status",
                     "media/state/sync", "tv_cast", "video/play", "stage/show", "stage/stop"), MEDIA),
    "audiobookshelf": _by_action(media="search play play_by list_by play_podcast_episode resume progress libraries "
                                       "list get_book last_played update_progress podcasts"),
    "timer": TIMERS,
    **dict.fromkeys(("announce", "composite/broadcast", "drop_in", "intercom/announce", "intercom/broadcast",
                     "intercom/start", "intercom/end"), MESSAGES),
    "talk": _by_action(
        look_up="list open messages wait mentions reactions polls participants people",
        messages="send send_voice send_file message react unreact create_poll vote_poll mark_read post_card game "
                 "call_join call_leave",
        change="edit_message delete_message create_group delete_conversation add_participant remove_participant"),
    "todo": _by_action(look_up="list lists", add="add complete uncomplete", change="remove"),
    "calendar": _by_action(look_up="list read", add="add", change="update delete"),
    "chores": _by_action(look_up="list checks", add="add complete uncomplete", change="remove update approve redo"),
    "game_nights": _by_action(look_up="list leaderboard", add="create rsvp score", change="cancel"),
    "household_meetings": _by_action(look_up="list", add="create rsvp", change="cancel"),
    "calibre": _by_action(look_up="list search get_book chapters find fetch_text tags by_tag", change="tag audit"),
    "recipes": _by_action(look_up="recipe_search shelf_fetch recipe_sources recipe_staples recipe_catalog",
                          add="url_import"),
    **dict.fromkeys(("meal_plan", "activity", "bible", "web_search", "web_read", "location", "entity_search",
                     "entity/search", "home_events", "ha_logbook", "llm/info", "llm_runtime_status", "list_voices",
                     "tts", "tts/sample", "stt/transcribe", "speaker_identify", "voice/command",
                     "web_scraper", "ai_capabilities", "talk/file", "photos/list", "photos/file", "photos/stories", "photos/known"),
                    LOOK_UP),
    "photos/mark": _by_action(look_up="look", add="heart write erase hide_photo hide_day"),
    **dict.fromkeys(("photos/unhide", "photos/share", "photos/upload"), ADD),
    **dict.fromkeys(("photos/albums/list", "photos/albums/photos"), LOOK_UP),
    **dict.fromkeys(("photos/albums/create", "photos/albums/add_photo", "photos/albums/remove_photo",
                     "photos/albums/rename", "photos/albums/delete"), ADD),
    **dict.fromkeys(("workspace_search", "workspace_shell", "workspace_file_read", "workspace_file_write",
                     "workspace_file_patch", "workspace_multi_edit", "workspace_browse", "workspace_lint",
                     "workspace_list", "code_search", "git", "gh", "storage_file_read", "storage_file_write",
                     "storage_text_to_audio", "stt/transcribe_workspace", "photo_upload", "image_edit",
                     "image_edit_inline", "podcast_render", "audiobook/regenerate", "ocr", "browser"),
                    FILES),
}
#: Notes: reading and adding are named, everything else (move, share, trash, versions) rewrites.
_NOTE = _by_action(look_up="list read meta_read versions version_read shares sharees attachment_read",
                   add="create append check_off")

#: The assistant's tools that are not carried out by the execution service. One that is not named
#: changes the system.
ASSISTANT_TOOLS: dict[str, str] = {
    **dict.fromkeys(("contextsearchrequest", "gardensummary", "guardianstatusrequest", "jarvishealthrequest",
                     "delegatelookuprequest"), LOOK_UP),
    **dict.fromkeys(("gardenlogcare", "gardenlogharvest"), ADD),
    "delegatenotifyrequest": MESSAGES,
    **dict.fromkeys(("ravenmissionrequest", "delegateravenrequest", "delegateworkspacerequest",
                     "delegatesubagentrequest", "delegatecuratorrequest", "workspacebootstraprequest",
                     "workspacecreaterequest"), FILES),
}

#: Hub services that switch something in the house, and those that change how a device or the house
#: is set up. Any other (update, backup, hassio) changes the system.
SETTING_DOMAINS = frozenset({
    "number", "select", "text", "time", "date", "datetime", "automation", "input_boolean", "input_number",
    "input_select", "input_text", "input_datetime", "counter", "timer", "schedule",
})
HOME_DOMAINS = frozenset({
    "light", "switch", "fan", "cover", "lock", "climate", "humidifier", "water_heater", "valve", "siren",
    "remote", "vacuum", "lawn_mower", "scene", "script", "button", "input_button", "alarm_control_panel",
})

#: What an action is when the call does not name one (execution/schemas.py).
_DEFAULT_ACTION = {"todo": "list", "chores": "list", "game_nights": "create", "household_meetings": "create",
                   "meal_plan": "plan"}

REFUSED_HOUSEHOLD = ("I can't do that without knowing who is asking. Someone I recognise can do it, "
                     "or it can be done in the Jarvis app.")
REFUSED = "Your role does not include that. An admin can change it under Admin > Roles."


def is_household(user: Any) -> bool:
    """Nobody in particular: the household account, or a request that is anonymous on purpose."""
    return str(user or "").strip().lower() in (HOUSEHOLD, "anonymous")


def task_of(path: str, body: Any = None) -> str:
    """The task that ``/execute/<path>`` with this body belongs to."""
    tool = str(path or "").strip("/").removeprefix("execute/")
    body = body if isinstance(body, dict) else {}
    if tool == "ha_service":
        domain = str(body.get("domain") or "").strip().lower()
        if domain == "media_player":
            return MEDIA
        if domain == "assist_satellite":
            return MESSAGES
        if domain in HOME_DOMAINS or (domain == "homeassistant" and str(body.get("service") or "").strip().lower()
                                      in ("turn_on", "turn_off", "toggle")):
            return HOME
        return SETTINGS if domain in SETTING_DOMAINS else SYSTEM
    action = str(body.get("action") or _DEFAULT_ACTION.get(tool, "")).strip().lower()
    if tool == "note":
        return _NOTE.get(action, CHANGE)
    task = TOOLS.get(tool, SYSTEM)
    return task if isinstance(task, str) else task.get(action, SYSTEM)


def task_of_assistant_tool(name: str) -> str:
    """The task of a tool that the gateway, or a service other than execution, carries out."""
    if name.startswith(("studio", "stl")):
        return FILES
    return ASSISTANT_TOOLS.get(name, SYSTEM)


def allowed_tasks(user: Any, is_admin: bool, permissions: Iterable[str] | None) -> frozenset[str] | None:
    """The tasks this person is held to, or None when they are not limited by task."""
    if is_household(user):  # never an admin, whatever a caller says
        return HOUSEHOLD_TASKS if permissions is None else HOUSEHOLD_TASKS & frozenset(permissions)
    if is_admin:
        return None
    return frozenset(permissions or ()) & TASKS.keys() or None


def refusal(user: Any, is_admin: bool, permissions: Iterable[str] | None, task: str) -> str | None:
    """Why this person may not have the task done; None when they may."""
    allowed = allowed_tasks(user, is_admin, permissions)
    if allowed is None or task in allowed:
        return None
    return REFUSED_HOUSEHOLD if is_household(user) else REFUSED

"""
OpenAI/Ollama-compatible tool registry for SharedLLM's agent tool surface.

This module exposes SharedLLM capabilities (`gh`, `git`, workspace file writes,
and the alpaca Stable Diffusion image tools (generations / edits / model listing)
) as OpenAI ``tools`` schemas so external clients (OpenAI SDK, Ollama tool-calling,
OpenWebUI) can drive them.

It also provides :func:`resolve_tool_call`, which maps a model-emitted tool call to
the concrete execution-service request, and :func:`get_tool_schemas` for discovery
(via the gateway's ``GET /v1/tools`` endpoint).

Services targeted:
    * execution        -> SharedLLM execution service (gh, git, ...)
    * workspace_runtime -> workspace file APIs
    * alpaca_sd        -> alpaca Stable Diffusion backend, through the llm_local_url proxy
"""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from services.common.rag_collections import HOME_DEVICES as HOME_DEVICES_COLLECTION

# Tool name constants (OpenAI tool names must be letters/numbers/underscores).
TOOL_GH = "sharedllm_gh"
TOOL_GIT = "sharedllm_git"
TOOL_WRITE_FILE = "sharedllm_write_file"
TOOL_IMAGE_GENERATE = "sharedllm_image_generate"
TOOL_IMAGE_EDIT = "sharedllm_image_edit"
TOOL_LIST_IMAGE_MODELS = "sharedllm_list_image_models"
TOOL_RAVEN_MISSION = "sharedllm_raven_mission"
TOOL_WEBSCRAPER = "sharedllm_web_scraper"
TOOL_OCR = "sharedllm_ocr"
TOOL_WORKSPACE_EXPOSE_PORT = "workspaceportexposerequest"
TOOL_PODCAST_RENDER = "sharedllm_podcast_render"
TOOL_SPEAKER_IDENTIFY = "sharedllm_speaker_identify"
TOOL_LIST_VOICES = "sharedllm_list_voices"
# Jarvis's own recent events: notices, game scores, missions, weather, updates.
TOOL_JARVIS_EVENTS_QUERY = "JarvisEventsQuery"
# Live Alpaca runtime + persisted Identity model assignments (read-only).
TOOL_LLM_RUNTIME_STATUS_QUERY = "LlmRuntimeStatusQuery"

# Garden (docs/PLANT_CARE.md, Phase 7): grounded in live garden state.
TOOL_GARDEN_SUMMARY = "garden_summary"
TOOL_GARDEN_LOG_CARE = "garden_log_care"
TOOL_GARDEN_LOG_HARVEST = "garden_log_harvest"
TOOL_GARDEN_RECIPE_MATCHES = "garden_recipe_matches"
TOOL_GARDEN_PRESERVATION_GUIDE = "garden_preservation_guide"
TOOL_GARDEN_PLAN_SUGGEST = "garden_plan_suggest"
# Mission discipline (R3): explicit objectives tracking and verified debrief.
TOOL_MISSION_OBJECTIVES = "missionobjectivesrequest"
TOOL_MISSION_COMPLETE = "missioncompleterequest"

# Service identifiers used by the resolver / proxy layer.
SVC_EXECUTION = "execution"
SVC_WORKSPACE = "workspace_runtime"
SVC_ALPACA_SD = "alpaca_sd"
SVC_GATEWAY = "gateway"
SVC_RAG = "rag"
SVC_STORAGE = "storage"
SVC_CONTROL_PLANE = "control_plane"
# Telemetry owns the event journal and the notice outbox.
SVC_TELEMETRY = "telemetry"


def promote_tool_discriminator(
    tool_data: dict[str, Any],
    is_known: Callable[[str], bool],
) -> bool:
    """Promote a tool discriminator to the routing action when action is a verb.

    When ``tool`` (or ``@type``/``type``) names a known tool and ``action`` is not
    a known tool, the tool name becomes the routing action and the original action
    is preserved as ``sub_action``/``device_action`` for payload dispatch. Returns
    True when the routing action was changed.
    """
    for t_key in ("tool", "@type", "type"):
        if t_key in tool_data and isinstance(tool_data[t_key], str) and tool_data[t_key] not in ("function",):
            cand_tool = tool_data[t_key]
            cand_tool_norm = re.sub(r"[\s_]+", "", cand_tool).lower()
            if is_known(cand_tool_norm):
                act_norm = re.sub(r"[\s_]+", "", str(tool_data.get("action", ""))).lower()
                if not is_known(act_norm):
                    if "action" in tool_data:
                        tool_data["sub_action"] = tool_data["action"]
                        tool_data["device_action"] = tool_data["action"]
                    tool_data["action"] = cand_tool
                    return True
    return False


def restore_tool_sub_action(
    payload: dict[str, Any],
    source_call: Mapping[str, Any] | None = None,
    *,
    tool_names: Collection[str] = (),
) -> dict[str, Any]:
    """Restore a promoted tool sub-action into ``payload["action"]``.

    ``promote_tool_discriminator`` moves a model's verb into ``sub_action`` /
    ``device_action`` and puts the tool class name into ``action`` for routing.
    Before HTTP dispatch, this helper reverses that promotion so the downstream
    Pydantic schema receives the real verb.
    """
    sub = None
    for key in ("sub_action", "device_action"):
        val = payload.pop(key, None)
        if sub is None and isinstance(val, str) and val.strip():
            sub = val

    if sub is None and isinstance(source_call, Mapping):
        for key in ("sub_action", "device_action"):
            val = source_call.get(key)
            if isinstance(val, str) and val.strip():
                sub = val
                break

    act_norm = re.sub(r"[\s_]+", "", str(payload.get("action") or "")).lower()
    normalized_tool_names = {
        re.sub(r"[\s_]+", "", str(name)).lower() for name in tool_names
    }
    if sub and (
        not act_norm
        or act_norm in normalized_tool_names
        or act_norm.endswith("request")
    ):
        payload["action"] = sub
    return payload


_GH_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_GH,
        "description": (
            "Run a GitHub CLI (gh) command inside a workspace. Use for creating "
            "repositories, opening PRs/issues, and other GitHub operations that Raven "
            "is allowed to perform. Args are the gh subcommand and flags WITHOUT the "
            "leading 'gh' (e.g. ['repo','create','my-repo','--private'])."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "gh subcommand + arguments (without the leading 'gh').",
                },
                "workspace_id": {"type": "string", "description": "Target workspace id."},
                "cwd": {"type": "string", "description": "Working dir relative to workspace root.", "default": "."},
                "timeout": {"type": "integer", "description": "Command timeout in seconds.", "default": 120},
            },
            "required": ["args"],
        },
    },
}

_GIT_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_GIT,
        "description": (
            "Perform a Git operation on a workspace (status, add, commit, pull, push, "
            "log, branch, checkout, reset, clean). push requires admin context."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "diff", "add", "commit", "pull", "push", "log", "fetch", "reset", "branch", "checkout", "clean", "show"],
                },
                "workspace_id": {"type": "string", "description": "Target workspace id."},
                "path": {"type": "string", "description": "File path for 'add'.", "default": "."},
                "commit_message": {"type": "string", "description": "Required for 'commit'."},
                "branch": {"type": "string", "description": "Branch for pull/push.", "default": "microservices"},
            },
            "required": ["action"],
        },
    },
}

_WRITE_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_WRITE_FILE,
        "description": "Write or patch a file inside a workspace. Use to create or edit source files.",
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "description": "Target workspace id."},
                "relative_path": {"type": "string", "description": "File path relative to the workspace root."},
                "content": {"type": "string", "description": "Full new file content."},
            },
            "required": ["workspace_id", "relative_path", "content"],
        },
    },
}

_IMAGE_GENERATE_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_IMAGE_GENERATE,
        "description": "Generate an image with the alpaca Stable Diffusion backend from a text prompt.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Text prompt describing the image to generate."},
                "model": {"type": "string", "description": "SD model name (optional; loads default if omitted)."},
                "size": {"type": "string", "description": "Image size, e.g. '512x512'.", "default": "512x512"},
                "n": {"type": "integer", "description": "Number of images to generate.", "default": 1},
            },
            "required": ["prompt"],
        },
    },
}

_IMAGE_EDIT_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_IMAGE_EDIT,
        "description": "Edit an existing image with the alpaca Stable Diffusion backend using a text prompt.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Editing instruction."},
                "image": {"type": "string", "description": "Base64 or URL of the image to edit."},
                "model": {"type": "string", "description": "SD model name (optional)."},
            },
            "required": ["prompt", "image"],
        },
    },
}

_LIST_IMAGE_MODELS_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_LIST_IMAGE_MODELS,
        "description": "List the Stable Diffusion models available on the alpaca image backend.",
        "parameters": {"type": "object", "properties": {}},
    },
}

_RAVEN_MISSION_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_RAVEN_MISSION,
        "description": (
            "Dispatch a background Raven mission: an autonomous agent that plans, "
            "writes code, creates its own workspace, builds, tests, and can push to "
            "GitHub. Use this for complex multi-step engineering tasks such as "
            "'build a 3D game', 'create a service and deploy it', or 'implement an app'. "
            "The mission runs asynchronously in the Raven queue and returns a mission id."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "mission": {
                    "type": "string",
                    "description": "The full task/mission description for Raven to execute.",
                },
                "workspace_id": {
                    "type": "string",
                    "description": "Optional existing workspace id to run the mission in.",
                },
            },
            "required": ["mission"],
        },
    },
}


_WEBSCRAPER_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_WEBSCRAPER,
        "description": (
            "Scrape product prices and details from e-commerce sites. "
            "Supports eBay, Amazon, Newegg, AliExpress, Google Shopping, or custom URLs. "
            "Uses Playwright or Camoufox browser for anti-bot evasion."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query to look for products.",
                },
                "urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "URL sources to scrape. Valid named sources: ebay, amazon, newegg, aliexpress, google_shopping. Or full custom URLs.",
                    "default": ["ebay", "amazon", "newegg"],
                },
                "browser_engine": {
                    "type": "string",
                    "enum": ["playwright", "camoufox"],
                    "description": "Browser engine: playwright or camoufox (default: camoufox).",
                    "default": "camoufox",
                },
                "headless": {
                    "type": "boolean",
                    "description": "Run browser headless.",
                    "default": True,
                },
                "mobile": {
                    "type": "boolean",
                    "description": "Use mobile viewport (bypasses some captchas).",
                    "default": False,
                },
            },
            "required": ["query"],
        },
    },
}


_WORKSPACE_EXPOSE_PORT_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_WORKSPACE_EXPOSE_PORT,
        "description": "Expose a port running inside the workspace sandbox container so it is accessible on the host IP.",
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_id": {
                    "type": "string",
                    "description": "Target workspace ID.",
                },
                "container_port": {
                    "type": "integer",
                    "description": "The port number running inside the container to expose.",
                },
                "host_port": {
                    "type": "integer",
                    "description": "Optional host port to bind to. If omitted or 0, an available host port is auto-assigned.",
                },
            },
            "required": ["container_port"],
        },
    },
}

_OCR_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_OCR,
        "description": (
            "Extract all visible text from an image inside a workspace using the "
            "vision OCR model (qwen2.5-vl). Returns structured text fields "
            "(full_text, headline, subtext, badge)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "description": "Target workspace id."},
                "image_path": {"type": "string", "description": "Path to the image inside the workspace (e.g. 'sign_original.jpg')."},
                "task": {"type": "string", "description": "OCR task type: 'general', 'document', or 'price_scrape'.", "default": "general"},
            },
            "required": ["workspace_id", "image_path"],
        },
    },
}

# --- Alpaca audio / Podcast Studio -----------------------------------------
# Render and list_voices target the alpaca DASHBOARD (port 5000), not the
# audio server directly; speaker_identify is local (execution's voiceprint
# matched against identity's enrolled signatures). The dashboard is the front door: it owns /api/audio/* and
# /api/podcast/*, it is where the podcast mixer and the OpenVoice speaker
# profiles live, and it is the only place that knows about voice gender
# matching. Routing around it would mean re-implementing all of that here.
#
# All three resolve to SVC_EXECUTION rather than to a dedicated service id, the
# same as image_edit: the execution handler is what writes the rendered WAV into
# the workspace, so the call has to land there. A separate SVC_ALPACA_AUDIO
# would be a const nothing routes to. SVC_ALPACA_SD exists only because those
# tools call the SD backend directly instead of going through execution.

_PODCAST_RENDER_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_PODCAST_RENDER,
        "description": (
            "Render a two-host podcast episode to a single mixed WAV and save it "
            "into a workspace. Supply a `script` of speaker-tagged turns "
            "('HOST A: ...' / 'HOST B: ...'), and the renderer speaks each turn "
            "with that host's curated voice, ducks a procedurally synthesized "
            "music bed under the speech, and writes the result as a WAV. Use this "
            "for anything with narration, a voice-over, a briefing, or a "
            "multi-voice explainer. Not for a single short utterance, which "
            "TTSRequest already covers."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "description": "Target workspace id."},
                "script": {
                    "type": "string",
                    "description": (
                        "Speaker-tagged script. One turn per line, tagged "
                        "'HOST A:' or 'HOST B:' (also accepts 'host_a' / 'Guest:'). "
                        "Untagged lines continue the previous speaker."
                    ),
                },
                "pair_id": {
                    "type": "string",
                    "description": (
                        "Curated voice pair. One of 'duo_warm', 'duo_bright', "
                        "'duo_deep', 'duo_witty'. Each is one female and one male "
                        "Kokoro voice. Omit for the default."
                    ),
                },
                "output_path": {
                    "type": "string",
                    "description": "WAV path to write in the workspace (default 'podcast.wav').",
                },
                "bed_preset": {
                    "type": "string",
                    "description": (
                        "Music bed style: 'ambient_warm', 'lofi_calm', "
                        "'minimal_pulse', 'acoustic_morning', 'deep_focus'."
                    ),
                },
                "voice_profiles": {
                    "type": "object",
                    "description": (
                        "Optional OpenVoice speaker clones keyed "
                        "'host_clone_<pair_id>_<a|b>'. Only attach a clone whose "
                        "recorded gender matches the host's source voice; the "
                        "renderer warns and degrades when it does not."
                    ),
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["workspace_id", "script"],
        },
    },
}

_SPEAKER_IDENTIFY_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_SPEAKER_IDENTIFY,
        "description": (
            "Identify which family member a recorded voice clip belongs to, out "
            "of the voices people enrolled under Identity -> Vocal Signature. "
            "Runs entirely on this server. Returns a ranked list with "
            "similarity scores and a margin, so a near miss is visibly a near "
            "miss. Use this when you need to attach an identity to audio that "
            "arrived from a caller, a visitor panel, or a voice message, for "
            "example to log who spoke, or to greet someone by name."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "description": "Target workspace id."},
                "audio_path": {
                    "type": "string",
                    "description": (
                        "Path to the audio clip inside the workspace (e.g. 'visitor/doorbell.webm'). "
                        "Accepted extensions: .wav .mp3 .m4a .m4b .ogg .oga .opus .webm .flac .aac .aiff .amr. "
                        "Maximum 25 MB - trim or compress a longer recording first."
                    ),
                },
                "threshold": {
                    "type": "number",
                    "description": (
                        "Optional similarity floor in 0..1. Omit it: the "
                        "default is calibrated for the signature model."
                    ),
                },
            },
            "required": ["workspace_id", "audio_path"],
        },
    },
}

_LIST_VOICES_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_LIST_VOICES,
        "description": (
            "List the enrolled speaker profiles and the curated podcast host "
            "pairs available on this deployment, with each host's voice, role and "
            "source gender. Call this before assigning narration to a host so the "
            "clone you pick actually matches the voice it is being layered onto."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pair_id": {
                    "type": "string",
                    "description": "Restrict the host list to one pair id (e.g. 'duo_warm'). Omit for all of them.",
                },
            },
        },
    },
}

_JARVIS_EVENTS_QUERY_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_JARVIS_EVENTS_QUERY,
        "description": (
            "Query Jarvis's own recent events: notices the app sent, family game "
            "scores, Raven missions, weather notices/warnings, app updates and more. "
            "Use it when the person asks what notifications they received, what "
            "Jarvis told them about, what weather warnings/watches/alerts went out "
            "(for example a Freeze Watch), whether a specific alert was sent, what "
            "notifications went out last night, why someone did not get an alert, "
            "or to show failed notifications. Filters by kind, time range, person, "
            "game name, text query, category, and failed-only. When kind is "
            "game_scores or a game is named, the answer also includes the "
            "current family game leaderboards, read now, as current standings."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": (
                        "One of notices, game_scores, missions, weather, updates "
                        "or any (default). Use weather for weather warnings/watches/alerts."
                    ),
                },
                "since": {
                    "type": "string",
                    "description": "Earliest event time, ISO-8601 (optional).",
                },
                "until": {
                    "type": "string",
                    "description": "Latest event time, ISO-8601 (optional).",
                },
                "person": {
                    "type": "string",
                    "description": "Only events concerning this person (optional).",
                },
                "game": {
                    "type": "string",
                    "description": "Only game-score events for this game (optional).",
                },
                "q": {
                    "type": "string",
                    "description": "Text to match in title/body/area/metadata (e.g. 'Freeze Watch', 'Northwest Pinal County').",
                },
                "category": {
                    "type": "string",
                    "description": "Optional raw notice category filter (e.g. weather_warning, weather).",
                },
                "failed_only": {
                    "type": "boolean",
                    "description": "When true, return only notifications with a recorded delivery/outbox failure.",
                },
                "limit": {
                    "type": "integer",
                    "description": "At most this many events (default 50).",
                    "default": 50,
                },
            },
            "required": [],
        },
    },
}


_LLM_RUNTIME_STATUS_QUERY_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_LLM_RUNTIME_STATUS_QUERY,
        "description": (
            "Read-only: inspect live Alpaca/Ollama runtime (loaded models from /admin/runtime, "
            "optionally installed models from /api/tags when include_available true) and persisted "
            "Identity model assignments (assistant/coding/librarian/default and other safe model keys). "
            "Use when asked what model is running now, what models are loaded on Alpaca, or what model "
            "is assigned to Voice Assistant, coding, or librarian."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "include_available": {
                    "type": "boolean",
                    "description": "If true, also fetch installed model names from Alpaca /api/tags.",
                    "default": False,
                },
            },
            "required": [],
        },
    },
}


def _garden_tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    """One garden tool schema; every property sent to the assistant route."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(required or []),
            },
        },
    }


_GARDEN_SUMMARY_TOOL = _garden_tool(
    TOOL_GARDEN_SUMMARY,
    "Today's garden: which plants need care (by their family names), any frost/heat/rain "
    "alerts, what is ready to harvest, and how the year's pantry goals are progressing. "
    "Use this before answering any question about what needs doing in the garden.",
    {},
)

_GARDEN_LOG_CARE_TOOL = _garden_tool(
    TOOL_GARDEN_LOG_CARE,
    'Log garden care: watering, fertilizing, misting, pruning, or "still damp" (snooze). '
    "Name the plant by its family name, its species, or a whole room to water everything "
    "in it. The garden resolves the name; an ambiguous name comes back with the choices.",
    {
        "target": {"type": "string", "description": "Personal name, species, or room, as the person said it."},
        "action": {
            "type": "string",
            "description": "water (default), fertilize, mist, prune_pinch, clean_leaves, rotate, check_pests.",
        },
        "still_damp": {"type": "boolean", "description": 'True for "still damp": postpone instead of logging done.'},
        "postpone_days": {"type": "number", "description": "Days to postpone when still_damp (default 2)."},
    },
    ["target"],
)

_GARDEN_LOG_HARVEST_TOOL = _garden_tool(
    TOOL_GARDEN_LOG_HARVEST,
    "Record a harvest against a plant (by family name or species): quantity, unit, what was "
    "done with it (fresh, canned, frozen, dried, fermented, shared).",
    {
        "target": {"type": "string", "description": "Personal name or species of the plant picked."},
        "quantity": {"type": "number", "description": "How much was picked."},
        "unit": {"type": "string", "description": "lb, oz, bunch, pint, quart, piece..."},
        "disposition": {"type": "string", "description": "fresh, canned, frozen, dried, fermented or shared."},
        "notes": {"type": "string", "description": "Anything worth remembering about this harvest."},
    },
    ["target", "quantity"],
)

_GARDEN_RECIPE_MATCHES_TOOL = _garden_tool(
    TOOL_GARDEN_RECIPE_MATCHES,
    "Match what is ready to harvest in the garden against the family's own cookbook, so a "
    "surplus crop becomes tonight's dinner instead of waste.",
    {},
)

_GARDEN_PRESERVATION_GUIDE_TOOL = _garden_tool(
    TOOL_GARDEN_PRESERVATION_GUIDE,
    "How to preserve what is growing: methods per crop, blanching times, and the USDA safety "
    "callout (low-acid crops need a pressure canner; high-acid are water-bath safe). Also "
    "returns preservation combos the garden can make right now.",
    {},
)

_GARDEN_PLAN_SUGGEST_TOOL = _garden_tool(
    TOOL_GARDEN_PLAN_SUGGEST,
    "The real yard for planning: USDA zone, frost dates, household size, existing beds and "
    "their sizes, and this year's pantry goals. Use it before suggesting what to plant where.",
    {},
)


def get_tool_schemas() -> list[dict]:
    """Return the OpenAI ``tools`` schemas for all SharedLLM tools."""
    return [
        _GH_TOOL,
        _GIT_TOOL,
        _WRITE_FILE_TOOL,
        _IMAGE_GENERATE_TOOL,
        _IMAGE_EDIT_TOOL,
        _LIST_IMAGE_MODELS_TOOL,
        _RAVEN_MISSION_TOOL,
        _WEBSCRAPER_TOOL,
        _OCR_TOOL,
        _WORKSPACE_EXPOSE_PORT_TOOL,
        _PODCAST_RENDER_TOOL,
        _SPEAKER_IDENTIFY_TOOL,
        _LIST_VOICES_TOOL,
        _JARVIS_EVENTS_QUERY_TOOL,
        _LLM_RUNTIME_STATUS_QUERY_TOOL,
        _GARDEN_SUMMARY_TOOL,
        _GARDEN_LOG_CARE_TOOL,
        _GARDEN_LOG_HARVEST_TOOL,
        _GARDEN_RECIPE_MATCHES_TOOL,
        _GARDEN_PRESERVATION_GUIDE_TOOL,
        _GARDEN_PLAN_SUGGEST_TOOL,
        *get_raven_tool_schemas(),
    ]


# ---------------------------------------------------------------------------
# Full Raven action surface.
#
# Every entry mirrors one Raven AgentLoop action (same tool name Raven itself
# emits) so external OpenAI/Ollama chat clients (and the training transcripts
# they produce) map 1:1 onto Raven's native tool calls.
# Entry: (tool_name, service, method, path, requires_workspace, description,
#         payload_hint)
# ---------------------------------------------------------------------------

_RAVEN_TOOL_TABLE: tuple[tuple, ...] = (
    ("LightControlRequest", SVC_EXECUTION, "POST", "/execute/light", False,
     "Control Home Assistant lights (on/off/brightness/color).",
     "payload fields: action, entity_id, brightness_pct, color_temp, rgb_color."),
    ("NightLightRequest", SVC_EXECUTION, "POST", "/execute/night_light", False,
     "Turn the night light on or off. Picks one built-in or dimmable room light at low brightness; never controls multiple lights.",
     "payload fields: action, room, brightness_pct."),
    ("MediaPlayRequest", SVC_EXECUTION, "POST", "/execute/media/play", False,
     "Play media via Music Assistant / HA (playlists, favorites, stream). With search_everywhere=true the "
     "query (a title, artist, audiobook, podcast or video) is searched in every source that is set up and the "
     "best match plays, or a short question comes back naming two kinds that match equally.",
     "payload fields: entity_id, device_name, query, media_type, media_content_id, media_content_type, enqueue, "
     "volume, search_everywhere."),
    ("MediaTransportRequest", SVC_EXECUTION, "POST", "/execute/media/transport", False,
     "Media transport controls: play, pause, stop, next, previous, volume, and audiobook controls "
     "(seek_relative, chapter_next, chapter_previous, chapter_goto, speed, sleep).",
     "payload fields: entity_id, device_name, command, volume_level, position, seconds, chapter, rate, minutes, "
     "end_of_chapter, muted. \"Set volume to N%\" is command=volume_set with volume_level N/100 (0..1); "
     "volume_up/volume_down are one step."),
    ("MediaStatusRequest", SVC_EXECUTION, "POST", "/execute/media/status", False,
     "Query current media player status/state.",
     "payload fields: area, entity_id."),
    ("VideoPlayRequest", SVC_EXECUTION, "POST", "/execute/video/play", False,
     "Play a video file or stream on a target device.",
     "payload fields: entity_id, query."),
    ("TVCastRequest", SVC_EXECUTION, "POST", "/execute/tv_cast", False,
     "Cast media or a URL to a TV/Chromecast device.",
     "payload fields: media_player_entity_id, media_content_id, media_content_type, power_on_wait_ms."),
    ("ClimateRequest", SVC_EXECUTION, "POST", "/execute/climate", False,
     "Control thermostats and climate entities (temperature, HVAC mode).",
     "payload fields: entity_id, temperature."),
    ("SecurityRequest", SVC_EXECUTION, "POST", "/execute/security", False,
     "Arm/disarm alarm panels and query security state.",
     "payload fields: action, entity_id."),
    ("AnnouncementRequest", SVC_EXECUTION, "POST", "/execute/announce", False,
     "Speak an announcement on the home's speakers, Echos and TVs. It always has a target: leave the device out "
     "to announce where the person is (their voice satellite) or, from chat, in every room; everywhere=true for the "
     "whole house; person=<family member> for their own speakers plus their phone; device_name or rooms for one "
     "place. TVs that are off are turned on first, offline devices are skipped and named in the result, so call it "
     "instead of deciding from a search that nothing is available.",
     "payload fields: message, device_name, rooms, person, everywhere, entity_id, entity_ids, volume, tts_engine, "
     "storybook, save_path."),
    ("HAServiceRequest", SVC_EXECUTION, "POST", "/execute/ha_service", False,
     "Call any Home Assistant service directly (domain.service + data).",
     "payload fields: domain, service, entity_id, service_data."),
    ("CalendarRequest", SVC_EXECUTION, "POST", "/execute/calendar", False,
     "Calendar: list/read calendars and events; add, update, delete events. Call action=list for Nextcloud, Skylight, and iCal calendar names, then action=read (optional calendar_name or integration). Events include description, location, attendees, organizer, status, url, recurrence; use range_start/range_end.",
     "payload fields: action, query, summary, start_time, end_time, calendar_name, integration, event_id, priority_wins, range_start, range_end, description, attendees, recurrence. action: list/read/add/delete/update; calendar_name matches name/id case-insensitively; integration: nextcloud/skylight/ical/all."),
    ("NoteRequest", SVC_EXECUTION, "POST", "/execute/note", False,
     "Notes: create, read, append, delete, list.",
     "payload fields: action, title, content, category, item, storage, directories, path."),
    ("MealPlanRequest", SVC_EXECUTION, "POST", "/execute/meal_plan", False,
     "Plan a dinner into the family's week plan note (Recipes/Meal plan.md) from a "
     "spoken request: the day is read from the sentence (\"add a slow-cooker meal to "
     "Tuesday\") or from `day`, the recipe is matched against the Recipes shelf, and "
     "only that day's line is rewritten. A failed plan read is reported, never planned over.",
     "payload fields: text, day, recipe. text is the spoken sentence; day (\"Tue\") and "
     "recipe are optional when the caller already resolved them."),
    ("ChoreRequest", SVC_EXECUTION, "POST", "/execute/chores", False,
     "Family chores on the Skylight chore chart: add a chore for someone (one day or repeating: "
     "\"give <child> feed the chickens every day at 7am\"), remove or rename one, list a day's chores, "
     "and mark one done or not done (\"I fed the dog\"). Adding, changing and removing are for parents. "
     "Parents also approve a ticked-off chore (it earns screen time) or send it back to redo.",
     "payload fields: action, title, assignee, assignees, date, time, repeat, until, stars, emoji, note, "
     "chore_id, scope, new_title. action is add, list, remove, update, complete, uncomplete, checks (what waits "
     "for a parent's OK), approve or redo; date is "
     "YYYY-MM-DD, today or tomorrow; time like 7am; repeat is daily, weekdays, weekends, weekly, days like "
     "'mon and wed', or an RRULE; scope is one (just that day) or all (every day of a repeating chore)."),
    ("TimerRequest", SVC_EXECUTION, "POST", "/execute/timer", False,
     "Timers, alarms, and household reminders: create, list, pause, resume, reset, stop, cancel across one or multiple devices (speakers, ESPHome screens, mobile app).",
     "payload fields: action, type, id, query, title, duration_str, time_str, recurrence, target_device, target_devices, scope, emoji, sound, tts_enabled, esphome_script, flash_screen."),
    ("DropInRequest", SVC_EXECUTION, "POST", "/execute/drop_in", False,
     "Native Echo-to-Echo Drop In: drop in on a room or on the room a person is in, hang up, or list active Drop Ins. "
     "Jarvis can also call family members from a voice device: action=start with target_user_id=<person> (or "
     "target_room=<room>) places a call that rings their Echo/Jarvis app; if they are not on an Echo the gateway "
     "alerts their app and sends a chat message instead.",
     "payload fields: action, target_room, target_user_id, target_device, source_satellite. action is start, end or status; target_room may be 'room_of:<person>'."),
    ("VacuumRequest", SVC_EXECUTION, "POST", "/execute/vacuum", False,
     "Room-targeted vacuum commands: clean one or more rooms, start/pause/stop/dock the vacuum, locate it, or ask where it is. "
     "``action`` is clean_room, start, pause, stop, dock, locate or status (default start); ``rooms`` lists room or area names; "
     "``here: true`` means the room the speaker or their voice satellite is in; ``exclude_occupied: true`` skips rooms a "
     "family member is in; ``vacuum_name`` picks one vacuum by friendly name, alias or entity id; ``repeat`` is pass count.",
     "payload fields: action, rooms, room, here, exclude_occupied, vacuum_name, repeat, user_context. "
     "action is clean_room, start, pause, stop, dock, locate or status."),
    ("TodoListRequest", SVC_EXECUTION, "POST", "/execute/todo", False,
     "The home's to-do lists (the hub's shopping list and reminder lists): add items (\"add milk to the shopping "
     "list\"), read what is on a list, tick an item off or back on, remove one, or name the lists. Every "
     "household member may use them. Not for the recipe shopping list note (NoteRequest) or chores (ChoreRequest).",
     "payload fields: action, list_name, item, items, include_completed. action is add, list, complete, uncomplete, "
     "remove or lists; list_name is the list as the person said it (leave it out when they named none)."),
    ("TalkRequest", SVC_EXECUTION, "POST", "/execute/talk", False,
     "The family chat (Nextcloud Talk): list conversations, read messages, send. Send a one-to-one message with "
     "action=send and target_user=<their name> plus message, or a group message with target_room=<room> (e.g. "
     "\"Family\"); it reaches their phone from the person asking. From a voice assistant this is how Jarvis sends "
     "a chat message after calling a family member who is not on an Echo.",
     "payload fields: action, token, target_user, target_room, message, text_to_voice, limit."),
    ("WebSearchRequest", SVC_EXECUTION, "POST", "/execute/web_search", False,
     "Web search for current/external information.",
     "payload fields: query, max_results."),
    ("WebReadRequest", SVC_EXECUTION, "POST", "/execute/web_read", False,
     "Read a URL: a web page's main text, a PDF's text page by page (says which pages, e.g. "
     "'pages 1-6 of 23'; continue with start_page), or a text file. save: true also keeps the "
     "downloaded file (PDF or other) in the user's Downloads folder.",
     "payload fields: url, start_page, save."),
    ("CodeSearchRequest", SVC_EXECUTION, "POST", "/execute/code_search", False,
     "Semantic search over indexed workspace code.",
     "payload fields: query, workspace_id, max_results."),
    ("DockerLogsRequest", SVC_EXECUTION, "POST", "/execute/docker_logs", False,
     "Fetch logs from a Docker container.",
     "payload fields: container_name, services, tail_lines, grep_filter."),
    ("DockerComposeRequest", SVC_EXECUTION, "POST", "/execute/docker", False,
     "Docker/compose operations on SharedLLM services.",
     "payload fields: action, services."),
    ("DeploymentRequest", SVC_EXECUTION, "POST", "/execute/deploy", False,
     "Deploy/restart SharedLLM services.",
     "payload fields: action, container_name, tail."),
    ("CapabilityIndexRequest", SVC_EXECUTION, "POST", "/execute/index_capabilities", False,
     "Re-index device/capability catalog after environment changes.",
     "payload fields: (none required)."),
    ("VolumeInventoryRequest", SVC_EXECUTION, "POST", "/execute/volumes", False,
     "Inventory Docker volumes and disk usage.",
     "payload fields: (none required)."),
    ("WorkspaceFileReadRequest", SVC_EXECUTION, "POST", "/execute/workspace_file_read", True,
     "Read a file (text, PDF text, binary info) from a workspace.",
     "payload fields: file_path, offset_lines, limit_lines, summary_only."),
    ("WorkspaceFileWriteRequest", SVC_EXECUTION, "POST", "/execute/workspace_file_write", True,
     "Write a full file into a workspace.",
     "payload fields: file_path, content, append, commit_after, commit_message."),
    ("WorkspaceFilePatchRequest", SVC_EXECUTION, "POST", "/execute/workspace_file_patch", True,
     "Patch one file with exact old_text/new_text chunks (each must match once) or insert_line; all chunks are atomic and syntax-checked.",
     "payload fields: file_path, chunks. Each chunk has old_text, new_text, replace_all, insert_line."),
    ("MultiFileEditRequest", SVC_EXECUTION, "POST", "/execute/workspace_multi_edit", True,
     "Patch several workspace files atomically (all or none), each with exact chunks and a syntax check.",
     "payload fields: edits. Each edit has file_path and chunks[{old_text, new_text, replace_all, insert_line}]."),
    ("WorkspaceLintRequest", SVC_EXECUTION, "POST", "/execute/workspace_lint", True,
     "Lint/typecheck a workspace file or tree.",
     "payload fields: path, linter, fix."),
    ("WorkspaceSearchRequest", SVC_EXECUTION, "POST", "/execute/workspace_search", True,
     "Grep/regex search across workspace files.",
     "payload fields: query, path, include, exclude, glob, max_results."),
    ("WorkspaceListRequest", SVC_EXECUTION, "POST", "/execute/workspace_list", True,
     "List files under a path in the workspace.",
     "payload fields: path, glob, max_entries."),
    ("WorkspaceBrowseRequest", SVC_EXECUTION, "POST", "/execute/workspace_browse", False,
     "Read-only cross-workspace browse: list accessible workspaces, list files, read file, or search in a workspace owned by the same user or shared.",
     "payload fields: action, target_workspace_id, path, query, recursive, max_depth, offset_lines, limit_lines."),
    ("WorkspaceShellRequest", SVC_EXECUTION, "POST", "/execute/workspace_shell", True,
     "Run a shell command (or command list) in the workspace sandbox.",
     "payload fields: command, commands, cwd, timeout."),
    ("WorkspaceCreateRequest", SVC_WORKSPACE, "POST", "/workspaces", False,
     "Create a new workspace (user or system scope).",
     "payload fields: id, local_path, scope, display_name."),
    ("WorkspaceSettingsUpdateRequest", SVC_WORKSPACE, "PATCH", "/workspaces/{workspace_id}", True,
     "Update workspace settings (repo_url, branch, display_name...).",
     "payload fields: any settings keys; workspace_id fills the path."),
    ("WorkspaceBootstrapRequest", SVC_WORKSPACE, "POST", "/workspaces/bootstrap", True,
     "Clone/pull a workspace's git repo and prime its directory.",
     "payload fields: workspace_id, repo_url, branch."),
    ("StorageFileReadRequest", SVC_EXECUTION, "POST", "/execute/storage_file_read", False,
     "Read a file from SharedLLM storage volumes; a PDF comes back as its text page by page "
     "(says which pages, e.g. 'pages 1-6 of 23'; continue with start_page).",
     "payload fields: path, start_page."),
    ("StorageFileWriteRequest", SVC_EXECUTION, "POST", "/execute/storage_file_write", False,
     "Write a file into SharedLLM storage volumes.",
     "payload fields: path, content."),
    ("StorageListRequest", SVC_EXECUTION, "POST", "/execute/storage_list", False,
     "List resources in SharedLLM storage.",
     "payload fields: path, pattern."),
    ("SystemLearningRequest", SVC_EXECUTION, "POST", "/execute/learning", False,
     "Teach Raven: ingest/list/validate lessons learned.",
     "payload fields: action, topic, content, rule, root_cause, outcome, confidence, tags, lesson_id, passed, evidence. Only ingest and validate are supported."),
    ("RedisInspectRequest", SVC_EXECUTION, "POST", "/execute/redis", False,
     "Read-only Redis inspection: ping, get, keys, ttl.",
     "payload fields: action, key, pattern."),
    ("DiscoverySyncRequest", SVC_EXECUTION, "POST", "/execute/discovery_sync", False,
     "Sync Home Assistant entities/devices into SharedLLM discovery.",
     "payload fields: (none required)."),
    ("IdentityRequest", SVC_EXECUTION, "POST", "/execute/identity", False,
     "Identity lookup: resolve users and credentials context.",
     "payload fields: action, username, display_name, role, is_admin."),
    ("IdentityManageRequest", SVC_EXECUTION, "POST", "/execute/identity/manage", False,
     "Admin identity management (users, passwords, API keys).",
     "payload fields: action, username, display_name, category, is_admin."),
    ("AudiobookshelfRequest", SVC_EXECUTION, "POST", "/execute/audiobookshelf", False,
     "Audiobookshelf: libraries, search, status.",
     "payload fields: action, query, book_id, episode_id, entity_id, library_id, limit."),
    ("BibleRequest", SVC_EXECUTION, "POST", "/execute/bible", False,
     "Holy Bible, read-only: action=\"read\" fetches verbatim Scripture (pass "
     "refs=[...] with up to 30 references to fetch many passages in a single "
     "call instead of looping one by one, or ref for one passage); "
     "action=\"study_notes\" reads installed local study Bible commentary "
     "(use action=\"catalogue\" to see installed versions/editions). Also "
     "supports search and verse of the day. No state or mark writes exist.",
     "payload fields: action, ref, refs, q, version, edition, kind, cross_version, book, limit, day, scope."),
    ("CalibreRequest", SVC_EXECUTION, "POST", "/execute/calibre", False,
     "Calibre library for local books, commentaries, and reference texts "
     "instead of web search: list or search the shelf, fetch one book's "
     "metadata or text, list tags, books by tag, audit for copies and gaps; "
     "add/remove tags (admins). action=chapters lists a book's chapters "
     "(the author's numbering; front matter is not counted). action=find with "
     "query (title and/or author) and text (words or a phrase) scans that one "
     "book's own file, without an index, and returns chapter, part and a passage "
     "around each hit. action=fetch_text with query and chapter (4, 'four' or a "
     "title) finds the book AND returns that one chapter in a single call, no "
     "search first: use it to read a chapter aloud, summarise it, or make "
     "discussion or study questions. A chapter comes one page at a time (about "
     "6,000 characters); a long one says 'part 1 of 3', and part=2 reads the next. "
     "Without a chapter, fetch_text returns the contents and the first page. "
     "When asked what a book says, open it and quote it, never answer from the "
     "contents. If two books match, it names both: ask which. No delete action exists.",
     "payload fields: action, query, text, book_id, path, chapter, part, limit, max_chars, tag, untagged, add_tags, remove_tags."),
    ("LLMInfoRequest", SVC_EXECUTION, "POST", "/execute/llm/info", False,
     "LLM backend info: loaded models, VRAM, Ollama state.",
     "payload fields: (none required)."),
    ("LlmRuntimeStatusQuery", SVC_EXECUTION, "POST", "/execute/llm_runtime_status", False,
     "Read-only live Alpaca/Ollama runtime plus persisted Identity model assignments (assistant/coding/librarian/default and safe model keys). include_available is a bool, default false.",
     "payload fields: include_available."),
    ("ContextSearchRequest", SVC_RAG, "POST", "/rag/search", False,
     "Semantic RAG search over indexed knowledge. collection_name is required; "
     "an omitted collection is rejected rather than guessed. "
     "collection_name=calibre_files searches the user's book library, and is "
     "the right choice for books, authors, sermons or commentaries.",
     "payload fields: query, collection_name, k, tags."),
    ("HAConfigRequest", SVC_EXECUTION, "POST", "/execute/ha_config", False,
     "Read Home Assistant configuration snapshot.",
     "payload fields: action, domain, entity_domain, keyword."),
    ("EntitySearchRequest", SVC_EXECUTION, "POST", "/execute/entity_search", False,
     "Search the home's devices by name/domain/area: reachable ones first, duplicates folded, at most 25. "
     "Not needed before an announcement (AnnouncementRequest finds its own speakers).",
     "payload fields: query, domain, area, state, limit, controllable_only."),
    ("LogbookRequest", SVC_EXECUTION, "POST", "/execute/ha_logbook", False,
     "Query the Home Assistant logbook.",
     "payload fields: entity_id, days."),
    ("HomeEventsQueryRequest", SVC_EXECUTION, "POST", "/execute/home_events", False,
     "Query the device command journal and timeline: who used a device, when, by what means (app, web, widget, voice, HomeKit, automation, API), and whether a change was manual. Returns durations, linked camera clips and caveats such as stuck sensors. Use for 'who opened', 'was X open', 'when did', 'how long', 'did anyone', 'how was X turned on'.",
     "payload fields: entity_id, device, area, query, start, end, days, kind, who, limit. The viewer comes from server-side user context, never from model arguments."),
    ("ExecutionLogRequest", SVC_EXECUTION, "POST", "/execute/logs", False,
     "Fetch SharedLLM service/container logs.",
     "payload fields: service, lines, keyword."),
    ("DocumentBroadcastRequest", SVC_EXECUTION, "POST", "/execute/composite/broadcast", False,
     "Composite broadcast: announcement + displays + lights scene.",
     "payload fields: input_path, entity_id, summary, voice."),
    ("NightModeRequest", SVC_EXECUTION, "POST", "/execute/composite/night_mode", False,
     "Run the night-mode composite scene.",
     "payload fields: lights, climate_entity, sleep_temp, media_entity, media_query."),
    ("TTSRequest", SVC_EXECUTION, "POST", "/execute/tts", False,
     "Text-to-speech synthesis to an audio file.",
     "payload fields: text, voice, storybook, relative_path."),
    ("STTRequest", SVC_EXECUTION, "POST", "/execute/stt/transcribe_workspace", True,
     "Speech-to-text: transcribe an audio file in a workspace.",
     "payload fields: file_path, language, model."),
    ("AudiobookRegenerateRequest", SVC_EXECUTION, "POST", "/execute/audiobook/regenerate", False,
     "Regenerate an audiobook chapter or full book via TTS pipeline.",
     "payload fields: text_files, voice, storybook, output_mp3."),
    ("StorageIndexRequest", SVC_STORAGE, "POST", "/index/full", False,
     "Full storage re-index into RAG.",
     "payload fields: path/volume."),
    ("StorageTextToAudioRequest", SVC_EXECUTION, "POST", "/execute/storage_text_to_audio", False,
     "Narrate a Nextcloud text file to an audio file (Storybook TTS).",
     "payload fields: input_path, output_path, voice, storybook."),
    ("NetworkDeviceScanRequest", SVC_EXECUTION, "POST", "/discovery/network_scan", False,
     "Scan the LAN for devices.",
     "payload fields: subnet, device_type, include_mac."),
    ("ImageEditRequest", SVC_EXECUTION, "POST", "/execute/image_edit", False,
     "Edit an image via the execution image pipeline (img2img). The field is "
     "image_path -- there is no 'image' field, and a wrong key is dropped silently, "
     "so a typo here fails as 'image_path: Field required'.",
     "payload fields: image_path, prompt, face_image_path, output_path, size, model. A face swap needs TWO images: set "
     "image_path to the photo to keep and face_image_path to the photo whose face "
     "should be copied onto it. A swap prompt with no face_image_path is rejected "
     "rather than silently editing only the first image. To put a new scene around "
     "the people in one photo, use image_path alone and instruct the model in the "
     "prompt to keep every face recognisably the same individual; identity is then "
     "held only by instruction, so the result approximates the person rather than "
     "reproducing them exactly. Call AiCapabilitiesRequest first if you need to know "
     "whether a two-image swap is supported here -- do not promise a swap without it."),
    ("AiCapabilitiesRequest", SVC_EXECUTION, "POST", "/execute/ai_capabilities", False,
     "Report which AI tools can actually run right now (image editing, face swap, "
     "face-preserving generate, voice profiles, video). Each entry is available true, "
     "false, or null when it cannot be judged without attempting a real request.",
     "payload fields: (none required). Check this before promising a user an image "
     "or voice capability: a tool can be installed and still unusable, and "
     "'available: null' means unconfirmed rather than working."),
    ("ControlPlaneRequest", SVC_CONTROL_PLANE, "POST", "/api/restart/{service_name}", False,
     "Restart a SharedLLM service via the control plane.",
     "payload fields: service_name (fills the path)."),
    ("PodcastRenderRequest", SVC_EXECUTION, "POST", "/execute/podcast_render", True,
     "Render a two-host podcast (TTS per turn, ducked music bed) into a workspace WAV.",
     "payload fields: script, pair_id, output_path, bed_preset, voice_profiles. The script is speaker-tagged."),
    ("SpeakerIdentifyRequest", SVC_EXECUTION, "POST", "/execute/speaker_identify", True,
     "Identify which family member speaks in a recorded clip, from the voices they enrolled.",
     "payload fields: audio_path, threshold. Threshold is optional; omit to use the default."),
    ("ListVoicesRequest", SVC_EXECUTION, "POST", "/execute/list_voices", False,
     "List enrolled speaker profiles and the curated podcast host pairs.",
     "payload fields: pair_id. Optional; omit to list all."),
    # The four below were dispatched by agent_loop and by the single-turn path
    # from hand-copied rows of their own; listing them here makes this table
    # the one place a tool's route is written down.
    ("OcrRequest", SVC_EXECUTION, "POST", "/execute/ocr", True,
     "Read the text in a workspace image, scanned page or PDF with the vision model "
     "(a PDF with a text layer is read from it; a scanned PDF a few pages per call).",
     "payload fields: image_path, task, start_page. start_page continues a PDF; task is general, document or price_scrape."),
    ("GhRequest", SVC_EXECUTION, "POST", "/execute/gh", True,
     "Run a GitHub CLI (gh) command in the workspace.",
     "payload fields: args, cwd, timeout. args omits the leading 'gh'."),
    ("GitOperationRequest", SVC_EXECUTION, "POST", "/execute/git", True,
     "Git in the workspace: status, diff, add, commit, pull, push, log, branch, checkout.",
     "payload fields: action, path, commit_message, branch."),
    ("WebScraperRequest", SVC_EXECUTION, "POST", "/execute/web_scraper", False,
     "Scrape product or page data from websites with a real browser.",
     "payload fields: query, urls, output_file."),
    ("BrowserAutomationRequest", SVC_EXECUTION, "POST", "/execute/browser", False,
     "Open a real page, click/type through it, and return visible text plus a screenshot.",
     "payload fields: url, actions, screenshot, full_page, timeout_ms."),
    # Mission discipline (R3): gateway-local. No execution endpoint.
    ("MissionObjectivesRequest", SVC_GATEWAY, "POST", "/gateway/local", False,
     "Set the mission's objective checklist at the start of a multi-step mission and update it as you go. "
     "Replaces the whole list (at most 12). A dropped objective needs a note saying why.",
     "payload fields: objectives (list of {id, text, status: pending|in_progress|done|dropped, note})."),
    # Citation-safe quoting: reads the mission's own fetched-source store, so it
    # can never invent code and needs no workspace or network call.
    ("SourceQuoteRequest", SVC_GATEWAY, "POST", "/gateway/local", False,
     "Copy the EXACT lines of a source this mission already fetched, as a ready-to-paste fenced block "
     "plus its citation (url#Lstart-Lend). Use it instead of retyping code from memory; it errors if the "
     "source was never fetched.",
     "payload fields: source (the fetched URL, a fetched file path, or mission://query), then either "
     "start_line and end_line (1-based, inclusive) or find (e.g. 'def _keepalive_loop') with context_lines."),
    ("MissionCompleteRequest", SVC_GATEWAY, "POST", "/gateway/local", False,
     "Finish the mission with a debrief. Accepted only when every objective is done or dropped with a note and "
     "every file you wrote has been linted or tested; a refusal says what is missing. The summary is the answer.",
     "payload fields: summary (what was done), verification (how you checked it, e.g. the test command and result)."),
)


def _studio_rows() -> tuple[tuple, ...]:
    """The Workspace Studio's tools, from the studio's own action table.

    Served by the gateway itself (``SVC_GATEWAY``): the single-turn executor and
    Raven run them in-process as the turn's user (``studio.tools.call``), and the
    external agent reaches the same routes with the caller's own Bearer key.
    """
    from services.gateway.studio import actions as studio_actions
    from services.gateway.studio import tools as studio_tools

    return tuple(
        (
            tool,
            SVC_GATEWAY,
            "POST",
            studio_tools.TOOL_PATHS[tool],
            True,
            studio_actions.ACTIONS[action].description,
            studio_actions.ACTIONS[action].hint,
        )
        for tool, action in studio_tools.TOOL_ACTIONS.items()
    )


_RAVEN_TOOL_TABLE = _RAVEN_TOOL_TABLE + _studio_rows()


# Rows the single-turn path (chat, voice, the workspace composer) must not
# dispatch. Everything else in _RAVEN_TOOL_TABLE is reachable from it.
SINGLE_TURN_EXCLUDED: dict[str, str] = {
    "DeploymentRequest": "deploys and restarts production services; a Raven mission only",
    "IdentityRequest": "returns credential context; never a chat turn's business",
    "IdentityManageRequest": "creates users and API keys; the admin UI only",
    "WorkspaceSettingsUpdateRequest": "a PATCH to a templated path; the single-turn executor only POSTs",
    "ControlPlaneRequest": "the single-turn executor has a dedicated branch for it",
    "StorageListRequest": "no service serves /execute/storage_list; it would always 404",
    "MissionObjectivesRequest": "a Raven mission's own checklist, handled inside the agent loop",
    "MissionCompleteRequest": "ends a Raven mission; handled inside the agent loop",
    "SourceQuoteRequest": "quotes a Raven mission's fetched sources; handled inside the agent loop",
}


#: Rows that only do anything through a home hub (HomeHub or Home Assistant):
#: device control, the hub's entities, logbook, config and to-do lists. While no
#: hub is set up they are not offered to a model (``tool_catalog``,
#: ``get_raven_tool_schemas``, ``hub_tool_guide``); they still route, and answer
#: the shared "no home hub" message if a model names one anyway. Media playback,
#: video and casting stay: they have direct paths that work without a hub.
HUB_TOOLS: frozenset[str] = frozenset({
    "LightControlRequest",
    "NightLightRequest",
    "MediaStatusRequest",
    "ClimateRequest",
    "SecurityRequest",
    "AnnouncementRequest",
    "HAServiceRequest",
    "TodoListRequest",
    "CapabilityIndexRequest",
    "DiscoverySyncRequest",
    "HAConfigRequest",
    "EntitySearchRequest",
    "LogbookRequest",
    "HomeEventsQueryRequest",
    "DocumentBroadcastRequest",
    "NightModeRequest",
    "DropInRequest",
    "VacuumRequest",
})

#: Said in the tool guide in place of the hub tools while no hub is set up.
NO_HUB_TOOLS_NOTICE = (
    "No home hub is set up, so there are no tools for the home's devices (lights, climate, "
    "locks, alarms, announcements, the hub's lists). If asked to control one, say that an admin "
    "can connect HomeHub or Home Assistant in Settings.\n\n"
)


def hub_tools_offered() -> bool:
    """Are the hub tools offered to a model? Only while a home hub is set up.

    Decided from ``services.config``'s startup values, so the answer (and every
    prompt built from it) is fixed for a given configuration, never per request:
    the model server keeps the fixed start of the prompt warm.
    """
    from services import config

    return config.any_home_hub()


def _offered(name: str) -> bool:
    return name not in HUB_TOOLS or hub_tools_offered()


def hub_tool_guide(guide: str) -> str:
    """The single-turn tool guide, without the hub tools' sections while no hub is set up."""
    if hub_tools_offered():
        return guide
    parts = re.split(r"(?m)^(?=#{2,3} )", guide)
    kept = [p for p in parts if not any(p.startswith(f"### {name}") for name in HUB_TOOLS)]
    joined = "".join(kept)
    marker = "## Available Tools"
    if marker in joined:
        return joined.replace(marker, f"{marker}\n\n{NO_HUB_TOOLS_NOTICE.rstrip()}", 1)
    return f"{NO_HUB_TOOLS_NOTICE}{joined}"


_HUB_TOOLS_NORMALIZED: frozenset[str] = frozenset(name.lower() for name in HUB_TOOLS)
_HUB_TOOL_MENTION = re.compile(r"\b(?:" + "|".join(sorted(HUB_TOOLS)) + r")\b", re.IGNORECASE)


def hub_tool_withheld(name: str) -> bool:
    """Is ``name`` (any spelling: ``LightControlRequest``, ``light_control_request``) a hub tool
    that is not offered right now? For an agent that resolves free-form tool names itself."""
    normalized = re.sub(r"[\s_]+", "", name or "").lower()
    return normalized in _HUB_TOOLS_NORMALIZED and not hub_tools_offered()


def names_withheld_hub_tool(text: str) -> bool:
    """Does ``text`` (a lesson, a line of guidance) name a hub tool that is not offered right now?"""
    return not hub_tools_offered() and bool(_HUB_TOOL_MENTION.search(text or ""))


def hub_tool_prompt(prompt: str) -> str:
    """A free-form agent prompt (Raven's) without the lines that name a hub tool, while no hub is set up.

    Raven's instructions are prose, not the guide's one-section-per-tool layout, so the
    unit removed is the line. The notice saying why goes at the end, once. Unchanged
    while a hub is set up, and the same text every time for a given configuration.
    """
    if hub_tools_offered():
        return prompt
    kept = "".join(line for line in prompt.splitlines(keepends=True) if not _HUB_TOOL_MENTION.search(line))
    notice = NO_HUB_TOOLS_NOTICE.strip()
    if notice in kept:
        return kept
    return f"{kept.rstrip()}\n\n{notice}"


def single_turn_tools() -> dict[str, tuple[str, str]]:
    """``{normalized name: (service, path)}`` for every single-turn tool.

    The single-turn executor used to keep its own copy of this table. It drifted:
    twelve tools (speech-to-text, OCR's siblings, podcasts, image edits) were
    never copied over, the LLM-info path pointed at a route that does not exist,
    and the storage re-index was sent to the wrong service.
    """
    return {
        name.lower(): (service, path)
        for name, service, method, path, *_rest in _RAVEN_TOOL_TABLE
        if name not in SINGLE_TURN_EXCLUDED and method == "POST" and "{" not in path
    }


def tool_catalog(exclude: set[str] | None = None) -> str:
    """One line per single-turn tool, from the same rows that route them.

    ``exclude`` (lower-case names) leaves out tools the caller already describes
    elsewhere, such as the ones the single-turn guide documents in full.
    """
    skip = exclude or set()
    lines = []
    for name, _svc, method, path, _ws, desc, hint in _RAVEN_TOOL_TABLE:
        if name in SINGLE_TURN_EXCLUDED or method != "POST" or "{" in path:
            continue
        if name.lower() in skip or not _offered(name):
            continue
        lines.append(f"- {name}: {desc} {hint}")
    return "\n".join(lines)


def get_raven_tool_schemas() -> list[dict]:
    """Build OpenAI ``tools`` schemas for the full Raven action surface."""
    schemas: list[dict] = []
    for name, _svc, _method, _path, requires_ws, desc, hint in _RAVEN_TOOL_TABLE:
        if not _offered(name):
            continue
        props: dict = {
            "payload": {
                "type": "object",
                "description": f"Raven-style fields for {name}. {hint}",
            }
        }
        required: list[str] = ["payload"]
        if requires_ws:
            props["workspace_id"] = {
                "type": "string",
                "description": "Target workspace id.",
            }
            required.append("workspace_id")
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": f"[Raven] {desc} Pass arguments as `payload` using Raven's native field names. {hint}",
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "required": required,
                },
            },
        })
    schemas.extend(_delegation_schemas())
    return schemas


#: Cross-harness delegation tools (services/gateway/harness_bridge.py). They
#: are not HTTP rows in ``_RAVEN_TOOL_TABLE``: the bridge is the only place
#: allowed to fan a call out, and it must receive the caller's own credentials.
DELEGATION_TOOL_SCHEMAS: tuple[dict, ...] = (
    {
        "name": "DelegateRavenRequest",
        "description": (
            "Start a longer autonomous Raven mission in the background and return immediately. "
            "Use when the work needs many steps, files, or verification; do not use for a quick answer."
        ),
        "properties": {
            "goal": {"type": "string", "description": "The concrete outcome Raven should achieve."},
            "workspace_id": {"type": "string", "description": "Optional workspace to work in."},
            "context_summary": {"type": "string", "description": "Compact context Raven needs, max ~1500 chars."},
            "notify_on_complete": {"type": "boolean", "description": "Notify when the mission finishes."},
            "model": {"type": "string", "description": "Optional coding model override."},
        },
        "required": ["goal"],
    },
    {
        "name": "DelegateWorkspaceRequest",
        "description": (
            "Ask another workspace to do one bounded task. Returns the answer, or a queued "
            "acknowledgement when async_mode is true."
        ),
        "properties": {
            "workspace_id": {"type": "string", "description": "Workspace to run the task in."},
            "prompt": {"type": "string", "description": "The task to perform."},
            "mode": {"type": "string", "enum": ["single_task", "librarian", "raven", "auto"]},
            "async_mode": {"type": "boolean", "description": "Return immediately and notify later."},
        },
        "required": ["workspace_id", "prompt"],
    },
    {
        "name": "DelegateLookupRequest",
        "description": (
            "Fast, strictly read-only household/RAG lookup (calendar, weather, location, HA state, "
            "knowledge). Use instead of pulling household tools into a coding harness."
        ),
        "properties": {
            "query": {"type": "string", "description": "What to look up."},
            "domain": {"type": "string", "description": "Optional hint such as calendar or home."},
        },
        "required": ["query"],
    },
    {
        "name": "DelegateSubagentRequest",
        "description": (
            "Run a read-only Explorer/Verifier subagent in an isolated context and return one "
            "condensed findings summary. Never writes files or runs mutating commands."
        ),
        "properties": {
            "question": {"type": "string", "description": "What to investigate or verify."},
            "workspace_id": {"type": "string", "description": "Optional workspace to inspect."},
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional starting files/directories.",
            },
            "max_turns": {"type": "integer", "minimum": 1, "maximum": 6},
        },
        "required": ["question"],
    },
    {
        "name": "DelegateNotifyRequest",
        "description": (
            "Send a completion/update notice to the current user (admins may target another user). "
            "Never use it to escalate permissions."
        ),
        "properties": {
            "message": {"type": "string", "description": "Notice body."},
            "title": {"type": "string", "description": "Notice title."},
            "target_user": {"type": "string", "description": "Admin-only alternate recipient."},
            "link": {"type": "string", "description": "Optional in-app deep link."},
            "mission_id": {"type": "integer", "description": "Related Raven mission id."},
        },
        "required": ["message"],
    },
    {
        "name": "DelegateCuratorRequest",
        "description": (
            "Work with Alpaca Curator on strictly NON-PRIVATE dev, coding, test, research, or homelab ops "
            "(free hosted models, privacy='dev'): submit focused <=3-point briefs, inspect health/list/status/events/review, "
            "steer a running job with a message, continue a finished/rejected job, or cancel a broken duplicate. "
            "NEVER use for private, personal, family, health, financial, sermon/pastoral, "
            "credential, or .env tasks (keep those 100% local)."
        ),
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["submit", "status", "list", "events", "health", "review", "message", "continue", "cancel", "sessions"],
                "description": (
                    "Operation: 'health' (Curator health/overview/providers), 'list' recent jobs, "
                    "'status' or 'events' or 'review' for one job_id, 'submit' a new non-private job, "
                    "'message' to steer a running job, 'continue' to follow up on a job, 'cancel' a job, "
                    "or 'sessions' to read a harness's earlier session history (pass 'harness'; add "
                    "'session_id' to fetch one session's content)."
                ),
            },
            "worktree": {
                "type": "string",
                "description": "Curator worktree name or /app/data/curator/worktrees/<name> path (required for submit).",
            },
            "title": {
                "type": "string",
                "description": "Short human-readable job title (optional for submit).",
            },
            "brief": {
                "type": "string",
                "description": "Self-contained non-private brief (at most 3 concrete points + verification command; required for submit/continue).",
            },
            "kind": {
                "type": "string",
                "enum": ["backend_agentic", "frontend_ui", "review", "research"],
                "description": "Curator job kind (default 'backend_agentic').",
            },
            "priority": {
                "type": "integer",
                "minimum": 1,
                "maximum": 9,
                "description": "Curator priority 1 (highest) to 9 (default 2).",
            },
            "harness": {
                "type": "string",
                "enum": ["opencode", "pi", "claude-code", "codex", "antigravity"],
                "description": "Optional Curator harness override (leave unset to use Curator's default routing).",
            },
            "job_id": {
                "type": "string",
                "description": "Curator job id (required for status, events, review, message, continue, cancel).",
            },
            "text": {
                "type": "string",
                "description": "Guidance/steering note text (required for operation='message').",
            },
            "delivery": {
                "type": "string",
                "enum": ["queue", "steer"],
                "description": "How to deliver a job message: 'queue' (default) or 'steer'.",
            },
            "reason": {
                "type": "string",
                "description": "Reason when cancelling a job (optional for operation='cancel').",
            },
            "state": {
                "type": "string",
                "description": "Optional job state filter for operation='list' (e.g. 'running', 'queued', 'awaiting_review').",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "description": "Max items to return for operation='list' or 'events'.",
            },
            "after": {
                "type": "integer",
                "minimum": 0,
                "description": "Return events after this sequence number for operation='events'.",
            },
            "is_non_private_confirmed": {
                "type": "boolean",
                "description": "Must be true for submit/continue to confirm zero private/personal/secret data.",
            },
        },
        "required": ["operation"],
    },
)


def _delegation_schemas() -> list[dict]:
    schemas: list[dict] = []
    for spec in DELEGATION_TOOL_SCHEMAS:
        schemas.append({
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": f"[Raven] {spec['description']} Pass arguments inside `payload`.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "payload": {
                            "type": "object",
                            "description": f"Fields for {spec['name']}.",
                            "properties": spec["properties"],
                            "required": spec["required"],
                        }
                    },
                    "required": ["payload"],
                },
            },
        })
    return schemas


# ---------------------------------------------------------------------------
# Knowledge sources: where the model fetches information on demand.
#
# Nothing here is preloaded into a prompt. The knowledge map (knowledge_map.py)
# lists each enabled source with the existing tool that reads it, so a question
# that needs one is answered by calling that tool instead of by the dozens of
# "just in case" retrieval hits every turn used to carry (a verse-of-the-day
# question arrived with 45 device, capability and lesson rows, none of them used).
# Each source points at a tool that already exists: a new source is a new row
# here, not a new tool.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KnowledgeSource:
    """One place information lives, and the exact call that reads it."""

    key: str
    holds: str
    tool: str
    #: The call to copy, as the JSON the model emits.
    example: str
    #: Only while a home hub is set up (see ``hub_tools_offered``).
    needs_hub: bool = False
    #: Listed only for admins (operations data a household member has no use for).
    admin_only: bool = False


#: ContextSearchRequest's result size. Three good hits answer a household question;
#: fifteen bury it (and the model is told it may ask for more, up to the max).
KNOWLEDGE_SEARCH_DEFAULT_K = 3
KNOWLEDGE_SEARCH_MAX_K = 8

KNOWLEDGE_SOURCES: tuple[KnowledgeSource, ...] = (
    KnowledgeSource(
        "home_devices", "the home's devices and rooms: names, areas and their live state",
        "EntitySearchRequest", '{"tool": "EntitySearchRequest", "query": "porch light"}', needs_hub=True,
    ),
    KnowledgeSource(
        "lists", "the home's to-do and shopping lists",
        "TodoListRequest", '{"tool": "TodoListRequest", "action": "list"}', needs_hub=True,
    ),
    KnowledgeSource(
        "capabilities", "what Jarvis can do: its features, tools and the CLI programs it has",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "system_capabilities", "query": "..."}',
    ),
    KnowledgeSource(
        "lessons", "lessons learned from past work: fixes, rules and mistakes not to repeat",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "system_learnings", "query": "..."}',
    ),
    KnowledgeSource(
        "files", "the family's Nextcloud files, notes and recipes (search, then read one with StorageFileReadRequest)",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "nextcloud_files", "query": "..."}',
    ),
    KnowledgeSource(
        "user_facts", "facts and preferences remembered about the person asking",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "user_facts", "query": "..."}',
    ),
    KnowledgeSource(
        "conversation_memory", "recent intercom transcripts and spoken exchanges",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "conversation_memory", "query": "..."}',
    ),
    KnowledgeSource(
        "books", "the family's book library: passages from books, sermons and commentaries",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "calibre_files", "query": "..."}',
    ),
    KnowledgeSource(
        "bible", "Bible text, verse search, study notes and the verse of the day",
        "BibleRequest", '{"tool": "BibleRequest", "action": "votd"}',
    ),
    KnowledgeSource(
        "calendar", "the family calendar: what is next, events on a day",
        "CalendarRequest", '{"tool": "CalendarRequest", "action": "read"}',
    ),
    KnowledgeSource(
        "chores", "the family chore chart: who has what today",
        "ChoreRequest", '{"tool": "ChoreRequest", "action": "list"}',
    ),
    KnowledgeSource(
        "timers", "running timers, alarms and reminders",
        "TimerRequest", '{"tool": "TimerRequest", "action": "list"}',
    ),
    KnowledgeSource(
        "places", "where family members are, saved places, distances and travel times",
        "LocationRequest", '{"tool": "LocationRequest", "user": "me"}',
    ),
    KnowledgeSource(
        "garden", "the garden: what needs care, what is ready to harvest, pantry progress",
        TOOL_GARDEN_SUMMARY, '{"tool": "garden_summary"}',
    ),
    KnowledgeSource(
        "notes", "the person's notes",
        "NoteRequest", '{"tool": "NoteRequest", "action": "list"}',
    ),
    KnowledgeSource(
        "web", "anything current or outside the household",
        "WebSearchRequest", '{"tool": "WebSearchRequest", "query": "..."}',
    ),
    KnowledgeSource(
        "missions", "past Raven missions: what they did and how they failed",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "mission_history", "query": "..."}',
        admin_only=True,
    ),
    KnowledgeSource(
        "network", "Docker containers, services, ports and addresses on the network",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "network_topology", "query": "..."}',
        admin_only=True,
    ),
    KnowledgeSource(
        "alerts", "recent device, sensor and service alerts",
        "ContextSearchRequest",
        '{"tool": "ContextSearchRequest", "collection_name": "telemetry_alerts", "query": "..."}',
        admin_only=True,
    ),
)

#: Operations tools: listed in the knowledge map only for admins. Listing is all this
#: decides; each service still enforces its own permissions on a call.
ADMIN_TOOLS: frozenset[str] = frozenset({
    "CapabilityIndexRequest", "ControlPlaneRequest", "DeploymentRequest", "DiscoverySyncRequest",
    "DockerComposeRequest", "DockerLogsRequest", "ExecutionLogRequest", "HAConfigRequest",
    "LLMInfoRequest", "NetworkDeviceScanRequest", "RedisInspectRequest", "StorageIndexRequest",
    "SystemLearningRequest", "VolumeInventoryRequest",
})

#: Registered tools the knowledge map deliberately leaves out, with the reason. Every
#: other tool must appear in it (test_knowledge_map.py), so a new tool is never invisible.
MAP_INTERNAL: dict[str, str] = {
    "IdentityRequest": "returns credential context; no chat turn or mission should ask for it",
    "IdentityManageRequest": "creates users and API keys; the admin UI only",
    "JarvisEventsQuery": "Jarvis's own events query; taught in the tool guide, not a knowledge source",
    "LlmRuntimeStatusQuery": "Live Alpaca runtime and Identity model assignments; taught in the tool guide.",
    "StorageListRequest": "no service serves /execute/storage_list; listing it would invite a 404",
    "WorkspaceSettingsUpdateRequest": "a PATCH to a templated path the single-turn executor cannot send",
    TOOL_GH: "external OpenAI-tools name for GhRequest, which the map lists",
    TOOL_GIT: "external OpenAI-tools name for GitOperationRequest, which the map lists",
    TOOL_WRITE_FILE: "external OpenAI-tools name for WorkspaceFileWriteRequest, which the map lists",
    TOOL_IMAGE_GENERATE: "external clients only; chat and Raven make pictures with StudioImageRequest",
    TOOL_IMAGE_EDIT: "external OpenAI-tools name for ImageEditRequest, which the map lists",
    TOOL_LIST_IMAGE_MODELS: "external clients only",
    TOOL_RAVEN_MISSION: "external OpenAI-tools name for RavenMissionRequest, which the map lists",
    TOOL_WEBSCRAPER: "external OpenAI-tools name for WebScraperRequest, which the map lists",
    TOOL_OCR: "external OpenAI-tools name for OcrRequest, which the map lists",
    TOOL_WORKSPACE_EXPOSE_PORT: "Raven's protocol prompt documents it; chat cannot publish ports",
    TOOL_PODCAST_RENDER: "external OpenAI-tools name for PodcastRenderRequest, which the map lists",
    TOOL_SPEAKER_IDENTIFY: "external OpenAI-tools name for SpeakerIdentifyRequest, which the map lists",
    TOOL_LIST_VOICES: "external OpenAI-tools name for ListVoicesRequest, which the map lists",
    TOOL_GARDEN_RECIPE_MATCHES: "external clients only; served by gateway routes that need the caller's key",
    TOOL_GARDEN_PRESERVATION_GUIDE: "external clients only; served by gateway routes that need the caller's key",
    TOOL_GARDEN_PLAN_SUGGEST: "external clients only; served by gateway routes that need the caller's key",
}

#: Garden tools the single-turn path runs in-process (garden_assist), as the turn's user.
SINGLE_TURN_GARDEN_TOOLS: dict[str, str] = {
    TOOL_GARDEN_SUMMARY: _GARDEN_SUMMARY_TOOL["function"]["description"],
    TOOL_GARDEN_LOG_CARE: _GARDEN_LOG_CARE_TOOL["function"]["description"],
    TOOL_GARDEN_LOG_HARVEST: _GARDEN_LOG_HARVEST_TOOL["function"]["description"],
}

#: Tools only the single-turn path runs, with their one-line purpose (no Raven row).
SINGLE_TURN_ONLY_DESCRIPTIONS: dict[str, str] = {
    "RavenMissionRequest": "Send a long job (a build, a research task, a multi-step fix) to Raven as a background mission.",
    "LocationRequest": "Where a family member is, how fast they are going, how long until they get somewhere, nearby places.",
}


def knowledge_sources(*, is_admin: bool, offered: set[str] | None = None) -> list[KnowledgeSource]:
    """The sources a caller may read, in the table's order.

    ``offered`` (tool names) drops a source whose tool the caller's path cannot run.
    Decided from startup configuration and the role, never per request.
    """
    out = []
    for src in KNOWLEDGE_SOURCES:
        if src.needs_hub and not hub_tools_offered():
            continue
        if src.admin_only and not is_admin:
            continue
        if offered is not None and src.tool not in offered:
            continue
        out.append(src)
    return out


# ---------------------------------------------------------------------------
# Freshness: how long a tool's result may be reused (tool_cache.py).
#
# Declared here, per tool and per reading action, never guessed. Four classes:
#   live    never reused beyond the request: device states, locks, presence,
#           timers, anything that acts, anything safety-related
#   short   seconds to minutes (TOOL_CACHE_SHORT_S)
#   daily   until local midnight
#   static  rarely changes (TOOL_CACHE_STATIC_S): Bible text, capability
#           descriptions, past lessons, book text
# A tool absent from FRESHNESS, an action a row does not list, and every action
# that changes something are live: the safe answer is always "ask the source".
# ---------------------------------------------------------------------------

LIVE, SHORT, DAILY, STATIC = "live", "short", "daily", "static"
FRESHNESS_CLASSES: tuple[str, ...] = (LIVE, SHORT, DAILY, STATIC)


@dataclass(frozen=True)
class Freshness:
    """How long one tool's reads stay good, and what its writes make stale."""

    #: Class for a call with no action field (WebSearchRequest has none).
    default: str = LIVE
    #: Reading actions and their class. Any other action is live and counts as a write.
    reads: dict[str, str] = field(default_factory=dict)
    #: ContextSearchRequest: class by collection.
    by_collection: dict[str, str] = field(default_factory=dict)
    #: The same for every member of the household (no user's data in it), so one
    #: fetch may serve everyone. False keeps every entry to its own user.
    household_public: bool = False
    #: What this tool's data is about. A write to any tool with a tag drops every
    #: cached read carrying it; events (an index rebuild) drop them too.
    tags: tuple[str, ...] = ()


#: Collections that hold the same rows for everyone are not marked public: a RAG
#: search filters by the asking user, so each user keeps their own entry.
_COLLECTION_TAGS: dict[str, str] = {
    "system_capabilities": "capabilities",
    "system_learnings": "lessons",
    "nextcloud_files": "files",
    "calibre_files": "library",
    "user_facts": "user_facts",
    "conversation_memory": "intercom",
    "mission_history": "missions",
    "network_topology": "network",
    "telemetry_alerts": "alerts",
    HOME_DEVICES_COLLECTION: "devices",
}

FRESHNESS: dict[str, Freshness] = {
    "BibleRequest": Freshness(
        reads={"votd": DAILY, "read": STATIC, "search": STATIC, "study_notes": STATIC, "catalogue": STATIC},
        household_public=True, tags=("bible",),
    ),
    "CalibreRequest": Freshness(
        reads={"list": DAILY, "search": DAILY, "get_book": STATIC, "chapters": STATIC, "find": STATIC,
               "fetch_text": STATIC, "tags": DAILY, "by_tag": DAILY, "audit": DAILY},
        tags=("library",),
    ),
    "ContextSearchRequest": Freshness(
        by_collection={
            "system_capabilities": STATIC, "system_learnings": STATIC, "calibre_files": STATIC,
            "nextcloud_files": DAILY, "user_facts": SHORT, "conversation_memory": SHORT,
            "mission_history": SHORT, "network_topology": SHORT,
            # Alerts and the device index describe the house as it is now.
            "telemetry_alerts": LIVE, HOME_DEVICES_COLLECTION: LIVE,
        },
    ),
    "CalendarRequest": Freshness(reads={"read": SHORT, "list": SHORT}, tags=("calendar",)),
    "ChoreRequest": Freshness(reads={"list": SHORT, "checks": SHORT}, tags=("chores",)),
    "NoteRequest": Freshness(reads={"list": SHORT, "read": SHORT}, tags=("notes",)),
    "AudiobookshelfRequest": Freshness(
        reads={"libraries": DAILY, "list": SHORT, "search": SHORT, "get_book": DAILY}, tags=("audiobooks",),
    ),
    "WebSearchRequest": Freshness(default=SHORT),
    "WebReadRequest": Freshness(default=SHORT),
    "StorageFileReadRequest": Freshness(default=SHORT, tags=("files",)),
    "ListVoicesRequest": Freshness(default=DAILY, tags=("voices",)),
    "AiCapabilitiesRequest": Freshness(default=SHORT, tags=("capabilities",)),
    TOOL_GARDEN_SUMMARY: Freshness(default=SHORT, tags=("garden",)),
}

#: What a write through each tool makes stale, beyond the tool's own tags.
WRITE_INVALIDATES: dict[str, tuple[str, ...]] = {
    TOOL_GARDEN_LOG_CARE: ("garden",),
    TOOL_GARDEN_LOG_HARVEST: ("garden",),
    "StorageFileWriteRequest": ("files",),
    "StorageIndexRequest": ("files", "library"),
    "SystemLearningRequest": ("lessons",),
    "CapabilityIndexRequest": ("capabilities", "devices"),
    "DiscoverySyncRequest": ("devices",),
    "MealPlanRequest": ("files", "notes"),
    "TodoListRequest": ("lists",),
    "TimerRequest": ("timers",),
}


def freshness_of(tool: str, payload: dict | None) -> tuple[str, bool, tuple[str, ...], bool]:
    """``(class, household_public, tags, is_write)`` for one call.

    Fail safe: an unknown tool, an unlisted action and an unknown collection are live.
    """
    payload = payload if isinstance(payload, dict) else {}
    spec = FRESHNESS.get(tool)
    invalidates = WRITE_INVALIDATES.get(tool, ())
    if spec is None:
        return LIVE, False, invalidates, bool(invalidates)
    if spec.by_collection:
        coll = str(payload.get("collection_name") or "")
        tag = _COLLECTION_TAGS.get(coll)
        return spec.by_collection.get(coll, LIVE), False, ((tag,) if tag else ()), False
    action = ""
    for key in ("action", "sub_action", "device_action"):
        val = str(payload.get(key) or "").strip().lower()
        if val and val != tool.lower():
            action = val
            break
    if not spec.reads:
        return spec.default, spec.household_public, spec.tags, False
    if not action:
        return LIVE, False, spec.tags, False
    if action in spec.reads:
        return spec.reads[action], spec.household_public, spec.tags, False
    return LIVE, False, tuple(dict.fromkeys(spec.tags + invalidates)), True


@dataclass
class ResolvedToolCall:
    """A tool call resolved to a concrete service request."""

    method: str
    service: str
    path: str
    json: dict
    requires_workspace: bool = False


def resolve_tool_call(
    name: str,
    arguments: dict[str, Any],
    *,
    workspace_id: str | None = None,
    user_context: dict[str, Any] | None = None,
) -> ResolvedToolCall:
    """Map a model-emitted tool call to the concrete execution-service request.

    ``workspace_id``/``user_context`` supplied by the proxy override (or fill in)
    values from the model's ``arguments`` so external clients don't need to know
    the internal credential plumbing.
    """
    uc: dict[str, Any] = dict(user_context or {"user": "default", "is_admin": True})
    ws = workspace_id or arguments.get("workspace_id")

    if name == TOOL_GH:
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/gh",
            json={
                "user_context": uc,
                "workspace_id": ws,
                "args": list(arguments.get("args", [])),
                "cwd": arguments.get("cwd", "."),
                "timeout": int(arguments.get("timeout", 120)),
            },
            requires_workspace=True,
        )

    if name == TOOL_GIT:
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/git",
            json={
                "user_context": uc,
                "workspace_id": ws,
                "action": arguments.get("action", "status"),
                "path": arguments.get("path", "."),
                "commit_message": arguments.get("commit_message"),
                "branch": arguments.get("branch", "microservices"),
            },
            requires_workspace=True,
        )

    if name == TOOL_WRITE_FILE:
        return ResolvedToolCall(
            method="POST",
            service=SVC_WORKSPACE,
            path="/files/write",
            json={
                "workspace_id": ws,
                "relative_path": arguments.get("relative_path"),
                "content": arguments.get("content"),
                "user_context": uc,
            },
            requires_workspace=True,
        )

    if name == TOOL_IMAGE_GENERATE:
        from services.gateway.studio_assets import forbidden_reason

        _reserved = forbidden_reason(arguments.get("model"), arguments.get("lora"))
        if _reserved:
            raise ValueError(f"Tool {name}: {_reserved}")
        return ResolvedToolCall(
            method="POST",
            service=SVC_ALPACA_SD,
            path="/v1/images/generations",
            json={
                "prompt": arguments.get("prompt"),
                # Left out, the model host uses its own picture model.
                **({"model": arguments["model"]} if arguments.get("model") else {}),
                "size": arguments.get("size", "512x512"),
                "n": int(arguments.get("n", 1)),
            },
        )

    if name == TOOL_IMAGE_EDIT:
        from services.gateway.studio_assets import forbidden_reason

        _reserved = forbidden_reason(arguments.get("model"), arguments.get("lora"))
        if _reserved:
            raise ValueError(f"Tool {name}: {_reserved}")
        return ResolvedToolCall(
            method="POST",
            service=SVC_ALPACA_SD,
            path="/v1/images/edits",
            json={
                "prompt": arguments.get("prompt"),
                "image": arguments.get("image"),
                "model": arguments.get("model"),
            },
        )

    # --- Garden (docs/PLANT_CARE.md, Phase 7) -------------------------------
    # Every garden tool goes through the gateway's own routes, so the caller's
    # verified identity and the Garden's role checks apply exactly as in the UI.
    if name == TOOL_GARDEN_SUMMARY:
        return ResolvedToolCall(method="GET", service=SVC_GATEWAY, path="/api/garden/assistant/summary", json={})

    if name == TOOL_GARDEN_LOG_CARE:
        payload = {
            "target": arguments.get("target"),
            "action": arguments.get("action") or "water",
            "still_damp": bool(arguments.get("still_damp")),
            "source": "voice",
        }
        if arguments.get("postpone_days") is not None:
            payload["postpone_days"] = arguments.get("postpone_days")
        return ResolvedToolCall(
            method="POST", service=SVC_GATEWAY, path="/api/garden/assistant/log-care", json=payload
        )

    if name == TOOL_GARDEN_LOG_HARVEST:
        return ResolvedToolCall(
            method="POST",
            service=SVC_GATEWAY,
            path="/api/garden/assistant/log-harvest",
            json={
                "target": arguments.get("target"),
                "quantity": arguments.get("quantity"),
                "unit": arguments.get("unit") or "lb",
                "disposition": arguments.get("disposition") or "fresh",
                "notes": arguments.get("notes"),
            },
        )

    if name == TOOL_GARDEN_RECIPE_MATCHES:
        return ResolvedToolCall(method="GET", service=SVC_GATEWAY, path="/api/garden/recipes/matches", json={})

    if name == TOOL_GARDEN_PRESERVATION_GUIDE:
        return ResolvedToolCall(method="GET", service=SVC_GATEWAY, path="/api/garden/preservation/advice", json={})

    if name == TOOL_GARDEN_PLAN_SUGGEST:
        return ResolvedToolCall(
            method="GET", service=SVC_GATEWAY, path="/api/garden/assistant/plan-context", json={}
        )

    if name == TOOL_LIST_IMAGE_MODELS:
        return ResolvedToolCall(  # model list filtering happens in the gateway route
            method="GET",
            service=SVC_ALPACA_SD,
            path="/v1/images/models",
            json={},
        )

    if name == TOOL_RAVEN_MISSION:
        return ResolvedToolCall(
            method="POST",
            service=SVC_GATEWAY,
            path="/api/raven/missions",
            json={
                "query": arguments.get("mission", ""),
                "workspace_id": arguments.get("workspace_id"),
            },
        )

    if name == TOOL_PODCAST_RENDER:
        # Workspace-scoped: the rendered WAV lands in the mission workspace, so
        # a later step (index it, read it, hand the path to a human) can find it
        # without Raven having to remember a temp filename.
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/podcast_render",
            json={
                "workspace_id": ws,
                "user_context": uc,
                "script": arguments.get("script"),
                "pair_id": arguments.get("pair_id"),
                "output_path": arguments.get("output_path"),
                "bed_preset": arguments.get("bed_preset"),
                "voice_profiles": arguments.get("voice_profiles") or {},
            },
            requires_workspace=True,
        )

    if name == TOOL_SPEAKER_IDENTIFY:
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/speaker_identify",
            json={
                "workspace_id": ws,
                "user_context": uc,
                "audio_path": arguments.get("audio_path"),
                "threshold": arguments.get("threshold"),
            },
            requires_workspace=True,
        )

    if name == TOOL_LIST_VOICES:
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/list_voices",
            json={
                "user_context": uc,
                "pair_id": arguments.get("pair_id"),
            },
        )

    if name == TOOL_WEBSCRAPER:
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/web_scraper",
            json={
                "user_context": uc,
                "query": arguments.get("query", ""),
                "urls": list(arguments.get("urls", ["ebay", "amazon", "newegg"])),
                "browser_engine": arguments.get("browser_engine"),
                "headless": bool(arguments.get("headless", True)),
                "mobile": bool(arguments.get("mobile", False)),
            },
        )

    if name == TOOL_OCR:
        return ResolvedToolCall(
            method="POST",
            service=SVC_EXECUTION,
            path="/execute/ocr",
            json={
                "user_context": uc,
                "workspace_id": ws,
                "image_path": arguments.get("image_path"),
                "task": arguments.get("task", "general"),
            },
            requires_workspace=True,
        )

    if name in (TOOL_WORKSPACE_EXPOSE_PORT, "workspace_expose_port", "expose_port", "port_expose"):
        return ResolvedToolCall(
            method="POST",
            service=SVC_WORKSPACE,
            path="/ports/expose",
            json={
                "workspace_id": ws,
                "container_port": int(arguments.get("container_port") or arguments.get("port") or 8000),
                "host_port": int(arguments.get("host_port")) if arguments.get("host_port") else None,
            },
            requires_workspace=True,
        )

    # Jarvis's own recent events: the journal lives in telemetry.
    if name == TOOL_JARVIS_EVENTS_QUERY:
        body: dict[str, Any] = {
            "kind": str(arguments.get("kind") or "any").strip() or "any",
            "since": arguments.get("since"),
            "until": arguments.get("until"),
            "person": arguments.get("person"),
            "game": arguments.get("game"),
            "q": arguments.get("q"),
            "category": arguments.get("category"),
            "failed_only": bool(arguments.get("failed_only")),
            "limit": int(arguments.get("limit") or 50),
            "user": str(uc.get("user") or "default").strip(),
            "is_admin": bool(uc.get("is_admin")),
        }
        # Drop empty optional fields so telemetry's existing behavior stays clean.
        body = {k: v for k, v in body.items() if v not in (None, "", False) or k in {"failed_only", "is_admin"}}
        return ResolvedToolCall(
            method="POST",
            service=SVC_TELEMETRY,
            path="/api/telemetry/events",
            json=body,
            requires_workspace=False,
        )

    # Generic Raven-action branch: every entry in _RAVEN_TOOL_TABLE resolves
    # here. Raven-style `payload` fields pass straight through (execution
    # schemas ignore unknown extras), with user_context/workspace_id injected.
    norm_target = re.sub(r'[\s_]+', '', name).lower()
    norm_target_noreq = norm_target[:-7] if norm_target.endswith("request") else norm_target
    raven_entry = next(
        (
            e for e in _RAVEN_TOOL_TABLE
            if e[0] == name
            or re.sub(r'[\s_]+', '', e[0]).lower() == norm_target
            or (re.sub(r'[\s_]+', '', e[0]).lower()[:-7] if re.sub(r'[\s_]+', '', e[0]).lower().endswith("request") else re.sub(r'[\s_]+', '', e[0]).lower()) == norm_target_noreq
        ),
        None,
    )
    if raven_entry is not None:
        _, service, method, path, requires_ws, _, _ = raven_entry
        payload = arguments.get("payload")
        if not isinstance(payload, dict):
            # Tolerate models that inline Raven fields at the top level.
            payload = {k: v for k, v in arguments.items() if k != "workspace_id"}
        body: dict[str, Any] = {"user_context": uc}
        if ws:
            body["workspace_id"] = ws
        body.update(payload)
        # Substitute {placeholders} in the path from payload/arguments.
        for key in ("workspace_id", "service_name"):
            if f"{{{key}}}" in path:
                val = ws if key == "workspace_id" else payload.get(key) or arguments.get(key)
                if val is None:
                    raise ValueError(f"Tool {name} requires '{key}' for path {path}")
                path = path.replace(f"{{{key}}}", str(val))
        if requires_ws and not ws:
            raise ValueError(f"Tool {name} requires workspace_id")
        return ResolvedToolCall(
            method=method,
            service=service,
            path=path,
            json=body,
            requires_workspace=requires_ws,
        )

    raise ValueError(f"Unknown SharedLLM tool: {name}")

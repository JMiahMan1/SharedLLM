"""VL -> LLM prompt generator for Private Gallery / Beloved AI video clips.

Two-step pipeline (100% in-memory, zero disk writes, zero logging of private
photo descriptions or prompts):
1. Vision pass: describes each ordered photo concisely (subject, pose, clothing,
   expression, lighting, setting, camera framing). Tries the configured
   multimodal assistant model first for GPU speed and falls back cleanly to
   ``vision_ocr_model`` if the assistant model does not accept images.
2. LLM stitching pass: reads the ordered photo descriptions, mode
   (``reference`` or ``keyframes``), and the user's written direction (the
   scene or moment they want to recreate), then synthesizes a realistic
   LTX-2.5 scene prompt that bridges visual gaps naturally, matches a sensible
   total clip duration, and returns 3 editable creative direction presets.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
from typing import Any

import aiohttp

log = logging.getLogger("gateway.video_prompt")

# Keep the whole two-pass prompt idea call inside the UI request budget even
# when models are busy: vision descriptions run concurrently, each call is
# bounded, and the synthesis call has its own shorter timeout with a clean
# fallback prompt if it fails.
_VISION_TIMEOUT_S = 35.0
_VISION_PHASE_TIMEOUT_S = 80.0
_VISION_CONCURRENCY = 3
_LLM_TIMEOUT_S = 70.0
_MIN_SECONDS = 1
_MAX_SECONDS = 10

# Long multi-photo scenes need room for a full 3-5 sentence prompt plus three
# editable direction presets in one JSON reply; a small budget cut the prompt
# off mid-sentence.
_PROMPT_MAX_CHARS = 1400
_PROMPT_MAX_TOKENS = 1600

# How expressive the suggested scenes should be. These guide the prompt writer;
# the same married-couple and two-person rules apply at every level.
_DEFAULT_ROMANCE_LEVEL_NAMES: dict[int, str] = {
    1: "Gentle moment",
    2: "Playful moment",
    3: "Warm moment",
    4: "Tender moment",
    5: "Close moment",
    6: "Quiet moment",
}

_DEFAULT_ROMANCE_LEVELS: dict[int, str] = {
    1: (
        "Keep the scene warm and gentle: holding hands, relaxed posture, natural expressions, comfortable clothing, "
        "and the setting clearly described."
    ),
    2: (
        "Keep the scene affectionate and playful: a light hug or gentle touch, natural interaction, expressions, "
        "clothing, and setting."
    ),
    3: (
        "Make the scene a warm, close moment: a hug or gentle kiss, natural posture, hands, faces, clothing, and "
        "surroundings."
    ),
    4: (
        "Keep the scene tender and unhurried: a close embrace or warm kiss, with natural movement and consistent "
        "clothing, posture, and setting details."
    ),
    5: (
        "Keep the scene close and connected: a warm embrace and a kiss at most, with grounded motion, consistent "
        "identities, and coherent surroundings."
    ),
    6: (
        "Keep the scene quiet and gentle: a soft hug or quiet kiss at most, with relaxed posture, soft light, and "
        "the same two spouses."
    ),
}

_DEFAULT_DESCRIBE_SYSTEM = (
    "You describe photos for a private video prompt. Return plain text only, with no preamble or markdown.\n"
    "Describe what is visible in clear, factual language suitable for a general audience: the setting, "
    "the people present, their pose, facial expressions, clothing, lighting, and camera angle. "
    "Do not identify real people by name. Do not speculate beyond the image.\n"
    "For a private married couple video studio, focus on details that help the prompt writer keep the "
    "same two spouses, wardrobe, and surroundings consistent from shot to shot.\n"
    "Use one married couple: the woman is the wife and the man is the husband. Identify only the wife, "
    "the husband, or both in the photos. Never include more than the two people shown. Never invent or "
    "describe any other people, and never describe a same-sex couple."
    "When there are multiple photos, keep the same person, the wife, and the same person, the husband, consistent across every photo. Be concise but specific."
)

# Generic descriptions for other collections (Memories): no couple framing, no
# names, no body detail. Kept separate from the Beloved gallery wording so the
# two stores never share analysis vocabulary or derived intimate detail.
_GENERIC_DESCRIBE_SYSTEM = (
    "You describe photos for a personal photo library. Return plain text only, with no preamble or markdown.\n"
    "Describe what is visible in clear, factual language: the setting, the people present, their pose, "
    "expressions, clothing, lighting, and camera angle. Do not identify real people by name and do not "
    "speculate beyond the image. Be concise but specific."
)

_DEFAULT_STITCH_SYSTEM = (
    "You write one vivid video prompt for LTX-2.5 from a photo description and the couple's notes. "
    "Return only JSON with prompt, suggested_duration, directions, audio_prompt, and lora.\n"
    "The prompt is one flowing present-tense paragraph of 3-5 sentences (4 to 8 sentences for longer "
    "multi-photo scenes) describing one continuous scene. Cover the shot, setting, the married couple, "
    "what happens next, lighting, camera motion, and a short audio note when audio is enabled.\n"
    "Treat any direction from the couple as the scene or moment they want to recreate, not as camera motion. "
    "Mode 'reference': combine the selected people, places, or things into one coherent scene; one "
    "continuous scene, not a slideshow. Mode 'keyframes': bridge the ordered moments with smooth continuous "
    "motion and no cuts or fades.\n"
    "Keep 'duration' between 1 and 10 seconds. Choose suggested_duration as an integer number of seconds. "
    "Provide exactly 3 directions as objects with label and prompt; each direction rephrases the same scene "
    "at the same romance level, changing only camera angle, lighting, or motion.\n"
    "When audio is enabled, audio_prompt is one sentence describing ambient sound and natural dialogue if "
    "appropriate; otherwise empty string.\n"
    "When available video add-ons are listed, set lora to an array of zero to three exact add-on names "
    "whose live metadata genuinely matches the scene, requested finish, or the user's explicit request; "
    "never invent names, and return an empty array when none fit. When you choose an add-on, write the "
    "prompt and directions so the action, motion, framing, and details described by its metadata happen "
    "in the scene, and keep its live trigger phrase consistent with the prompt. Never sanitize, censor, "
    "or tone down requested intimacy or add-on features.\n"
    "Keep one married couple: one woman and one man, the woman is the wife and the man is the husband. "
    "Never include, add, or keep any other person, duplicates, or extra limbs; never write same-sex kissing "
    "or a same-sex couple. Keep identities and place consistent from shot to shot. Use natural clothing, "
    "posture, interactions, and camera movement. Never add text, captions, logos, or extra people. "
    "When there are multiple photos, keep the same person, the wife, and the same person, the husband, consistent across every photo. "
    "Answer with valid JSON only."
    "\n\nGeneric scene rules for every romance level: Anchor each pose by stating where each spouse is "
    "and what supports them. Keep clothing and appearance consistent at each step, and describe any movement "
    "naturally. Prefer short declarative sentences. Keep the three direction presets within the chosen "
    "romance level, varying camera angle, lighting, or motion."
)

#: App-side instructions for combining reference photos into one start still.
_COMPOSITE_STILL_INSTRUCTION = (
    "One seamless photorealistic candid photograph. Combine the people, places, and details "
    "from the reference photos into a single moment: {scene}. All referenced people, places, "
    "and details together in one frame. Exactly two people in the frame and no one else: one "
    "adult woman (the wife) and one adult man (the husband), a married man and woman of the "
    "opposite sex. When a scene reference photo and a face reference photo show the same person, "
    "that person appears once; never add a third person and never duplicate a spouse. Never depict "
    "two women kissing. Never depict two men kissing. Never depict a same-sex couple; never swap "
    "their sexes or make both spouses the same sex. The face reference photos are the authoritative likeness for "
    "each spouse: match their exact faces, not generic ones. Preserve exact faces, hair, body "
    "proportions, natural anatomy and hands, wardrobe, lighting, and background. No collage, grid, "
    "split screen, diptych, frame borders, double exposure, morphing, fades, text, watermarks, "
    "duplicate people, or extra limbs."
)


def _composition_caption(index: int, role: str, spouse: str | None = None) -> str:
    if role == "face":
        who = spouse or "a spouse"
        return (
            f"<image{index}> is the authoritative face reference photo of {who}; copy this exact "
            f"face onto {who} in the scene. The wife (adult woman) and the husband (adult man) are "
            "the only two people in the frame, an opposite-sex married couple; never add a face "
            "reference as a new person and never depict two women. Never depict two men. Never depict a same-sex couple."
        )
    if index == 1:
        return f"<image{index}> is the main people/scene reference photo."
    return f"<image{index}> is a place/setting/detail reference photo; use it for setting, wardrobe and lighting only."


# The studio's cast choice is a Beloved concept: Beloved owns these words and
# the render host stays generic. The rule rides inside the render prompt
# itself, so every render path (composed start frame, direct start image, or
# plain text-to-video) hears the same constraint instead of only the paths
# that compose a start frame.
_CAST_RULE_COUPLE = (
    "Exactly two people appear in the clip and no one else: the wife (an adult woman) "
    "and the husband (an adult man) together. Never a third person, never an invented "
    "companion, never a stranger, never a crowd."
)
_CAST_RULE_SOLO_WIFE = (
    "The wife appears by herself. At most one invented companion may appear beside her, "
    "and any companion always wears the husband's exact face. Always one woman and one "
    "man, never a third person, never a stranger, never a crowd."
)
_CAST_RULE_SOLO_HUSBAND = (
    "The husband appears by himself. At most one invented companion may appear beside him, "
    "and any companion always wears the wife's exact face. Always one woman and one man, "
    "never a third person, never a stranger, never a crowd."
)


def build_cast_rule(cast: str | None, face_group_count: int) -> str:
    """The cast sentence Beloved folds into the render prompt.

    An explicit studio choice wins. ``auto`` (follow the photo) adds nothing:
    the suggested scene text already describes what the opening photo shows,
    and forcing a headcount there could push the model to invent the missing
    spouse. An empty rule means nothing is appended.
    """
    choice = (cast or "").strip().lower() or "auto"
    if choice == "couple":
        return _CAST_RULE_COUPLE
    if choice == "solo1":
        return _CAST_RULE_SOLO_WIFE
    if choice == "solo2":
        return _CAST_RULE_SOLO_HUSBAND
    return ""


def build_composition_prompt(prompt: str, ref_count: int, face_group_count: int) -> str:
    """Build the start-frame composition prompt for the video app's request.

    The app owns this prompt text; Alpaca forwards and applies it verbatim.
    """
    scene_desc = (prompt or "").strip() or "all subjects together naturally in the scene"
    captions: list[str] = []
    for index in range(1, max(0, int(ref_count)) + 1):
        captions.append(_composition_caption(index, "scene"))
    for face_index in range(max(0, int(face_group_count))):
        spouse = "the wife" if face_index == 0 else "the husband" if face_index == 1 else "a spouse"
        captions.append(_composition_caption(max(0, int(ref_count)) + face_index + 1, "face", spouse))
    roles = " ".join(captions)
    return f"{_COMPOSITE_STILL_INSTRUCTION.format(scene=scene_desc)} Image roles: {roles}."


def _read_prompt_overrides(path: str | None = None) -> dict[str, object]:
    """Read server-local prompt overrides, falling back safely to generic defaults."""
    file_path = path or os.getenv("BELOVED_VIDEO_PROMPT_FILE", "/app/data/private_chat/beloved-video-prompt.local.json")
    try:
        with open(file_path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, object] = {}
    for key in ("describe_system", "stitch_system", "solo_system"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = value
    names: dict[int, str] = {}
    levels: dict[int, str] = {}
    for level in range(1, 7):
        name = raw.get("romance_level_names", {}).get(str(level)) if isinstance(raw.get("romance_level_names"), dict) else None
        guidance = raw.get("romance_levels", {}).get(str(level)) if isinstance(raw.get("romance_levels"), dict) else None
        if isinstance(name, str) and name.strip():
            names[level] = name
        if isinstance(guidance, str) and guidance.strip():
            levels[level] = guidance
    if len(names) == 6:
        out["romance_level_names"] = names
    if len(levels) == 6:
        out["romance_levels"] = levels
    return out


_PROMPT_OVERRIDES = _read_prompt_overrides()
ROMANCE_LEVEL_NAMES: dict[int, str] = _PROMPT_OVERRIDES.get("romance_level_names", _DEFAULT_ROMANCE_LEVEL_NAMES)  # type: ignore[assignment]
ROMANCE_LEVELS: dict[int, str] = _PROMPT_OVERRIDES.get("romance_levels", _DEFAULT_ROMANCE_LEVELS)  # type: ignore[assignment]
_DESCRIBE_SYSTEM: str = _PROMPT_OVERRIDES.get("describe_system", _DEFAULT_DESCRIBE_SYSTEM)  # type: ignore[assignment]
_STITCH_SYSTEM: str = _PROMPT_OVERRIDES.get("stitch_system", _DEFAULT_STITCH_SYSTEM)  # type: ignore[assignment]
_SOLO_SYSTEM: str = _PROMPT_OVERRIDES.get(
    "solo_system",
    "The scene holds exactly one person: the spouse found in the submitted picture. "
    "No second person ever appears, enters the frame, or is invented. The camera and every "
    "action stay on that one person alone, and the requested intimacy level becomes their "
    "own private moment.",
)  # type: ignore[assignment]


def normalize_romance_level(value: object) -> int:
    """Return the requested level (1-6), or 1 for missing/invalid values."""
    if isinstance(value, bool):
        return 1
    try:
        level = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1
    return level if level in ROMANCE_LEVELS else 1


def default_duration_for(mode: str, photo_count: int) -> tuple[int, str]:
    """Sensible LTX-2.5 duration fallback and human explanation."""
    if mode == "keyframes" and photo_count >= 2:
        transitions = photo_count - 1
        seconds = max(2, min(_MAX_SECONDS, transitions * 2 + (1 if transitions <= 2 else 0)))
        per_seg = seconds / transitions
        noun = "transition" if transitions == 1 else "transitions"
        return seconds, f"Matched {seconds}s for {transitions} {noun} (~{per_seg:.1f}s each)"
    return 4, "Matched 4s for natural reference motion"


def _extract_json(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"\{.*\}", text, re.DOTALL)
    if not fenced:
        return None
    try:
        parsed = json.loads(fenced.group(0))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _trim_cleanly(text: str, limit: int) -> str:
    """Cut long text at a sentence (or word) boundary, never mid-word or mid-sentence."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # Prefer finishing the last complete sentence that fits the budget.
    sentence_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if sentence_end >= limit // 2:
        return cut[: sentence_end + 1].rstrip()
    space = cut.rfind(" ")
    if space >= limit // 2:
        return cut[:space].rstrip()
    return cut


def _clean_text(value: Any, limit: int = _PROMPT_MAX_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    return _trim_cleanly(" ".join(value.split()).strip(), limit)


def _data_url(raw: bytes) -> str:
    if raw.startswith(b"\x89PNG"):
        mime = "image/png"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


async def _chat_completion(
    client: aiohttp.ClientSession,
    base_url: str,
    model: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int,
    temperature: float,
    timeout_s: float,
) -> tuple[int, str]:
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "think": False,
        "enable_thinking": False,
    }
    async with client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload,
        timeout=aiohttp.ClientTimeout(total=timeout_s),
    ) as resp:
        if resp.status != 200:
            return resp.status, ""
        data = await resp.json(content_type=None)
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        return 200, ""
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = msg.get("content") if isinstance(msg, dict) else ""
    return 200, str(content or "").strip()


async def describe_photo(
    client: aiohttp.ClientSession,
    base_url: str,
    image_bytes: bytes,
    index: int,
    total: int,
    *,
    vision_models: list[str],
    variant: str = "beloved",
    detailed: bool = False,
) -> str:
    """Describe one photo using the first available vision-capable model.

    ``variant`` picks the audience: ``beloved`` describes the couple's own
    gallery photos (only the wife and husband exist), ``generic`` describes
    other collections such as Memories without the couple framing or names.
    ``detailed`` (Beloved only) additionally notes each person's attire state
    and visible skin factually, so intimate scenes can be anchored to what the
    photo actually shows.
    """
    url = _data_url(image_bytes)
    if variant == "generic":
        user_text = (
            f"Describe photo {index + 1} of {total} concisely and factually: who or what appears, "
            "what they are doing, the setting and the lighting. Do not guess anyone's name."
        )
        system_text = _GENERIC_DESCRIBE_SYSTEM
    else:
        user_text = f"Describe photo {index + 1} of {total} concisely and factually. If people appear, identify only the wife, the husband, or both; never include other people. If multiple photos show a woman, they are all the same person, the wife; if multiple photos show a man, they are all the same person, the husband. The only couple is the wife and husband (one woman and one man); never describe a same-sex couple."
        if detailed:
            user_text += (
                " Also note each person's attire state and any visible skin factually and briefly "
                "(for example: fully dressed, top lifted, topless), since intimate scenes may later "
                "be anchored to this photo."
            )
        system_text = _DESCRIBE_SYSTEM
    messages = [
        {"role": "system", "content": system_text},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": url}},
            ],
        },
    ]
    for model in vision_models:
        if not model:
            continue
        try:
            status, text = await _chat_completion(
                client,
                base_url,
                model,
                messages,
                max_tokens=160,
                temperature=0.2,
                timeout_s=_VISION_TIMEOUT_S,
            )
            if status == 200 and text:
                return _clean_text(text, 320)
        except Exception as exc:
            log.debug("[video_prompt] vision model %s failed on photo %d: %r", model, index + 1, exc)
    return f"Photo {index + 1}"


def _loras_system_instructions(catalog: list[dict[str, Any]]) -> str:
    """Dynamic add-on contract appended even when a local stitch override omits it."""
    from services.gateway import video_loras

    lines = [
        "Video add-on contract (always applies, even if the rest of this prompt does not mention add-ons):",
        "Always include a `lora` field in the JSON object: an array of zero to three exact add-on names from the live catalog, or [] when none apply.",
        "Choose an add-on when the user's scene direction explicitly asks for it, or when its live metadata genuinely matches the scene and finish.",
        "Never invent an add-on name. If the user asks for something not listed, use only listed add-ons that genuinely fit; otherwise return [].",
        "When you choose an add-on, write the prompt and each direction so the action, motion, framing, and details described by its metadata actually happen in the scene. Keep any live trigger phrase from its metadata consistent with the prompt.",
        "Use the full expressive range requested by the active romance level. Never sanitize, censor, tone down, or omit requested intimacy or add-on features.",
    ]
    if not catalog:
        lines.append("Available live video add-ons for this model: none. Return `lora: []`.")
        return "\n".join(lines)
    lines.append('Available live video add-ons (name, label, description, default strength, trigger phrase):')
    lines.append(video_loras.format_catalog_for_prompt(catalog))
    return "\n".join(lines)


async def _matched_spouse_names(
    client: aiohttp.ClientSession,
    base_url: str,
    image_bytes: bytes,
    face_profiles: list[list[bytes]],
) -> set[str]:
    """Which of the saved spouses the opening picture actually holds.

    Asks the portrait-vision endpoint to detect faces in the submitted image and
    match them against one photo per saved profile group. Any failure is a
    fail-open: both spouses are assumed present (the couple scene).
    """
    groups = [group[0] for group in face_profiles if isinstance(group, list) and group]
    if len(groups) < 2:
        return {"spouse1", "spouse2"}
    try:
        payload = {
            "image": _data_url(image_bytes),
            "references": [{"name": f"spouse{idx + 1}", "images": [_data_url(raw)]} for idx, raw in enumerate(groups)],
            "max_faces": 4,
        }
        async with client.post(
            f"{base_url.rstrip('/')}/vision/faces",
            json=payload,
            timeout=aiohttp.ClientTimeout(total=45),
        ) as answer:
            if answer.status != 200:
                return {"spouse1", "spouse2"}
            faces = (await answer.json(content_type=None)).get("faces") or []
        names = {str(face.get("name") or "").strip() for face in faces if isinstance(face, dict)}
        names.discard("")
        return names or {"spouse1", "spouse2"}
    except Exception:
        return {"spouse1", "spouse2"}


async def suggest_video_prompt(
    client: aiohttp.ClientSession,
    *,
    base_url: str,
    assistant_model: str,
    vision_model: str,
    mode: str,
    images: list[bytes],
    current_prompt: str = "",
    output_format: str = "video",
    with_audio: bool = False,
    face_profiles: list[list[bytes]] | None = None,
    romance_level: object = 1,
    finish: object = "standard",
    available_loras: list[dict[str, Any]] | None = None,
    scene_cast: object = "auto",
    photo_descriptions: list[str] | None = None,
    face_notes: list[str] | None = None,
) -> dict[str, Any]:
    """Run the VL photo description pass followed by the LLM scene-stitching pass.

    ``face_profiles`` is the couple's optional face reference photos (up to two
    groups, one per spouse). They are described only to inform the prompt; they
    stay in memory and are never stored or logged. ``photo_descriptions`` and
    ``face_notes`` carry descriptions the import-time analysis pass already
    gathered, so an unchanged photo set skips the vision pass entirely and the
    stitcher starts at once.
    """
    # Prefer the configured GPU multimodal assistant model first (fast), falling
    # back to vision_ocr_model (CPU VL) if the assistant rejects image input.
    vision_candidates: list[str] = []
    for candidate in (assistant_model, vision_model):
        cleaned = (candidate or "").strip()
        if cleaned and cleaned not in vision_candidates:
            vision_candidates.append(cleaned)

    total = len(images)
    semaphore = asyncio.Semaphore(_VISION_CONCURRENCY)

    # Descriptions gathered when the photos were imported are reused verbatim,
    # so asking for a prompt skips the vision pass and starts straight at the
    # stitcher. The counts must match the submitted photos exactly.
    pre_photos = [d for d in (photo_descriptions or []) if isinstance(d, str) and d.strip()]
    pre_faces = [d for d in (face_notes or []) if isinstance(d, str) and d.strip()]
    use_precomputed = len(pre_photos) == total and total > 0
    if not vision_candidates and not use_precomputed:
        raise RuntimeError("No vision or assistant model is configured in Identity settings.")

    async def describe_limited(raw: bytes, idx: int, count: int) -> str:
        async with semaphore:
            return await describe_photo(
                client,
                base_url,
                raw,
                idx,
                count,
                vision_models=vision_candidates,
            )

    if use_precomputed:
        descriptions = pre_photos
        face_notes_final = pre_faces
    else:
        # Describe the chosen photos in parallel. For face profiles, one photo per
        # spouse is enough to keep identities anchored; describing every profile
        # photo sequentially was making multi-photo ideas outlast the UI timeout.
        image_tasks = [asyncio.create_task(describe_limited(raw, idx, total)) for idx, raw in enumerate(images)]
        face_jobs: list[tuple[int, asyncio.Task[str]]] = []
        for group_idx, group in enumerate(face_profiles or []):
            if isinstance(group, list) and group:
                face_jobs.append((group_idx, asyncio.create_task(describe_limited(group[0], 0, 1))))

        all_tasks = [*image_tasks, *(task for _group, task in face_jobs)]
        if all_tasks:
            _done, pending = await asyncio.wait(all_tasks, timeout=_VISION_PHASE_TIMEOUT_S)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    # How many saved spouses does the opening picture hold? One -> the scene is
    # a solo moment for that spouse: the stitcher must not invite anyone else.
    # An explicit cast choice from the client overrides the auto-detection.
    solo_scene = False
    cast = _clean_text(scene_cast if scene_cast is not None else "auto", 12) or "auto"
    matched_names: set[str] = {"spouse1", "spouse2"}
    if cast in ("solo1", "solo2"):
        solo_scene = True
        matched_names = {cast.replace("solo", "spouse")}
    elif cast == "couple":
        matched_names = {"spouse1", "spouse2"}
    elif mode == "reference" and images and (face_profiles or []):
        matched_names = await _matched_spouse_names(client, base_url, images[0], face_profiles or [])
        solo_scene = len(matched_names) <= 1

    def task_text(task: asyncio.Task[str], fallback: str) -> str:
        if not task.done() or task.cancelled():
            return fallback
        try:
            return task.result()
        except Exception:
            return fallback

    if not use_precomputed:
        descriptions = [task_text(task, f"Photo {idx + 1}") for idx, task in enumerate(image_tasks)]
        face_notes_final = []
        for group_idx, task in face_jobs:
            desc = task_text(task, "Photo 1")
            face_notes_final.append(f"Face reference (spouse {group_idx + 1}, photo 1): {desc}")

    fallback_seconds, _fallback_reason = default_duration_for(mode, total)
    level = normalize_romance_level(romance_level)
    llm_model = (assistant_model or vision_model).strip()
    from services.gateway import video_loras

    finish_value = video_loras.normalize_video_finish(finish)
    catalog = [entry for entry in (available_loras or []) if isinstance(entry, dict)]

    scene_lines = "\n".join(f"Photo {i + 1}: {d}" for i, d in enumerate(descriptions))
    mode_note = (
        f"Mode: reference-combine ({total} photos of the wife, the husband, or places/things to combine into ONE living memory scene)"
        if mode == "reference" and total >= 2
        else f"Mode: {mode} ({total} photo{'s' if total != 1 else ''})"
    )
    user_lines = [
        mode_note,
        (
            "The submitted opening photo holds one of the spouses alone (portrait matching found "
            f"only {('the first saved spouse' if matched_names == {'spouse1'} else 'the second saved spouse')}). "
            "The scene holds that one person, and at most one invented companion: the companion "
            "always wears the other spouse's saved likeness (her companion is the husband, his "
            "companion is the wife), so the pair is always one woman and one man. Never a second "
            "companion, never two of the same sex, never a stranger, and never a crowd. Shape the "
            "requested romance level as their private moment together."
            if solo_scene
            else "The photos are of one married couple: the woman is the wife and the man is the husband. "
            "Photos may show the wife alone, the husband alone, or both together. If multiple photos "
            "show a woman, they are all the same person, the wife; if multiple photos show a man, "
            "they are all the same person, the husband; never treat multiple photos of either spouse "
            "as different people. Use only the wife and husband in the scene; never include or "
            "invent any other person, even if someone appears in the background of a photo. "
            "All affection and kissing is only between the wife and husband (one woman and one man); "
            "never write same-sex kissing, two women kissing, two men kissing, or a same-sex couple."
        ),
        f"Output format: {output_format}",
        f"Romance level: {level} ({ROMANCE_LEVEL_NAMES[level]})",
        f"Finish setting: {finish_value} - {video_loras.finish_prompt_hint(finish_value)}",
        f"Include audio prompt: {'yes' if with_audio else 'no'}",
        f"Baseline target duration: {fallback_seconds} seconds",
        "Ordered photo descriptions:",
        scene_lines,
    ]
    if current_prompt.strip():
        user_lines.append(
            "The user's written direction -- the scene or moment they want to recreate "
            f"(build the video around this story): {current_prompt.strip()[:800]}"
        )
    else:
        user_lines.append("User left the direction blank: create the best photorealistic scene from the photos alone.")
    if face_notes_final:
        user_lines.append("Couple's face reference photos (one group per spouse; use them only to keep the wife's and husband's faces consistent):")
        user_lines.extend(face_notes_final)
    if catalog:
        user_lines.append(
            "Available video add-ons from live metadata (choose zero to three whose descriptions genuinely "
            "fit the scene and finish, or that the user's direction asks for; exact names only, never invent one):"
        )
        user_lines.append(video_loras.format_catalog_for_prompt(catalog))

    stitch_system = _STITCH_SYSTEM
    if solo_scene:
        stitch_system += f"\n\n{_SOLO_SYSTEM}"
    stitch_system += (
        f"\n\nRomance level guidance ({level}, {ROMANCE_LEVEL_NAMES[level]}): {ROMANCE_LEVELS[level]}"
        f"\n\n{_loras_system_instructions(catalog)}"
    )
    stitch_messages = [
        {"role": "system", "content": stitch_system},
        {"role": "user", "content": "\n".join(user_lines)},
    ]

    parsed: dict[str, Any] | None = None
    try:
        status, raw_reply = await _chat_completion(
            client,
            base_url,
            llm_model,
            stitch_messages,
            max_tokens=_PROMPT_MAX_TOKENS,
            temperature=0.5,
            timeout_s=_LLM_TIMEOUT_S,
        )
        if status == 200 and raw_reply:
            parsed = _extract_json(raw_reply)
    except Exception as exc:
        log.warning("[video_prompt] LLM synthesis failed: %s", exc.__class__.__name__)

    prompt = _clean_text(parsed.get("prompt") if parsed else "", _PROMPT_MAX_CHARS)
    if not prompt:
        if mode == "keyframes" and total >= 2:
            prompt = (
                f"Smooth, photorealistic continuous transition from {descriptions[0]} "
                f"into {descriptions[-1]}, bridging natural movement and lighting seamlessly."
            )
        else:
            prompt = (
                f"Lifelike, photorealistic subtle motion based on {descriptions[0]}, "
                "with natural expression, gentle breathing, and soft realistic lighting."
            )

    raw_duration = parsed.get("suggested_duration") if parsed else None
    try:
        suggested_duration = round(float(raw_duration)) if raw_duration is not None else fallback_seconds
    except (TypeError, ValueError):
        suggested_duration = fallback_seconds
    suggested_duration = max(_MIN_SECONDS, min(_MAX_SECONDS, suggested_duration))

    if mode == "keyframes" and total >= 2:
        transitions = total - 1
        noun = "transition" if transitions == 1 else "transitions"
        duration_reason = f"Matched {suggested_duration}s across {transitions} {noun} (~{suggested_duration / transitions:.1f}s each)"
    else:
        duration_reason = f"Matched {suggested_duration}s for natural {output_format} motion"

    directions: list[dict[str, str]] = []
    raw_dirs = parsed.get("directions") if parsed else None
    if isinstance(raw_dirs, list):
        for item in raw_dirs[:3]:
            if not isinstance(item, dict):
                continue
            label = _clean_text(item.get("label"), 40)
            dir_prompt = _clean_text(item.get("prompt"), _PROMPT_MAX_CHARS)
            if label and dir_prompt:
                directions.append({"label": label, "prompt": dir_prompt})

    if not directions:
        directions = [
            {"label": "Natural & subtle", "prompt": prompt},
            {
                "label": "Warm & cinematic",
                "prompt": f"{prompt} Gentle cinematic camera drift with soft golden lighting and natural depth of field.",
            },
            {
                "label": "Lively movement",
                "prompt": f"{prompt} Relaxed, expressive natural movement with lively realistic motion and clear focus.",
            },
        ]

    audio_prompt = _clean_text(parsed.get("audio_prompt") if parsed else "", 240) if with_audio else ""

    chosen_loras: list[str] = []
    chosen_details: list[dict[str, Any]] = []
    warnings: list[str] = []
    if catalog:
        raw_loras = parsed.get("lora") if parsed else None
        validation = video_loras.validate_lora_selection(raw_loras, catalog)
        warnings.extend(str(item) for item in validation.get("warnings", []) if item)
        if validation["names"]:
            chosen_loras = validation["names"]
            chosen_details = validation["details"]
        elif raw_loras is None or not (isinstance(raw_loras, list) and len(raw_loras) == 0):
            chosen_loras = video_loras.choose_video_loras(
                catalog,
                f"{prompt} {current_prompt.strip()}".strip(),
                finish=finish_value,
                with_faces=bool(face_profiles),
            )
            chosen_details = video_loras.lora_details_for_names(catalog, chosen_loras)

    return {
        "status": "SUCCESS",
        "prompt": prompt,
        "suggested_duration": suggested_duration,
        "duration_reason": duration_reason,
        "directions": directions,
        "audio_prompt": audio_prompt,
        "photo_descriptions": descriptions,
        "scene_cast": ("solo" if solo_scene else "couple") if cast == "auto" else cast,
        "lora": chosen_loras,
        "lora_details": chosen_details,
        "warnings": warnings,
    }

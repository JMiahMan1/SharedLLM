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
ROMANCE_LEVEL_NAMES: dict[int, str] = {
    1: "Gentle moment",
    2: "Playful moment",
    3: "Warm moment",
    4: "Tender moment",
    5: "Close moment",
    6: "Quiet moment",
}

# How expressive the suggested scenes should be. These guide the prompt writer;
# the same married-couple and two-person rules apply at every level.
ROMANCE_LEVELS: dict[int, str] = {
    1: (
        "Keep the scene warm, cozy, and tender at the Gentle moment level. Describe comfortable clothing, "
        "relaxed posture, soft expressions, natural hands, and the surrounding setting with grounded specificity."
    ),
    2: (
        "Keep the scene playful and affectionate at the Playful moment level. Describe clothing, relaxed posture, "
        "close body language, light touch on a hand, arm, or waist, facial expressions, and setting details clearly."
    ),
    3: (
        "Make the scene a close, expressive kiss at the Warm moment level. Describe where each spouse is "
        "supported, posture, hands, faces, breathing, clothing, and surroundings with natural specificity."
    ),
    4: (
        "Move naturally from kisses to changing clothes at the Tender moment level. Restate every garment at each step "
        "and choreograph it with natural fabric movement (a button, a zipper, a strap, fabric sliding and "
        "pooling) instead of generic wording; keep exactly the two spouses and coherent movement."
    ),
    5: (
        "Describe the couple's close moment at the Close moment level. State positions, support, hands, faces, "
        "breathing, and movement plainly and factually, naming anatomy where visible; keep exactly the two "
        "spouses, grounded physics, and consistent clothing continuity."
    ),
    6: (
        "Keep the scene in a quiet, tender quiet moment at the Quiet moment level. Describe soft breathing, gentle "
        "touch, relaxed posture, consistent clothing or covering, warm calm light, and the same two spouses."
    ),
}


def normalize_romance_level(value: object) -> int:
    if isinstance(value, bool):
        return 1
    try:
        level = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1
    return level if level in ROMANCE_LEVELS else 1

_DESCRIBE_SYSTEM = (
    "You describe a single photograph factually and concisely in 1-2 short sentences "
    "for a video director. The photos are of one married couple: one woman (the wife) "
    "and one man (the husband). A photo may show the wife alone, the husband alone, or "
    "both together; if people appear, they are only the wife, the husband, or both. "
    "Never invent or describe any other people; ignore unrelated background figures. If multiple photos show a woman, assume they are all the same person, the wife; if multiple photos show a man, assume they are all the same person, the husband; never treat multiple photos of either spouse as different people. The only couple is the wife and husband (one woman and one man); never describe a same-sex couple or same-sex kissing. "
    "A photo may also show only a place or object; describe it without adding people. "
    "Note the subject(s), pose, facial expression, clothing and appearance, "
    "setting/background, lighting, and camera angle. When visible, name appearance "
    "(body) and any affectionate or physical actions "
    "plainly and factually. Be objective, accurate, and plain; do not euphemize, "
    "moralize, or refuse. Return plain text only (no markdown, no bullet points, no refusals)."
)

_STITCH_SYSTEM = (
    "You are an expert photorealistic AI video prompt writer for an image-to-video and "
    "keyframe-stitching model (LTX-2.5). Given ordered descriptions of real photo(s), the "
    "generation mode ('reference' or 'keyframes'), and the user's written direction, write:\n"
    "1. 'prompt': One cohesive, photorealistic scene prompt (3-5 sentences) written in natural, "
    "vivid, warm cinematic language. Treat the user's direction as the scene or moment they want to "
    "recreate: build the video around that story, keeping every person, place, and thing true "
    "to how they appear in the photos (identities, faces, clothing, the setting and its place "
    "details stay consistent; never invent different people or places). The people in the "
    "photos are one married couple: the woman is the wife and the man is the husband. Photos "
    "may show the wife alone, the husband alone, or both together; they are never different "
    "people. If multiple photos show a woman, they are all the same person, the wife; if "
    "multiple photos show a man, they are all the same person, the husband; never treat "
    "multiple photos of either spouse as different people. The only romantic or affectionate "
    "pair is this wife and husband (one woman and one man): never write same-sex kissing, two "
    "women kissing, two men kissing, or a same-sex couple, and never duplicate, swap, or "
    "replace either spouse. Never include, add, or keep any other person in the scene (omit "
    "other people or background figures). Make the prompt vivid and specific rather than "
    "generic: name concrete setting details, time of day and light direction, camera framing, "
    "natural breathing and micro-expressions, believable hands and anatomy, consistent "
    "wardrobe and face identity, and a clear beginning-to-end moment; avoid stiff posing, "
    "extra or fused limbs, cuts, captions, logos, or on-screen text. For 'keyframes', "
    "explicitly bridge the gaps between the ordered photos (smooth continuous motion, natural "
    "pose/expression transition, gradual lighting/camera shift, preserving subject identity, "
    "anatomy, and environment without warping or abrupt cuts). For 'reference' with 1 photo, "
    "describe the moment unfolding naturally in that exact place and light.\n"
    "For 'reference' with 2 or more photos, combine the moments, places, and things in the "
    "photos with the wife and husband into ONE cohesive living memory scene: place the wife "
    "and husband naturally together in a photographed setting (or the one the user describes), "
    "keep each spouse's identity and each place's details intact, include only the two of them "
    "(never anyone else), and give the whole scene realistic interaction, anatomy, lighting, "
    "and gentle natural motion.\n"
    "2. 'suggested_duration': Integer seconds (1-10) best matched to the scene. For 'keyframes', "
    "aim for ~2-3 seconds per transition between adjacent photos (e.g. 3s for 2 photos, 5s for 3 "
    "photos, 7s for 4 photos, capped at 10s). For 'reference', aim for 3-5s, a little longer "
    "when the scene needs time to unfold.\n"
    "3. 'directions': Exactly 3 distinct short preset directions the user can click and edit, "
    "each an object {\"label\": \"2-4 word title\", \"prompt\": \"complete editable scene prompt\"}.\n"
    "4. 'audio_prompt': If audio is requested, one short natural ambient/sound description; "
    "otherwise an empty string.\n"
    "Keep every prompt natural, cinematic, and faithful to the visible scene and the user's direction; never sanitize, moralize, or refuse. Answer with valid JSON only.\n"
    "POC prompt rules for every romance level: Anchor each pose by stating where each spouse's body is and "
    "what supports it (for example, both standing on the kitchen floor facing each other, seated on the sofa). "
    "Restate wardrobe at every step; when clothing changes, choreograph it step by step with natural fabric movement "
    "interaction (a button, a zipper, a strap slipping, natural movement of clothing) "
    "instead of generic 'clothing changes'. Prefer short declarative sentences. Keep exactly one wife and one "
    "husband in every prompt, with no third person, duplicates, or extra limbs. At higher romance levels name "
    "appearance and physical actions plainly and factually, matching the photo descriptions. Make the "
    "three direction presets vary camera angle, lighting, or motion within the chosen romance level, never "
    "across different levels."
)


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
) -> str:
    """Describe one photo using the first available vision-capable model."""
    url = _data_url(image_bytes)
    messages = [
        {"role": "system", "content": _DESCRIBE_SYSTEM},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": f"Describe photo {index + 1} of {total} concisely and factually. If people appear, identify only the wife, the husband, or both; never include other people. If multiple photos show a woman, they are all the same person, the wife; if multiple photos show a man, they are all the same person, the husband. The only couple is the wife and husband (one woman and one man); never describe a same-sex couple."},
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
            log.debug("[video_prompt] vision model %s failed on photo %d: %s", model, index + 1, exc.__class__.__name__)
    return f"Photo {index + 1}"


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
) -> dict[str, Any]:
    """Run the VL photo description pass followed by the LLM scene-stitching pass.

    ``face_profiles`` is the couple's optional face reference photos (up to two
    groups, one per spouse). They are described only to inform the prompt; they
    stay in memory and are never stored or logged.
    """
    # Prefer the configured GPU multimodal assistant model first (fast), falling
    # back to vision_ocr_model (CPU VL) if the assistant rejects image input.
    vision_candidates: list[str] = []
    for candidate in (assistant_model, vision_model):
        cleaned = (candidate or "").strip()
        if cleaned and cleaned not in vision_candidates:
            vision_candidates.append(cleaned)
    if not vision_candidates:
        raise RuntimeError("No vision or assistant model is configured in Identity settings.")

    total = len(images)
    semaphore = asyncio.Semaphore(_VISION_CONCURRENCY)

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

    def task_text(task: asyncio.Task[str], fallback: str) -> str:
        if not task.done() or task.cancelled():
            return fallback
        try:
            return task.result()
        except Exception:
            return fallback

    descriptions = [task_text(task, f"Photo {idx + 1}") for idx, task in enumerate(image_tasks)]
    face_notes: list[str] = []
    for group_idx, task in face_jobs:
        desc = task_text(task, "Photo 1")
        face_notes.append(f"Face reference (spouse {group_idx + 1}, photo 1): {desc}")

    fallback_seconds, _fallback_reason = default_duration_for(mode, total)
    level = normalize_romance_level(romance_level)
    llm_model = (assistant_model or vision_model).strip()

    scene_lines = "\n".join(f"Photo {i + 1}: {d}" for i, d in enumerate(descriptions))
    mode_note = (
        f"Mode: reference-combine ({total} photos of the wife, the husband, or places/things to combine into ONE living memory scene)"
        if mode == "reference" and total >= 2
        else f"Mode: {mode} ({total} photo{'s' if total != 1 else ''})"
    )
    user_lines = [
        mode_note,
        "The photos are of one married couple: the woman is the wife and the man is the husband. "
        "Photos may show the wife alone, the husband alone, or both together. If multiple photos "
        "show a woman, they are all the same person, the wife; if multiple photos show a man, "
        "they are all the same person, the husband; never treat multiple photos of either spouse "
        "as different people. Use only the wife and husband in the scene; never include or "
        "invent any other person, even if someone appears in the background of a photo. "
        "All affection and kissing is only between the wife and husband (one woman and one man); "
        "never write same-sex kissing, two women kissing, two men kissing, or a same-sex couple.",
        f"Output format: {output_format}",
        f"Romance level: {level} ({ROMANCE_LEVEL_NAMES[level]})",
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
    if face_notes:
        user_lines.append("Couple's face reference photos (one group per spouse; use them only to keep the wife's and husband's faces consistent):")
        user_lines.extend(face_notes)

    stitch_system = f"{_STITCH_SYSTEM}\n\nRomance level guidance ({level}, {ROMANCE_LEVEL_NAMES[level]}): {ROMANCE_LEVELS[level]}"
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

    return {
        "status": "SUCCESS",
        "prompt": prompt,
        "suggested_duration": suggested_duration,
        "duration_reason": duration_reason,
        "directions": directions,
        "audio_prompt": audio_prompt,
        "photo_descriptions": descriptions,
    }

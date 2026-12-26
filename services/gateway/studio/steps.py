"""How a song, a mix, sheet music or a conversation was made, in words.

Written from what the workspace's list of works keeps about each sound, back to
the first one it was made from, so that a person can follow it, change it and
order it again.
"""
from __future__ import annotations

import json
from typing import Any

CHANGES = {
    "style": "Sung and played in another style", "section": "One part made again", "longer": "Made longer",
    "add": "A voice or an instrument added", "separate": "One part taken out of the song",
    "accompany": "Accompaniment made for it", "sheets": "Chords and notes written down",
}
SETTINGS = {
    "bpm": "Beats a minute", "key": "Key", "seed": "Seed", "track": "Part", "from_s": "From second", "to_s": "To second",
    "seconds": "Seconds added", "at": "Where", "closeness": "Closeness to the original (0 to 1)",
}
KNOBS = {
    "start_s": (0, "starts at second {}"), "from_s": (0, "cut from second {}"), "to_s": (None, "cut to second {}"),
    "gain_db": (0, "volume {:+g} dB"), "pan": (0, "placed at {:+g} (-1 left, 1 right)"), "fade_in_s": (0, "fades in over {} s"),
    "fade_out_s": (0, "fades out over {} s"), "tempo": (1, "speed times {}"), "semitones": (0, "{:+g} half steps"),
    "bass_db": (0, "bass {:+g} dB"), "treble_db": (0, "treble {:+g} dB"), "room": (0, "room {}"),
}


def _sources(item: dict[str, Any]) -> list[str]:
    details = item.get("details") or {}
    return [str(path) for path in (details.get("source"), *(track.get("path") for track in details.get("mix") or []),
                                *(line.get("music") for line in details.get("lines") or [] if isinstance(line, dict))) if path]


def _line_up(path: str, told: dict[str, dict[str, Any]]) -> list[str]:
    """The sounds behind ``path`` and itself, each one after those it was made from."""
    order: list[str] = []
    seen: set[str] = set()
    waiting = [(path, False)]
    while waiting:
        now, ready = waiting.pop()
        if ready:
            order.append(now)
        elif now not in seen:
            seen.add(now)
            waiting.append((now, True))
            waiting += [(source, False) for source in reversed(_sources(told.get(now, {})))]
    return order


def _again(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The order that makes this once more."""
    details, name = item.get("details") or {}, str(item["path"]).rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if details.get("mix"):
        return "music/mix", {"tracks": details["mix"], "name": name, "format": str(item["path"]).rsplit(".", 1)[-1]}
    if details.get("voices"):
        return "assets/narration", {"text": details.get("lyrics", ""), "voices": details["voices"], "name": name,
                                    **({"takes": details["takes"]} if details.get("takes") else {})}
    if item.get("kind") == "sheets":
        return "music/change", {"path": details.get("source"), "change": "sheets", "name": name}
    kept = {key: details[key] for key in ("lyrics", "seed") if details.get(key) is not None}
    if details.get("change"):
        kept |= {key: details[key] for key in ("track", "from_s", "to_s", "seconds", "at", "closeness") if details.get(key) is not None}
        return "music/change", {"path": details.get("source"), "change": details["change"], "prompt": item.get("prompt") or "", **kept, "name": name}
    if details.get("key"):
        kept["key"] = details["key"]
    if details.get("bpm"):
        kept["bpm"] = round(float(details["bpm"]))
    return "music/song", {"prompt": item.get("prompt") or "", "seconds": max(10, min(240, round(details.get("duration_s") or 180))), **kept, "name": name}


def _step(number: int, path: str, item: dict[str, Any] | None) -> list[str]:
    if not item or not (item.get("details") or item.get("prompt") or item.get("model")):
        return [f"{number}. {path}", "", "   A file that was put into the workspace; nothing is known about how it was made.", ""]
    details = item.get("details") or {}
    what = ("Sounds mixed together" if details.get("mix") else "A conversation spoken" if details.get("voices")
            else CHANGES["sheets"] if item.get("kind") == "sheets" else CHANGES.get(str(details.get("change")), "A new song"))
    out = [f"{number}. {what}: {path}", ""]
    if details.get("source"):
        out.append(f"   Made from: {details['source']}")
    if item.get("prompt") and not details.get("mix") and not details.get("voices") and item.get("kind") != "sheets":
        out.append(f"   Asked for: {item['prompt']}")
    for name, how in (details.get("voices") or {}).items():
        out.append(f"   Voice of {name}: {how}")
    for track in details.get("mix") or []:
        turned = [say.format(track[knob]) for knob, (usual, say) in KNOBS.items() if track.get(knob) not in (None, usual)]
        out.append(f"   Track {track.get('path')}: {', '.join(turned) or 'as it is'}")
    out += [f"   {label}: {details[key]}" for key, label in SETTINGS.items() if details.get(key) not in (None, "")]
    if details.get("takes") and details["takes"] > 1:
        out.append(f"   Every line spoken {details['takes']} times, the best one used")
    if details.get("words_heard"):
        out.append(f"   Checked by listening: {details['words_heard'].get('heard')} of {details['words_heard'].get('words')} words can be made out")
    if details.get("edited"):
        out.append("   Changed by hand after it was written")
    if details.get("duration_s"):
        out.append(f"   Length: {int(details['duration_s'] // 60)}:{int(details['duration_s'] % 60):02d}")
    if details.get("lufs") is not None:
        out.append(f"   Loudness: {details['lufs']} LUFS")
    if item.get("model"):
        out.append(f"   Made with: {item['model']}")
    if item.get("made_at"):
        out.append(f"   Made at: {item['made_at']}")
    if details.get("lyrics"):
        out += ["", "   Script:" if details.get("voices") else "   Words:", *(f"   {line}".rstrip() for line in str(details["lyrics"]).splitlines())]
    route, body = _again(item)
    out += ["", f"   To make it again: POST /api/studio/{route}", f"   {json.dumps({'workspace_id': '<this workspace>', **body}, ensure_ascii=False)}", ""]
    return out


def story(path: str, assets: list[dict[str, Any]]) -> str:
    """Every step to the sound at ``path``, the first one first."""
    told = {str(item.get("path")): item for item in assets if isinstance(item, dict)}
    out = [f"How {path} was made", ""]
    for number, one in enumerate(_line_up(path, told), 1):
        out += _step(number, one, told.get(one))
    return "\n".join(out).rstrip() + "\n"


def note_path(path: str, kind: str) -> str:
    """Where the steps are kept: in the folder of the sheets, or next to the sound."""
    return f"{path}/how-it-was-made.txt" if kind == "sheets" else f"{path.rpartition('.')[0] or path}.how-it-was-made.txt"

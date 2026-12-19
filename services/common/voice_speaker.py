"""Who said a voice command, handed from speech-to-text to the gateway.

Home Assistant turns a satellite's audio into text (through Jarvis's Wyoming
proxy, ``services/execution/wyoming_stt.py``) and then sends that text to the
gateway as a chat request. Neither step names the satellite or the speaker, so
the proxy records the speaker it recognised under the transcript itself, and
the gateway looks the request's text up. The record lives a few seconds:
long enough for Home Assistant's next call, too short to match a later,
unrelated request that happens to say the same words.
"""
import hashlib
import json
import os
import re
import time

#: Home Assistant asks for the reply right after the transcript; anything
#: later than this is a different request.
TTL_SECONDS = 20

#: Minimum absolute lead over the runner-up for a confident match (default 0.04).
#: Can be overridden with VOICE_CONFIDENT_MIN_MARGIN environment variable.
CONFIDENT_MIN_MARGIN = float(os.getenv("VOICE_CONFIDENT_MIN_MARGIN", "0.04"))
#: Minimum lead when the top two candidates are in different age groups (default 0.10).
#: Can be overridden with VOICE_CONFIDENT_CROSS_AGE_MARGIN environment variable.
CONFIDENT_CROSS_AGE_MARGIN = float(os.getenv("VOICE_CONFIDENT_CROSS_AGE_MARGIN", "0.10"))

_SPACE = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s']")


def normalize(text: str) -> str:
    """The words, as both sides see them: case, punctuation and spacing differ."""
    return _SPACE.sub(" ", _PUNCT.sub(" ", (text or "").lower())).strip()


def key(text: str) -> str | None:
    """The Redis key for who said ``text``; None when there are no words."""
    words = normalize(text)
    return "voice:speaker:" + hashlib.sha256(words.encode()).hexdigest() if words else None


def encode(username: str | None, score: float | None, verdict: dict | None = None) -> str:
    """The record for one command. ``username`` is None when nobody was
    recognised: the record still carries the two best scores and the speech
    length, so the gateway can log why (never the signature)."""
    verdict = verdict or {}
    top = [
        {"username": c.get("username"), "score": c.get("score")}
        for c in (verdict.get("candidates") or [])[:2]
        if isinstance(c, dict)
    ]
    return json.dumps({
        "username": username,
        "matched": bool(username),
        "score": score,
        "top": top,
        "threshold": verdict.get("threshold"),
        "margin": verdict.get("margin"),
        "margin_needed": verdict.get("margin_needed"),
        "relative": verdict.get("relative"),
        "relative_needed": verdict.get("relative_needed"),
        "decided_by": verdict.get("decided_by"),
        "cross_age": verdict.get("cross_age"),
        "speech_seconds": verdict.get("speech_seconds"),
        "at": time.time(),
    })


def decode_record(raw: str | bytes | bytearray | None) -> dict | None:
    """The whole stored record (who, the two best scores, speech length), or None."""
    if not isinstance(raw, (str, bytes, bytearray)) or not raw:
        return None
    try:
        found = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(found, dict):
        return None
    name = found.get("username")
    found["username"] = name if isinstance(name, str) and name else None
    if not isinstance(found.get("top"), list):
        found["top"] = []
    return found


#: A stored recognition is trusted only when it is confidently one person. The
#: same minimum lead as identity's MATCH_MARGIN, kept here so a legacy record
#: without ``margin_needed`` is still judged conservatively.
#: Defaults are set at module load from environment variables (see top of file).


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def confident_speaker(record: dict | None) -> tuple[str | None, str | None]:
    """The confidently recognised username in ``record``, else (None, reason).

    Uncertain voice identity must fall back to the default account rather than
    guessing among assigned people (docs/VOICE_RECOGNITION.md): the username is
    rejected when no speaker was recognised, the record is marked uncertain, the
    score is below the calibrated threshold, or the lead over the runner-up is
    zero/ambiguous or below the required margin.
    """
    if not isinstance(record, dict):
        return None, "voice-unavailable"
    raw_name = record.get("username")
    name = raw_name.strip().lower() if isinstance(raw_name, str) else ""
    if not name:
        return None, "no-speaker-recognised"
    if record.get("matched") is False or record.get("confident") is False:
        return None, "recognition-not-confident"
    top = [c for c in (record.get("top") or []) if isinstance(c, dict)]
    scores = [s for s in (_number(c.get("score")) for c in top) if s is not None]
    score = _number(record.get("score"))
    if score is None and scores:
        score = scores[0]
    threshold = _number(record.get("threshold"))
    if threshold is not None and (score is None or score < threshold):
        return None, "score-below-threshold"
    need = _number(record.get("margin_needed"))
    if need is None:
        need = CONFIDENT_CROSS_AGE_MARGIN if record.get("cross_age") is True else CONFIDENT_MIN_MARGIN
    leads: list[float] = []
    if len(scores) >= 2:
        leads.append(scores[0] - scores[1])
    stored_margin = _number(record.get("margin"))
    if stored_margin is not None:
        leads.append(stored_margin)
    if leads:
        lead = min(leads)
        if lead <= 0:
            return None, "ambiguous-or-tied-candidates"
        if lead < need:
            return None, "margin-below-threshold"
    return name, None


#: A command that was not recognised but scored close to someone may become a
#: candidate sample for the person its satellite is assigned to (identity's
#: ``/api/voice/candidate``). Its signature is kept this long, under the
#: transcript, for the gateway to take; never logged, never stored elsewhere.
CANDIDATE_MIN_SCORE = 0.55
CANDIDATE_MIN_SPEECH_SECONDS = 1.5


def candidate_key(text: str) -> str | None:
    words = normalize(text)
    return "voice:candidate:" + hashlib.sha256(words.encode()).hexdigest() if words else None


def worth_offering(verdict: dict | None) -> bool:
    """Whether an unrecognised command is close enough to anyone to offer as a candidate."""
    if not verdict or verdict.get("matched") or not verdict.get("embedding"):
        return False
    speech = verdict.get("speech_seconds")
    if not isinstance(speech, (int, float)) or speech < CANDIDATE_MIN_SPEECH_SECONDS:
        return False
    best = (verdict.get("candidates") or [None])[0]
    score = best.get("score") if isinstance(best, dict) else None
    return isinstance(score, (int, float)) and score >= CANDIDATE_MIN_SCORE


#: A command whose voice is nobody enrolled may be a new person in the house. It
#: is only called that when it is far from every profile, not when it is merely
#: unsure between two people or a little under the threshold:
#:
#: * its best score is under ``NEW_VOICE_MAX_SCORE``. That is identity's
#:   ``CANDIDATE_MIN_SCORE``, so a command that could be offered as a sample of
#:   someone's voice is never also called new. On the live satellites
#:   (2026-11, one profile enrolled) unrecognised commands scored in two groups,
#:   0.45 to 0.55 and 0.58 to 0.70; 0.55 sits in the gap between them;
#: * it is at least ``NEW_VOICE_GAP`` under the household threshold (0.72 to
#:   0.90 once calibrated), so even a low threshold leaves a wide band of "not sure";
#: * it had ``NEW_VOICE_MIN_SPEECH_SECONDS`` of speech (enrolment's own minimum)
#:   and, when measured, speech at least ``NEW_VOICE_MIN_SNR_DB`` over the room
#:   (enrolment's quality bar): a short or noisy clip gives a signature of the room.
#:
#: Its signature is kept briefly under the transcript (``new_voice_key``) for the
#: gateway, which knows the satellite; identity keeps an anonymous cluster for a
#: week and never makes a profile from it.
NEW_VOICE_MAX_SCORE = 0.55
NEW_VOICE_GAP = 0.15
NEW_VOICE_MIN_SPEECH_SECONDS = 2.0
NEW_VOICE_MIN_SNR_DB = 12.0


def new_voice_key(text: str) -> str | None:
    words = normalize(text)
    return "voice:newvoice:take:" + hashlib.sha256(words.encode()).hexdigest() if words else None


def looks_new(verdict: dict | None) -> bool:
    """Whether an unrecognised command sounds like nobody enrolled at all (see above)."""
    if not verdict or verdict.get("matched") or not verdict.get("embedding"):
        return False
    if verdict.get("nobody_enrolled") or verdict.get("error"):
        return False
    speech = verdict.get("speech_seconds")
    if not isinstance(speech, (int, float)) or speech < NEW_VOICE_MIN_SPEECH_SECONDS:
        return False
    snr = verdict.get("snr_db")
    if isinstance(snr, (int, float)) and snr < NEW_VOICE_MIN_SNR_DB:
        return False
    candidates = [c for c in verdict.get("candidates") or [] if isinstance(c, dict)]
    scores = [c.get("score") for c in candidates]
    if not scores or not all(isinstance(x, (int, float)) for x in scores):
        return False
    best = max(scores)
    threshold = verdict.get("threshold")
    if isinstance(threshold, (int, float)) and best > threshold - NEW_VOICE_GAP:
        return False
    return best < NEW_VOICE_MAX_SCORE


def decode(raw: str | bytes | bytearray | None) -> str | None:
    """The recognised username in a stored record, if it is one."""
    if not isinstance(raw, (str, bytes, bytearray)):
        return None
    try:
        found = json.loads(raw) if raw else None
    except (ValueError, TypeError):
        return None
    name = found.get("username") if isinstance(found, dict) else None
    return name if isinstance(name, str) and name else None

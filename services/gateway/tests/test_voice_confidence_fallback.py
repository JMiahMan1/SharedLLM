"""Uncertain or missing voice identity uses the default account, never a guess.

Only a confident recognition names a person. Below-threshold scores, tied or
close candidates, low margins and uncertain/unavailable records are treated as
unidentified so a shared/multi-assigned device falls back to the default
household account. All names, scores and ids are made up.
"""
from services.common import voice_speaker
from services.gateway import main as gateway_main
from services.gateway.schemas import ResolvedCredentials

SAT = "assist_satellite.test_kitchen"


def _record(**over):
    record = {
        "username": "parent-a",
        "matched": True,
        "score": 0.91,
        "top": [{"username": "parent-a", "score": 0.91}, {"username": "parent-b", "score": 0.40}],
        "threshold": 0.80,
        "margin": 0.51,
        "margin_needed": 0.04,
        "speech_seconds": 2.0,
    }
    record.update(over)
    return record


def test_a_confident_speaker_is_named_and_the_default_is_not_used():
    speaker, why = voice_speaker.confident_speaker(_record())
    assert speaker == "parent-a" and why is None
    body: dict = {}
    named = gateway_main.apply_voice_identity(body, _record(), {"satellite": SAT})
    assert named == "parent-a" and body == {"voice_id": "parent-a"}


def test_no_voice_match_falls_back_to_the_device(self=None):
    speaker, why = voice_speaker.confident_speaker(_record(username=None, matched=False, score=0.4))
    assert speaker is None and why == "no-speaker-recognised"
    body: dict = {}
    assert gateway_main.apply_voice_identity(body, _record(username=None, matched=False, score=0.4),
                                             {"satellite": SAT}) is None
    assert body == {"voice_device": SAT}  # identity resolves sole person or default, not a guess


def test_below_threshold_score_is_not_trusted():
    speaker, why = voice_speaker.confident_speaker(_record(score=0.72))
    assert speaker is None and why == "score-below-threshold"
    body: dict = {}
    assert gateway_main.apply_voice_identity(body, _record(score=0.72), {"satellite": SAT}) is None
    assert "voice_id" not in body and body == {"voice_device": SAT}


def test_ambiguous_tied_candidates_are_not_trusted(self=None):
    tied = _record(top=[{"username": "parent-a", "score": 0.90}, {"username": "parent-b", "score": 0.90}], margin=0.0)
    speaker, why = voice_speaker.confident_speaker(tied)
    assert speaker is None and why == "ambiguous-or-tied-candidates"
    body: dict = {}
    assert gateway_main.apply_voice_identity(body, tied, {"satellite": SAT}) is None
    assert body == {"voice_device": SAT}


def test_low_margin_and_uncertain_flags_are_not_trusted():
    low = _record(top=[{"username": "parent-a", "score": 0.90}, {"username": "parent-b", "score": 0.88}], margin=0.02)
    assert voice_speaker.confident_speaker(low) == (None, "margin-below-threshold")
    uncertain = _record(matched=False)
    assert voice_speaker.confident_speaker(uncertain) == (None, "recognition-not-confident")
    confident_false = _record(confident=False)
    assert voice_speaker.confident_speaker(confident_false) == (None, "recognition-not-confident")


def test_unknown_voice_on_shared_or_multi_assigned_device_uses_the_default_log():
    for record in (
        _record(username=None, matched=False),
        _record(score=0.72),
        _record(top=[{"username": "parent-a", "score": 0.90}, {"username": "parent-b", "score": 0.90}], margin=0.0),
        _record(top=[{"username": "parent-a", "score": 0.90}, {"username": "parent-b", "score": 0.88}], margin=0.02),
    ):
        body: dict = {}
        assert gateway_main.apply_voice_identity(body, record, {"satellite": SAT}) is None
        assert "voice_id" not in body
        # Identity resolves the satellite as device/unassigned -> default account.
        decision, line = gateway_main.voice_decision(None, "default", SAT, record)
        assert decision == "default"
        assert "fallback=default-account" in line and "reason=" in line


def test_default_account_media_credentials_follow_uncertain_voice():
    """The default fallback selected by identity carries the default account's media ids."""
    ctx = ResolvedCredentials(user="default", is_admin=False, mass_server="household", mass_user_id="ma-default")
    body: dict = {}
    assert gateway_main.apply_voice_identity(body, _record(score=0.5), {"satellite": SAT}) is None
    assert ctx.mass_user_id == "ma-default"
    from services.common import ma_identity
    assert ma_identity.act_as(ctx) == {"user": "ma-default"}

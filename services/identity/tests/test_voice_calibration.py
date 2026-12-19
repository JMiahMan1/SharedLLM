"""Calibrating the voice threshold on the household's own enrolled voices, the
child/adult guard, and candidate samples from assigned satellites.

Signatures are made-up vectors (a direction per person plus per-take noise):
no real voice or embedding is used anywhere here.
"""
import json
import math
import random

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity import hub_devices, voice
from services.identity.main import app, get_session, require_api_key, require_internal
from services.identity.models import GlobalSetting, User, VoiceCandidate, VoiceSignature

SATELLITE = "assist_satellite.test_bedroom"


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


def _direction(seed: int) -> list[float]:
    rng = random.Random(seed)
    return _unit([rng.gauss(0, 1) for _ in range(voice.DIMENSIONS)])


def _mix(a: list[float], b: list[float], share: float) -> list[float]:
    """A voice ``share`` of the way from ``a`` towards ``b`` (similar voices)."""
    return _unit([(1 - share) * x + share * y for x, y in zip(a, b, strict=True)])


def _take(base: list[float], n: int, wobble: float) -> list[float]:
    rng = random.Random(n * 7919 + int(base[0] * 1e6))
    return [x + rng.gauss(0, wobble / math.sqrt(voice.DIMENSIONS)) for x in base]


def _profile(username: str, base: list[float], takes: int = 4, wobble: float = 0.4, role: str = "father") -> dict:
    return {"username": username, "name": username.title(), "role": role,
            "samples": [{"embedding": _take(base, n, wobble)} for n in range(takes)]}


def test_nothing_enrolled_keeps_the_default():
    result = voice.calibrate([])
    assert result["status"] == "default" and result["threshold"] == voice.MATCH_THRESHOLD


def test_one_person_enrolled_stays_under_their_own_scores_and_inside_the_bounds():
    result = voice.calibrate([_profile("one", _direction(1))])
    assert result["status"] == "single"
    assert result["other_speaker"] is None
    assert voice.CALIBRATED_MIN_THRESHOLD <= result["threshold"] <= voice.CALIBRATED_MAX_THRESHOLD
    assert result["threshold"] <= result["same_speaker"]["min"]


def test_distinct_voices_are_separated_above_every_other_speaker_score():
    profiles = [_profile("a", _direction(1)), _profile("b", _direction(2)), _profile("c", _direction(3), role="child")]
    result = voice.calibrate(profiles)
    assert result["status"] == "separated"
    assert result["threshold"] > result["other_speaker"]["max"]
    assert result["same_speaker"]["p10"] >= result["threshold"]
    assert voice.MIN_MARGIN <= result["margin"] <= voice.MAX_MARGIN


def test_similar_voices_raise_the_threshold_and_say_so():
    a = _direction(1)
    profiles = [_profile("a", a, wobble=1.2), _profile("b", _mix(a, _direction(2), 0.25), wobble=1.2)]
    result = voice.calibrate(profiles)
    assert result["threshold"] >= result["other_speaker"]["max"] + voice.IMPOSTOR_SAFETY - 1e-9 \
        or result["threshold"] == voice.CALIBRATED_MAX_THRESHOLD
    assert result["status"] in ("separated", "overlap")


def test_a_calibration_never_contains_a_signature():
    result = voice.calibrate([_profile("a", _direction(1)), _profile("b", _direction(2))])
    text = json.dumps(result)
    assert "embedding" not in text and len(text) < 2000


def test_a_weak_lead_between_a_child_and_an_adult_says_nothing():
    candidates = [{"username": "kid", "name": "Kid", "score": 0.86, "group": "child"},
                  {"username": "dad", "name": "Dad", "score": 0.80, "group": "adult"}]
    # Same-group, this lead would be enough...
    same = [dict(c, group="adult") for c in candidates]
    assert voice.decide(same, 0.80, 0.05)["matched"] is True
    # ...across age groups it is not: fall through to the device or the default.
    verdict = voice.decide(candidates, 0.80, 0.05)
    assert verdict["matched"] is False and verdict["cross_age"] is True
    # A clear lead across age groups still identifies.
    clear = [dict(candidates[0], score=0.92), candidates[1]]
    assert voice.decide(clear, 0.80, 0.05)["matched_username"] == "kid"


def test_auto_samples_never_push_out_enrolled_ones():
    enrolled = [{"embedding": [1.0], "n": i} for i in range(voice.MAX_SAMPLES)]
    auto = [{"embedding": [1.0], "source": voice.AUTO_SOURCE, "n": i} for i in range(voice.MAX_AUTO_SAMPLES + 3)]
    kept = voice.trim(enrolled + auto)
    assert [s for s in kept if s.get("source") != voice.AUTO_SOURCE] == enrolled
    assert len([s for s in kept if s.get("source") == voice.AUTO_SOURCE]) == voice.MAX_AUTO_SAMPLES


# --- through the service ---------------------------------------------------------------


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    hub_devices.clear_cache()
    identity_main._calibration_cache.clear()
    with Session(engine) as session:
        session.add(User(username="default", is_admin=True, is_system_default=True))
        session.add(User(username="parent", display_name="Parent", is_admin=True, family_role="mother"))
        session.add(User(username="kid", display_name="Kid", family_role="child"))
        session.commit()
        for name, seed, role in (("parent", 11, "mother"), ("kid", 12, "child")):
            session.add(VoiceSignature(username=name, model=voice.MODEL, samples=json.dumps(
                _profile(name, _direction(seed), role=role)["samples"])))
        session.commit()
        yield session
    hub_devices.clear_cache()
    identity_main._calibration_cache.clear()


@pytest.fixture(name="client")
def client_fixture(session: Session):
    identity_main.engine = session.bind
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[require_internal] = lambda: True

    def _admin(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == "parent")).first()

    app.dependency_overrides[require_api_key] = _admin
    yield TestClient(app)
    app.dependency_overrides.clear()


def _assign(session, owner):
    hub_devices.sync(session, [{"hardware_id": "mac:02:00:00:00:00:09", "kind": "voice_satellite",
                                "name": "Test Bedroom", "entity_ids": [SATELLITE]}])
    hub_devices.assign(session, "hub:mac:02:00:00:00:00:09", {"owner_username": owner})


def test_identify_uses_the_stored_calibration(client, session):
    near_kid = _take(_direction(12), 99, 0.4)
    body = client.post("/api/voice/identify", json={"embedding": near_kid}).json()
    assert body["matched_username"] == "kid"
    assert body["calibration"] == "separated"
    stored = identity_main._voice_calibration(session)
    assert body["threshold"] == pytest.approx(stored["threshold"], abs=voice.CROSS_AGE_SCORE_LIFT + 1e-9)


def test_a_close_command_at_an_assigned_satellite_becomes_a_candidate_only(client, session):
    _assign(session, "kid")
    kid = _direction(12)
    far_field = _mix(kid, _direction(50), 0.45)  # the kid, but through a far-field microphone
    resp = client.post("/api/voice/candidate", json={"satellite": SATELLITE, "embedding": far_field,
                                                      "speech_seconds": 2.5}).json()
    assert resp["status"] == "PENDING"
    before = json.loads(session.get(VoiceSignature, "kid").samples)
    overview = client.get("/api/admin/voice").json()
    assert [c["username"] for c in overview["candidates"]] == ["kid"]
    assert "embedding" not in json.dumps(overview)
    # Nothing changed until the admin approves...
    assert json.loads(session.get(VoiceSignature, "kid").samples) == before
    cid = overview["candidates"][0]["id"]
    assert client.post(f"/api/admin/voice/candidates/{cid}").status_code == 200
    after = json.loads(session.get(VoiceSignature, "kid").samples)
    assert len(after) == len(before) + 1 and after[-1]["source"] == voice.AUTO_SOURCE
    assert after[: len(before)] == before


@pytest.mark.parametrize(("owner", "speech", "voice_of", "reason"), [
    (None, 2.5, lambda: _direction(12), "not assigned"),
    ("kid", 0.8, lambda: _direction(12), "too little speech"),
    # Close to the kid, but closer still to the parent.
    ("kid", 2.5, lambda: _mix(_direction(12), _direction(11), 0.52), "closer to someone else"),
    ("kid", 2.5, lambda: _direction(77), "not close"),
])
def test_candidates_are_refused_when_they_do_not_qualify(client, session, owner, speech, voice_of, reason):
    _assign(session, owner)
    resp = client.post("/api/voice/candidate", json={"satellite": SATELLITE, "embedding": voice_of(),
                                                      "speech_seconds": speech}).json()
    assert resp["status"] == "SKIPPED" and reason in resp["reason"]
    assert session.exec(select(VoiceCandidate)).all() == []


def test_a_rejected_candidate_is_gone_and_the_queue_is_capped(client, session, monkeypatch):
    _assign(session, "kid")
    monkeypatch.setattr(voice, "MAX_CANDIDATES", 2)
    for n in range(4):
        client.post("/api/voice/candidate", json={"satellite": SATELLITE, "embedding": _take(_direction(12), 200 + n, 0.8),
                                                   "speech_seconds": 3.0})
    rows = session.exec(select(VoiceCandidate)).all()
    assert len(rows) == 2
    assert client.delete(f"/api/admin/voice/candidates/{rows[0].id}").status_code == 200
    assert len(session.exec(select(VoiceCandidate)).all()) == 1


def test_recalibrating_is_admin_only_and_reports_scores_only(client, session):
    body = client.post("/api/admin/voice/calibrate").json()
    assert body["people"] == 2 and "embedding" not in json.dumps(body)

    def _kid(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == "kid")).first()

    app.dependency_overrides[require_api_key] = _kid
    assert client.post("/api/admin/voice/calibrate").status_code == 403
    assert client.get("/api/admin/voice").status_code == 403


def _household(people: int = 3) -> list[dict]:
    return [_profile(f"person{i}", _direction(i + 1)) for i in range(people)]


def test_a_quiet_household_still_names_the_right_person():
    """Every score sits under the absolute floor, yet the right person leads the cohort."""
    profiles = _household(3)
    quiet = [_mix(_direction(1), _direction(9), 0.5)]
    candidates = voice.rank(quiet[0], profiles)
    calibration = voice.calibrate(profiles)
    assert candidates[0]["score"] < calibration["threshold"]
    result = voice.decide(candidates, calibration["threshold"], calibration["margin"], calibration["relative"])
    assert result["matched"] is True
    assert result["matched_username"] == "person0"
    assert result["decided_by"] == "cohort"
    assert result["relative"] >= result["relative_needed"]


def test_the_measured_ambiguous_clip_names_nobody():
    """A live request scored 0.78 with the next person at 0.756: the cohort says
    the leader is above the house mean, but two-hundredths is a coin toss, so it
    falls back to the household rather than answer in the wrong person's voice."""
    candidates = [
        {"username": "jeremiah", "name": "Jeremiah", "score": 0.78, "group": "adult"},
        {"username": "zachary", "name": "Zachary", "score": 0.756, "group": "adult"},
        {"username": "noah", "name": "Noah", "score": 0.604, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.752, 0.08, 0.03)
    assert result["relative"] >= result["relative_needed"]
    assert result["margin"] < result["margin_needed"]
    assert result["matched"] is False


def test_a_near_tie_inside_the_cohort_is_left_unmatched():
    candidates = [
        {"username": "jeremiah", "name": "Jeremiah", "score": 0.78, "group": "adult"},
        {"username": "zachary", "name": "Zachary", "score": 0.775, "group": "adult"},
        {"username": "noah", "name": "Noah", "score": 0.77, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.752, 0.08, 0.03)
    assert result["matched"] is False
    assert result["decided_by"] is None


def test_a_lone_profile_has_no_cohort_and_falls_back_to_the_score():
    candidates = [{"username": "only", "name": "Only", "score": 0.83, "group": "adult"}]
    result = voice.decide(candidates, 0.78, 0.08, 0.03)
    assert result["relative"] is None
    assert result["matched"] is True
    assert result["decided_by"] == "score"
    weak = voice.decide([{"username": "only", "name": "Only", "score": 0.70, "group": "adult"}], 0.78, 0.08, 0.03)
    assert weak["matched"] is False


def test_a_stranger_never_rides_a_quiet_cohort():
    """Leading a cohort of quiet scores is not enough when the absolute score is weak."""
    candidates = [
        {"username": "a", "name": "A", "score": 0.62, "group": "adult"},
        {"username": "b", "name": "B", "score": 0.55, "group": "adult"},
        {"username": "c", "name": "C", "score": 0.54, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.78, 0.08, 0.03)
    assert result["relative"] >= result["relative_needed"]
    assert result["score"] < result["relative_floor"]
    assert result["matched"] is False


def test_a_child_and_an_adult_need_double_the_relative_lead():
    candidates = [
        {"username": "dad", "name": "Dad", "score": 0.79, "group": "adult"},
        {"username": "kid", "name": "Kid", "score": 0.76, "group": "child"},
        {"username": "other", "name": "Other", "score": 0.60, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.752, 0.08, 0.03)
    assert result["cross_age"] is True
    assert result["relative_needed"] == pytest.approx(0.06, abs=0.001)
    assert result["matched"] is False


def test_calibration_derives_a_relative_lead_from_the_household():
    calibration = voice.calibrate(_household(4))
    assert 0.02 <= calibration["relative"] <= 0.15
    assert calibration["relative_speaker"]["n"] >= 1
    assert calibration["relative_impostor"]["n"] >= 1


# --- Dynamic recalibration: per-person floors ------------------------------------------


def _five_profiles() -> list[dict]:
    """Three adults and two children, voices as distinct as real ones."""
    return [
        _profile("dad", _direction(1), role="father"),
        _profile("mom", _direction(3), role="mother"),
        _profile("uncle", _direction(4), role="father"),
        _profile("kid", _direction(2), role="child"),
        _profile("teen", _direction(5), role="teen"),
    ]


def test_adding_a_profile_does_not_raise_an_adults_own_floor():
    three = _five_profiles()[:3]
    before = voice.calibrate(three)
    after = voice.calibrate(three + _five_profiles()[3:])
    assert before["key"] != after["key"]
    assert after["people"] == 5
    for username in ("dad", "mom", "uncle"):
        assert after["thresholds"][username] <= before["thresholds"][username] + 1e-9


def test_an_adult_voice_is_still_recognised_after_two_children_enrol():
    """Three enrolled, then a child and a teen join: the adult's own scores must
    still be accepted. The old single household threshold moved up with the new
    profiles and started rejecting the adults."""
    three = _five_profiles()[:3]
    five = _five_profiles()
    for profiles in (three, five):
        calibration = voice.calibrate(profiles)
        probe = _take(_direction(1), 70, 0.6)  # dad, far-field
        decision = voice.decide(voice.rank(probe, profiles), calibration["threshold"],
                                calibration["margin"], calibration["relative"], calibration["thresholds"])
        assert decision["matched_username"] == "dad"


def test_a_low_margin_between_an_adult_and_a_child_stays_unmatched():
    """Two adults and a child whose voice is close to the mother's: the mother's
    take ties with the child's and must come back as "not sure"."""
    mom = _direction(3)
    profiles = [
        _profile("dad", _direction(1), role="father"),
        _profile("mom", mom, role="mother"),
        _profile("kid", _mix(mom, _direction(8), 0.12), role="child"),
    ]
    calibration = voice.calibrate(profiles)
    probe = _take(mom, 71, 0.9)
    decision = voice.decide(voice.rank(probe, profiles), calibration["threshold"],
                            calibration["margin"], calibration["relative"], calibration["thresholds"])
    assert decision["margin"] < decision["margin_needed"]
    assert decision["matched"] is False


def _enroll_directly(session: Session, username: str, base: list[float], role: str = "father",
                     extra: list[float] | None = None, drop_cache: bool = True) -> None:
    """A profile written straight to the table, as another worker would."""
    samples = _profile(username, base, role=role)["samples"]
    if extra is not None:
        samples = [*samples, {"embedding": extra}]
    user = session.exec(select(User).where(User.username == username)).first()
    if user is None:
        user = User(username=username, display_name=username.title(), family_role=role)
    row = session.get(VoiceSignature, username) or VoiceSignature(username=username, model=voice.MODEL)
    row.samples = json.dumps(samples)
    session.add(row)
    session.add(user)
    session.commit()
    if drop_cache:
        identity_main._calibration_cache.clear()


def test_the_stored_calibration_follows_enrolling_and_forgetting(client, session):
    """Through the API: a new profile recalibrates at once, and erasing it puts
    the earlier calibration back."""
    before = identity_main._voice_calibration(session)
    assert before["people"] == 2

    _enroll_directly(session, "teen", _direction(31), role="teen")
    after = identity_main._voice_calibration(session)
    assert after["people"] == 3 and after["key"] != before["key"]

    session.delete(session.get(VoiceSignature, "teen"))
    user = session.exec(select(User).where(User.username == "teen")).first()
    user.voice_fingerprint = None
    session.add(user)
    session.commit()
    reverted = identity_main._voice_calibration(session)
    assert reverted["key"] == before["key"]
    assert reverted["threshold"] == before["threshold"]
    assert reverted["thresholds"] == before["thresholds"]


def test_a_changed_profile_recalibrates_without_an_admin_tap(client, session):
    """A profile changed by another worker leaves the in-memory copy stale; the
    stored key is what says so."""
    identity_main._voice_calibration(session)
    assert identity_main._calibration_cache
    _enroll_directly(session, "parent", _direction(11), role="mother", extra=_take(_direction(11), 40, 0.3),
                     drop_cache=False)
    after = identity_main._voice_calibration(session)
    assert after["people"] == 2
    assert after["per_person"][0]["samples"] == 5


def test_admin_recalibration_drops_the_cache_and_reports_names_free_scores(client, session):
    first = identity_main._voice_calibration(session)
    assert identity_main._calibration_cache
    body = client.post("/api/admin/voice/calibrate").json()
    assert body["key"] == first["key"]
    assert "embedding" not in json.dumps(body)
    assert set(body["thresholds"]) == {"parent", "kid"}


def test_a_stale_stored_calibration_with_an_old_key_is_redone(client, session):
    session.add(GlobalSetting(key=identity_main.CALIBRATION_SETTING,
                              value=json.dumps({"key": "deadbeefdeadbeef", "version": voice.CALIBRATION_VERSION,
                                                "threshold": 0.95, "margin": 0.5})))
    session.commit()
    identity_main._calibration_cache.clear()
    fresh = identity_main._voice_calibration(session)
    assert fresh["key"] != "deadbeefdeadbeef" and fresh["threshold"] < 0.95
    stored = json.loads(session.exec(select(GlobalSetting).where(
        GlobalSetting.key == identity_main.CALIBRATION_SETTING)).first().value)
    assert stored["key"] == fresh["key"]


def test_identify_reports_the_effective_threshold_it_used(client, session):
    body = client.post("/api/voice/identify", json={"embedding": _take(_direction(12), 99, 0.4)}).json()
    calibration = identity_main._voice_calibration(session)
    assert body["household_threshold"] == calibration["threshold"]
    if body["personal_threshold"] < calibration["threshold"]:
        assert body["threshold"] == body["personal_threshold"]
    else:
        assert body["threshold"] >= calibration["threshold"]


def test_an_explicit_threshold_still_wins_over_a_generous_floor():
    candidates = [{"username": "dad", "name": "Dad", "score": 0.75, "group": "adult"}]
    generous = voice.decide(candidates, 0.7, 0.04, 0.03, {"dad": 0.70})
    assert generous["matched"] is True
    named = voice.decide(candidates, 0.78, 0.04, 0.03, {"dad": 0.85})
    assert named["matched"] is False
    assert named["threshold"] == pytest.approx(0.78)


def test_a_clear_adult_lead_over_a_child_is_accepted_at_a_drifted_household_threshold():
    """The live rejections of December 19: an adult at their loft satellite scored
    0.814 with a child second at 0.654 (lead 0.16) while the household threshold
    had drifted to 0.84, and the fixed 0.03 cross-age lift made the bar 0.87."""
    candidates = [
        {"username": "adult_a", "name": "Adult A", "score": 0.814, "group": "adult"},
        {"username": "child_a", "name": "Child A", "score": 0.654, "group": "child"},
        {"username": "adult_b", "name": "Adult B", "score": 0.61, "group": "adult"},
        {"username": "child_b", "name": "Child B", "score": 0.55, "group": "child"},
    ]
    drifted = voice.decide(candidates, 0.84, 0.10, 0.03)
    assert drifted["threshold"] == pytest.approx(0.85)
    # ...where only the cohort route can still answer, not the person's score.
    assert drifted["decided_by"] == "cohort"
    # The person's own floor, measured on their own takes, is 0.80; a lead of
    # 0.16 over the child is not an ambiguity, so only 0.01 of lift applies.
    own = voice.decide(candidates, 0.84, 0.10, 0.03, {"adult_a": 0.80})
    assert own["threshold"] == pytest.approx(0.81)
    assert own["personal_threshold"] == pytest.approx(0.80)
    assert own["household_threshold"] == pytest.approx(0.84)
    assert own["matched_username"] == "adult_a" and own["decided_by"] == "score"


def test_a_low_margin_against_a_child_stays_unmatched_even_with_a_lead():
    """The other live case: the adult scored 0.784 with a child at 0.771 (lead
    0.013) - close scores across age groups must come back as "not sure"."""
    candidates = [
        {"username": "adult_a", "name": "Adult A", "score": 0.784, "group": "adult"},
        {"username": "child_a", "name": "Child A", "score": 0.771, "group": "child"},
        {"username": "child_b", "name": "Child B", "score": 0.60, "group": "child"},
        {"username": "adult_b", "name": "Adult B", "score": 0.55, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.827, 0.10, 0.03, {"adult_a": 0.78})
    assert result["threshold"] == pytest.approx(0.81)
    assert result["margin"] < result["margin_needed"]
    assert result["matched"] is False and result["decided_by"] is None


def test_a_cross_age_near_tie_keeps_the_full_lift():
    """A lead under the cross-age margin gets the whole lift, so two people who
    sound alike across generations are never separated by rounding."""
    candidates = [
        {"username": "adult_a", "name": "Adult A", "score": 0.80, "group": "adult"},
        {"username": "child_a", "name": "Child A", "score": 0.72, "group": "child"},
    ]
    result = voice.decide(candidates, 0.76, 0.10, 0.03, {"adult_a": 0.76})
    assert result["threshold"] == pytest.approx(0.79)
    assert result["matched"] is False
    # Lifted just over the line by the lead, it is accepted.
    assert voice.decide([dict(candidates[0], score=0.795), candidates[1]], 0.76, 0.10, 0.03,
                        {"adult_a": 0.76})["matched"] is False
    assert voice.decide([dict(candidates[0], score=0.85), candidates[1]], 0.76, 0.10, 0.03,
                        {"adult_a": 0.76})["matched"] is True


def test_a_parent_is_not_refused_because_a_child_is_second():
    """Three live requests were rejected this way: the parent led by 0.16-0.18
    with their own child as runner-up, and the doubling asked for 0.20."""
    candidates = [
        {"username": "dad", "name": "Dad", "score": 0.813, "group": "adult"},
        {"username": "kid", "name": "Kid", "score": 0.635, "group": "child"},
        {"username": "other", "name": "Other", "score": 0.58, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.72, 0.10, 0.03)
    assert result["margin_needed"] == pytest.approx(0.10, abs=0.001)
    assert result["matched_username"] == "dad" and result["decided_by"] == "score"


def test_a_quiet_clip_beside_a_child_still_stands_out():
    """Under the old floor this clip was 0.73 against 0.752 and went to the default."""
    candidates = [
        {"username": "dad", "name": "Dad", "score": 0.73, "group": "adult"},
        {"username": "kid", "name": "Kid", "score": 0.60, "group": "child"},
        {"username": "other", "name": "Other", "score": 0.52, "group": "adult"},
    ]
    result = voice.decide(candidates, 0.752, 0.08, 0.03)
    assert result["score"] < result["threshold"]
    assert result["matched_username"] == "dad" and result["decided_by"] == "cohort"


def test_a_calibration_from_an_older_version_is_not_reused():
    current = {"key": "ge2e:abc", "version": voice.CALIBRATION_VERSION, "threshold": 0.72}
    assert voice.calibration_is_current(current, "ge2e:abc") is True
    assert voice.calibration_is_current({**current, "version": voice.CALIBRATION_VERSION - 1}, "ge2e:abc") is False
    assert voice.calibration_is_current({"key": "ge2e:abc", "threshold": 0.782}, "ge2e:abc") is False
    assert voice.calibration_is_current(None, "ge2e:abc") is False
    assert voice.calibration_is_current(current, "ge2e:other") is False


def test_the_windows_of_a_quiet_command_carry_the_voice_the_mean_lost():
    """A short command is one or two 1.6 s windows; their mean sits near nobody."""
    base = _direction(1)
    dad = _profile("dad", base, takes=4, wobble=0.4)
    # Two clean windows of dad, but an average that has drifted towards another voice.
    windows = [_take(base, 10, 0.05), _take(base, 11, 0.05)]
    embedding = _mix(base, _direction(9), 0.55)

    without = voice.rank(embedding, [dad])[0]
    with_windows = voice.rank(embedding, [dad], windows)[0]

    assert without["window_score"] is None
    assert with_windows["window_score"] is not None
    assert with_windows["score"] > without["score"]
    assert with_windows["score"] >= 0.8


def test_one_lucky_window_is_not_enough_to_name_someone():
    """Two windows have to agree: a single glimpse of the room could resemble anyone."""
    base, stranger = _direction(2), _direction(7)
    dad = _profile("dad", base, takes=4, wobble=0.4)
    windows = [_take(stranger, 20, 0.02), _take(base, 21, 0.6)]

    scored = voice.rank(_mix(base, stranger, 0.5), [dad], windows)[0]

    assert scored["window_score"] is not None
    assert scored["score"] < 0.8


def test_a_take_keeps_its_windows_only_when_they_are_usable():
    good = _direction(3)
    assert voice.valid_partials([good, [1.0, 2.0], "nonsense"]) == [good]
    assert voice.valid_partials(None) == []
    assert len(voice.valid_partials([good] * 20)) == voice.MAX_PARTIALS

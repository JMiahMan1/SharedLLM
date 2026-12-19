"""Voice enrollment and identification against locally computed signatures.

The signature itself comes from the execution service's model; here it is
replaced by fixed vectors per person (plus per-take variation), so these
tests cover what identity owns: keeping samples, refusing a take that is not
the same person, and deciding who is speaking.
"""
import json
import random

import pytest
from fastapi import Depends, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity import voice
from services.identity.main import app, get_session, require_api_key, require_internal
from services.identity.models import User, VoicePendingEnrolment, VoiceSignature


def _voice_of(seed: int) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(0, 1) for _ in range(voice.DIMENSIONS)]


VOICES = {"alex": _voice_of(1), "sam": _voice_of(2), "leo": _voice_of(3)}


def _take(who: str, n: int, wobble: float = 0.15) -> list[float]:
    """Another recording of ``who``: their voice plus a little variation."""
    rng = random.Random(f"{who}:{n}")
    return [x + rng.gauss(0, wobble) for x in VOICES[who]]


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(id=1, username="alex", display_name="Alex", is_admin=True))
        session.add(User(id=2, username="sam", display_name="Sam"))
        session.add(User(id=3, username="leo", display_name="Leo"))
        session.commit()
        yield session


@pytest.fixture(name="client")
def client_fixture(session: Session, monkeypatch):
    identity_main.engine = session.bind
    spoken: list[list[float]] = []

    async def _signature(_file):
        if not spoken:
            raise HTTPException(status_code=422, detail="Only 0.4s of speech was heard")
        return {"embedding": spoken.pop(0), "speech_seconds": 4.2, "model": voice.MODEL}

    monkeypatch.setattr(identity_main, "_voice_signature_of", _signature)
    app.dependency_overrides[require_internal] = lambda: None
    client = TestClient(app)
    client.spoken = spoken
    client.act_as = lambda username: _act_as(username)
    _act_as("alex")
    yield client
    app.dependency_overrides = {}


def _act_as(username: str) -> None:
    def _require(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == username)).first()

    app.dependency_overrides[require_api_key] = _require


def _say(client, embedding, path="/api/users/me/enroll"):
    client.spoken.append(embedding)
    return client.post(path, files={"file": ("take.webm", b"audio", "audio/webm")})


def _enroll(client, who: str, takes: int = voice.MIN_SAMPLES):
    client.act_as(who)
    for n in range(takes):
        assert _say(client, _take(who, n)).status_code == 200


def test_enrollment_needs_several_takes_before_it_counts(client, session):
    assert client.get("/api/users/me/voice").json()["enrolled"] is False
    for n in range(voice.MIN_SAMPLES):
        body = _say(client, _take("alex", n)).json()
        assert body["samples"] == n + 1
        assert body["enrolled"] is (n + 1 >= voice.MIN_SAMPLES)
    user = session.exec(select(User).where(User.username == "alex")).one()
    session.refresh(user)
    assert user.voice_fingerprint and user.voice_fingerprint.startswith("ge2e:")
    status = client.get("/api/users/me/voice").json()
    assert status["enrolled"] and status["consistency"] > 0.9


def test_a_take_from_someone_else_is_refused(client):
    _say(client, _take("alex", 0))
    refused = _say(client, _take("sam", 0))
    assert refused.status_code == 422 and "does not sound like your earlier" in refused.json()["detail"]
    assert client.get("/api/users/me/voice").json()["samples"] == 1


def test_too_little_speech_is_reported_not_stored(client):
    bad = client.post("/api/users/me/enroll", files={"file": ("take.webm", b"audio", "audio/webm")})
    assert bad.status_code == 422 and "speech" in bad.json()["detail"]
    assert client.get("/api/users/me/voice").json()["samples"] == 0


def test_only_the_newest_takes_are_kept(client):
    for n in range(voice.MAX_SAMPLES + 2):
        _say(client, _take("alex", n))
    assert client.get("/api/users/me/voice").json()["samples"] == voice.MAX_SAMPLES


def test_identify_names_the_right_person(client):
    for who in VOICES:
        _enroll(client, who)
    for who in VOICES:
        body = client.post("/api/voice/identify", json={"embedding": _take(who, 99)}).json()
        assert body["matched"] and body["matched_username"] == who
        assert body["candidates"][0]["name"] == who.capitalize()


def test_a_stranger_is_not_matched_but_the_ranking_is_returned(client):
    for who in VOICES:
        _enroll(client, who)
    body = client.post("/api/voice/identify", json={"embedding": _voice_of(42)}).json()
    assert body["matched"] is False and body["matched_username"] is None
    assert len(body["candidates"]) == 3


def test_two_close_voices_are_not_guessed_between(client):
    """Above the threshold for both but with no clear lead: no match."""
    _enroll(client, "alex")
    VOICES["leo"] = [x + random.Random(7).gauss(0, 0.05) for x in VOICES["alex"]]
    try:
        _enroll(client, "leo")
        body = client.post("/api/voice/identify", json={"embedding": _take("alex", 50)}).json()
        assert body["score"] >= voice.MATCH_THRESHOLD and body["margin"] < voice.MATCH_MARGIN
        assert body["matched"] is False
    finally:
        VOICES["leo"] = _voice_of(3)


def test_identify_before_anyone_enrolled_is_404(client):
    _say(client, _take("alex", 0))  # one take is not a profile yet
    assert client.post("/api/voice/identify", json={"embedding": _take("alex", 1)}).status_code == 404


def test_identify_refuses_a_malformed_signature(client):
    _enroll(client, "alex")
    assert client.post("/api/voice/identify", json={"embedding": [1.0, 2.0]}).status_code == 422
    other_model = {"embedding": _take("alex", 1), "model": "openvoice"}
    assert client.post("/api/voice/identify", json=other_model).status_code == 422


def test_checking_my_voice_scores_against_everyone(client):
    _enroll(client, "sam")
    _enroll(client, "alex")
    me = _say(client, _take("alex", 77), "/api/users/me/voice/check").json()
    assert me["is_me"] is True
    not_me = _say(client, _take("sam", 77), "/api/users/me/voice/check").json()
    assert not_me["is_me"] is False and not_me["matched_username"] == "sam"


def test_checking_before_enrolling_says_what_to_do(client):
    resp = _say(client, _take("alex", 0), "/api/users/me/voice/check")
    assert resp.status_code == 409 and "samples" in resp.json()["detail"]


def _learn(client, who: str, embedding=None):
    return client.post("/api/voice/learn", json={
        "username": who,
        "embedding": _take(who, 88) if embedding is None else embedding,
        "speech_seconds": 2.6,
        "model": voice.MODEL,
    })


def test_learning_adds_a_confident_take_to_an_enrolled_profile(client, session):
    _enroll(client, "alex")
    body = _learn(client, "alex").json()

    assert body["status"] == "STORED"
    assert body["samples"] == voice.MIN_SAMPLES + 1
    row = session.get(VoiceSignature, "alex")
    assert voice.load_samples(row.samples)[-1]["source"] == "learned"
    assert client.post("/api/voice/identify", json={"embedding": _take("alex", 101)}).json()["matched"] is True


def test_learning_refuses_a_take_from_someone_else(client):
    _enroll(client, "alex")
    refused = _learn(client, "alex", _take("sam", 5))

    assert refused.status_code == 422 and "does not sound like" in refused.json()["detail"]
    assert client.get("/api/users/me/voice").json()["samples"] == voice.MIN_SAMPLES


def test_learning_needs_an_enrolled_profile(client):
    assert _learn(client, "alex").status_code == 409


def test_learning_skips_a_recording_the_profile_already_has(client):
    _enroll(client, "alex")
    body = _learn(client, "alex", _take("alex", 0)).json()

    assert body["status"] == "SKIPPED" and body["samples"] == voice.MIN_SAMPLES


def test_learning_keeps_the_newest_samples(client):
    _enroll(client, "alex", takes=voice.MAX_SAMPLES)
    for n in range(voice.MAX_SAMPLES):
        assert _learn(client, "alex", _take("alex", 90 + n)).status_code == 200

    assert client.get("/api/users/me/voice").json()["samples"] == voice.MAX_SAMPLES


def test_forgetting_erases_the_profile(client, session):
    _enroll(client, "alex")
    assert client.delete("/api/users/me/voice").json()["samples"] == 0
    assert session.get(VoiceSignature, "alex") is None
    user = session.exec(select(User).where(User.username == "alex")).one()
    session.refresh(user)
    assert user.voice_fingerprint is None


# --- Recalibration follows every profile change (dynamic calibration) ------------------


def _calibration_key(session: Session) -> str:
    return identity_main._voice_calibration(session)["key"]


def test_calibration_follows_enrolling_learning_approving_and_forgetting(client, session):
    """Every mutation recalculates at once (the in-memory copy is dropped), so a
    person enrolled a minute ago is recognised without an admin tap."""
    identity_main._calibration_cache.clear()
    empty = identity_main._voice_calibration(session)
    assert empty["people"] == 0 and empty["status"] == "default"

    _enroll(client, "alex")
    after_enroll = identity_main._voice_calibration(session)
    assert after_enroll["key"] != empty["key"] and after_enroll["people"] == 1
    assert after_enroll["status"] == "single"
    assert "alex" in after_enroll["thresholds"]

    assert _learn(client, "alex").json()["status"] == "STORED"
    after_learn = identity_main._voice_calibration(session)
    assert after_learn["key"] != after_enroll["key"]

    client.act_as("alex")
    client.post("/api/voice/enroll", json={
        "username": "alex", "embedding": _take("alex", 120), "speech_seconds": 3.0,
        "model": voice.MODEL, "session": "s9",
    })
    after_satellite = identity_main._voice_calibration(session)
    assert after_satellite["key"] != after_learn["key"]

    client.delete("/api/users/me/voice")
    reverted = identity_main._voice_calibration(session)
    assert reverted["people"] == 0 and reverted["status"] == "default"
    assert reverted["key"] != after_satellite["key"]
    assert reverted["thresholds"] == {}


def test_a_profile_change_elsewhere_does_not_serve_the_cached_calibration(client, session):
    """Another process writes the profile and leaves our copy stale: the stored
    key no longer matches, so the next identification recalibrates."""
    _enroll(client, "alex")
    _enroll(client, "sam")
    before = identity_main._voice_calibration(session)
    assert identity_main._calibration_cache
    row = session.get(VoiceSignature, "sam")
    session.refresh(row)
    samples = voice.load_samples(row.samples)
    samples[-1] = {"embedding": _take("sam", 77, wobble=0.5)}
    row.samples = json.dumps(samples)
    session.add(row)
    session.commit()
    after = identity_main._voice_calibration(session)
    assert after["key"] != before["key"]
    assert {p["username"]: p["samples"] for p in after["per_person"]}["sam"] == voice.MIN_SAMPLES


def test_recalibrating_reports_no_signature_and_the_persons_own_threshold(client, session):
    _enroll(client, "alex")
    _enroll(client, "sam")
    body = identity_main._voice_calibration(session)
    assert "embedding" not in json.dumps(body)
    assert set(body["thresholds"]) == {p["username"] for p in body["per_person"]}


def test_profiles_lists_who_can_be_recognised_without_signatures(client):
    _enroll(client, "sam")
    _enroll(client, "alex", takes=1)
    body = client.get("/api/voice/profiles").json()
    assert body == {"profiles": [{"username": "sam", "name": "Sam", "samples": voice.MIN_SAMPLES}]}


def test_the_fingerprint_cannot_be_set_by_hand(client, session):
    client.patch("/api/users/me", json={"voice_fingerprint": "v1:forged"})
    user = session.exec(select(User).where(User.username == "alex")).one()
    session.refresh(user)
    assert user.voice_fingerprint is None


def _partials() -> list[list[float]]:
    return [[0.5] * voice.DIMENSIONS]


def test_require_approval_holds_takes_when_profile_exists(client, session):
    """require_approval=True stages takes in VoicePendingEnrolment even with a profile."""
    _enroll(client, "alex")
    with Session(identity_main.engine) as s:
        before = voice.load_samples(s.get(VoiceSignature, "alex").samples)
    body = client.post("/api/voice/enroll", json={
        "username": "alex", "embedding": _take("sam", 0), "speech_seconds": 3.0,
        "model": voice.MODEL, "session": "s1", "require_approval": True,
    })
    assert body.status_code == 200 and body.json()["status"] == "PENDING"
    # Profile untouched by the staged take.
    with Session(identity_main.engine) as s:
        assert voice.load_samples(s.get(VoiceSignature, "alex").samples) == before
    rows = session.exec(select(VoicePendingEnrolment).where(VoicePendingEnrolment.username == "alex")).all()
    assert len(rows) == 1
    assert voice.load_samples(rows[0].samples)[0]["source"] == "satellite"


def test_approving_pending_appends_partials_to_existing_profile(client, session):
    """Approving a pending enrolment appends the take (with partials) to the profile."""
    _enroll(client, "alex")
    client.post("/api/voice/enroll", json={
        "username": "alex", "embedding": _take("alex", 50), "speech_seconds": 3.0,
        "model": voice.MODEL, "session": "s1", "require_approval": True,
        "partials": _partials(),
    })
    client.act_as("alex")
    resp = client.post("/api/users/me/voice/pending/s1")
    assert resp.status_code == 200 and resp.json()["added"] >= 1
    row = session.get(VoiceSignature, "alex")
    samples = voice.load_samples(row.samples)
    appended = [s for s in samples if s.get("partials")]
    assert appended, "the approved take should keep its partials"
    assert appended[0]["source"] == "satellite"
    # Pending cleared.
    assert session.exec(select(VoicePendingEnrolment).where(VoicePendingEnrolment.username == "alex")).all() == []


def test_approving_pending_when_at_max_samples_keeps_all_new_takes(client, session):
    """Approving pending takes when already at MAX_SAMPLES keeps every newly
    approved take (with partials), displacing the oldest existing samples first
    (oldest without partials evicted first)."""
    _enroll(client, "alex", takes=voice.MAX_SAMPLES)  # 6 enrolled samples, no partials
    client.act_as("alex")
    for n in range(4):
        body = client.post("/api/voice/enroll", json={
            "username": "alex", "embedding": _take("alex", 100 + n),
            "speech_seconds": 3.0, "model": voice.MODEL, "session": "s1",
            "require_approval": True, "partials": _partials(),
        })
        assert body.status_code == 200, body.json()
        assert body.json()["status"] == "PENDING"
    resp = client.post("/api/users/me/voice/pending/s1")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["added"] == 4, resp.json()
    row = session.get(VoiceSignature, "alex")
    samples = voice.load_samples(row.samples)
    enrolled = [s for s in samples if s.get("source") != voice.AUTO_SOURCE]
    assert len(enrolled) == voice.MAX_SAMPLES, samples
    # All 4 newly approved takes (with partials) survived the displacement.
    new_takes = [s for s in enrolled
                 if s.get("source") == "satellite" and s.get("session") == "s1"]
    assert len(new_takes) == 4, samples
    assert all(s.get("partials") for s in new_takes), "new takes keep their partials"
    # Pending cleared.
    assert session.exec(select(VoicePendingEnrolment).where(
        VoicePendingEnrolment.username == "alex")).all() == []


def test_require_approval_false_still_stores_directly_to_profile(client, session):
    """Without require_approval, a matching take is stored straight to the profile (unchanged)."""
    _enroll(client, "alex")
    body = client.post("/api/voice/enroll", json={
        "username": "alex", "embedding": _take("alex", 60), "speech_seconds": 3.0,
        "model": voice.MODEL, "session": "s2",
    })
    assert body.status_code == 200 and body.json()["status"] == "STORED"
    with Session(identity_main.engine) as s:
        assert session.get(VoicePendingEnrolment, "s2") is None
        assert voice.load_samples(s.get(VoiceSignature, "alex").samples)[-1]["source"] == "satellite"


def test_older_voicependingenrolment_table_gains_require_approval(tmp_path, monkeypatch):
    """An old DB whose voicependingenrolment predates ``require_approval`` gains
    the column on startup instead of failing with "no such column"."""
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text('DROP TABLE voicependingenrolment'))
        conn.execute(text(
            'CREATE TABLE voicependingenrolment ('
            '"session" VARCHAR NOT NULL PRIMARY KEY, '
            '"username" VARCHAR NOT NULL, '
            '"satellite" VARCHAR, '
            '"model" VARCHAR NOT NULL, '
            '"samples" VARCHAR NOT NULL DEFAULT \'[]\', '
            '"created_at" DATETIME NOT NULL, '
            '"updated_at" DATETIME NOT NULL)'
        ))

    monkeypatch.setattr(identity_main, "engine", engine)
    identity_main._ensure_schema_upgrades()

    columns = {column["name"]: column for column in inspect(engine).get_columns("voicependingenrolment")}
    assert "require_approval" in columns
    assert not columns["require_approval"]["nullable"]
    assert str(columns["require_approval"]["default"]) == "0"

    # The migrated column is usable: a row can be inserted without specifying it.
    with Session(engine) as save:
        save.add(VoicePendingEnrolment(
            session="s1", username="alex", model=voice.MODEL, samples="[]",
        ))
        save.commit()
    with Session(engine) as check:
        assert check.get(VoicePendingEnrolment, "s1") is not None
        assert check.get(VoicePendingEnrolment, "s1").require_approval is False

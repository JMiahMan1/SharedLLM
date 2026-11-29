"""A device records its locks and app blocks; every way a parent unlocks is
kept on the server, and the child's parents can read the history and stats."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import Device, DeviceEvent, GuardRequest, User

PC_KEY = "gl_test-pc-key-kid"
DAD_PC_KEY = "gl_test-pc-key-dad"


@pytest.fixture
def family():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    main.engine = engine
    with Session(engine) as session:
        for person in (
            User(username="dad", family_role="father"),
            User(username="mom", family_role="mother"),
            User(username="kid", family_role="child", mother_username="mom", display_name="Kid"),
            User(username="sib", family_role="teen", mother_username="mom"),
            User(username="grown", family_role="adult_child"),
        ):
            session.add(person)
        session.commit()
        session.add(Device(device_key="pc-kid", kind="windows-pc", owner_username="kid", agent_key_hash=main.digest_secret(PC_KEY)))
        session.add(Device(device_key="pc-dad", kind="windows-pc", owner_username="dad", agent_key_hash=main.digest_secret(DAD_PC_KEY)))
        session.add(Device(device_key="phone-kid", kind="tablet", owner_username="kid"))
        session.add(Device(device_key="phone-old", kind="phone", owner_username="kid", revoked=True))
        session.add(Device(device_key="phone-grown", kind="phone", owner_username="grown"))
        session.commit()
    acting = {"as": "dad"}

    def caller():
        with Session(engine) as s:
            return s.exec(select(User).where(User.username == acting["as"])).first()

    app.dependency_overrides[require_api_key] = caller
    app.dependency_overrides[require_internal] = lambda: True

    def act(name, key=None):
        acting["as"] = name
        return TestClient(app, headers={"Authorization": f"Bearer {key or name + '-own-key'}"})

    yield act
    app.dependency_overrides = {}


def event(client_id, name, at=None, **extra):
    return {
        "id": client_id,
        "event": name,
        "at": at or datetime.now(UTC).isoformat(),
        "extra": extra,
    }


def post_events(family, events, device_key="phone-kid"):
    return family("kid").post("/api/guard/events", json={"device_key": device_key, "events": events})


def stored():
    with Session(main.engine) as s:
        return s.exec(select(DeviceEvent).order_by(DeviceEvent.at.asc())).all()


def unlock_rows(kind=None):
    rows = stored()
    out = []
    for row in rows:
        if row.event != "guardian_unlock":
            continue
        extra = json.loads(row.extra)
        if kind is None or extra.get("kind") == kind:
            out.append(extra)
    return out


def test_events_are_validated_sanitised_and_idempotent(family):
    first = post_events(family, [
        event("e1", "lock_started", reason="bedtime", source="clock", lock_id="lock-1"),
        event("e2", "app_blocked", package="com.google.android.youtube", why="limit", block_id="block-1"),
        event("e3", "not_a_guard_event"),
        {"event": "lock_ended", "extra": {}},  # no id
        {"id": "e5", "event": "lock_ended", "extra": {}, "at": "not a time"},
    ])
    assert first.status_code == 200, first.text
    assert first.json()["accepted"] == 2 and first.json()["rejected"] == 3

    again = post_events(family, [
        event("e1", "lock_started", reason="bedtime", source="clock", lock_id="lock-1"),
        event("e2", "app_blocked", package="com.google.android.youtube", why="limit", block_id="block-1"),
    ])
    assert again.status_code == 200
    assert again.json()["accepted"] == 0 and again.json()["duplicates"] == 2

    rows = stored()
    assert [r.event for r in rows] == ["lock_started", "app_blocked"]
    assert all(r.username == "kid" and r.device_key == "phone-kid" for r in rows)
    assert [r.client_id for r in rows] == ["e1", "e2"]
    assert json.loads(rows[0].extra)["reason"] == "bedtime"

    # A closed value set: an invented reason or ending falls back, never stored.
    odd = post_events(family, [
        event("e6", "lock_started", reason="homework", source="psychic", lock_id="lock-2"),
        event("e7", "lock_ended", reason="homework", how="because", lock_id="lock-2"),
    ])
    assert odd.json()["accepted"] == 2
    saved = {r.client_id: json.loads(r.extra) for r in stored()}
    assert saved["e6"]["reason"] == "" and saved["e6"]["source"] == "server"
    assert saved["e7"]["how"] == "unknown"


def test_only_the_registered_owner_may_report_for_a_device(family):
    payload = {"device_key": "phone-kid", "events": [event("e1", "lock_started", lock_id="l")]}
    assert family("mom").post("/api/guard/events", json=payload).status_code == 403
    assert post_events(family, [event("e1", "lock_started", lock_id="l")], device_key="phone-old").status_code == 403
    assert post_events(family, [event("e1", "lock_started", lock_id="l")], device_key="phone-grown").status_code == 403
    assert post_events(family, [event("e1", "lock_started", lock_id="l")], device_key="no-such-device").status_code == 403
    assert family("kid").post("/api/guard/events", json={"events": []}).status_code == 422


def test_history_pairs_a_restart_mid_lock_into_one_session(family):
    now = datetime.now(UTC)
    # The phone reported the start, restarted, kept the same lock id, and ended it.
    start = (now - timedelta(hours=3)).isoformat()
    end = (now - timedelta(hours=2)).isoformat()
    assert post_events(family, [
        event("start", "lock_started", at=start, reason="limit", source="server", lock_id="L1"),
        event("end", "lock_ended", at=end, reason="limit", how="time_granted", lock_id="L1", duration_s=3600),
        event("yt", "app_blocked", at=(now - timedelta(hours=3)).isoformat(),
              package="com.google.android.youtube", why="limit", block_id="B1"),
        event("yt-end", "app_unblocked", at=end, package="com.google.android.youtube", block_id="B1"),
        event("open", "lock_started", at=(now - timedelta(minutes=20)).isoformat(),
              reason="bedtime", source="clock", lock_id="L2"),
    ]).json()["accepted"] == 5

    with Session(main.engine) as s:
        s.add(DeviceEvent(
            device_key="phone-kid", username="kid", event="guardian_unlock",
            extra=json.dumps({
                "parent": "dad", "child": "kid", "kind": "bonus", "minutes": 30,
                "at": (now - timedelta(hours=2, minutes=20)).isoformat(),
                "lock_reason": "limit", "device_key": "phone-kid",
            }),
            at=(now - timedelta(hours=2, minutes=20)).isoformat(),
        ))
        s.commit()

    body = family("dad").get("/api/guardian/locks/kid?days=7").json()
    assert body["username"] == "kid" and body["days"] == 7 and len(body["daily"]) == 7
    assert [s["id"] for s in body["sessions"]] == ["L2", "L1"]
    l1 = next(s for s in body["sessions"] if s["id"] == "L1")
    assert (l1["reason"], l1["end"], l1["duration_s"], l1["how"], l1["unlocked_by"], l1["unlocked_kind"]) == (
        "limit", end, 3600, "time_granted", "dad", "bonus")
    assert next(s for s in body["sessions"] if s["id"] == "L2")["open"] is True
    assert body["summary"]["locks"] == 2
    assert body["summary"]["locked_minutes"] == 60
    assert body["summary"]["parent_unlocks"] == 1
    assert body["summary"]["by_parent"] == {"dad": 1}
    assert body["summary"]["by_unlock_kind"] == {"bonus": 1}
    assert body["summary"]["average_unlock_minutes"] == 40
    assert body["summary"]["by_reason"] == {"bedtime": 1, "limit": 1}
    assert body["summary"]["top_blocked_app"] == "com.google.android.youtube"
    assert body["app_blocks"][0]["package"] == "com.google.android.youtube"
    assert body["app_blocks"][0]["duration_minutes"] == 60

    assert sum(d["locks"] for d in body["daily"]) == 2
    assert sum(d["locked_minutes"] for d in body["daily"]) == 60
    assert sum(d["parent_unlocks"] for d in body["daily"]) == 1
    assert sum(d["by_unlock_kind"].get("bonus", 0) for d in body["daily"]) == 1
    assert sum(d["app_blocks"] for d in body["daily"]) == 1


def test_only_parents_who_manage_the_child_see_the_history(family):
    assert family("dad").get("/api/guardian/locks/kid").status_code == 200
    assert family("mom").get("/api/guardian/locks/kid").status_code == 200
    assert family("kid").get("/api/guardian/locks/kid").status_code == 403
    assert family("sib").get("/api/guardian/locks/kid").status_code == 403
    assert family("grown").get("/api/guardian/locks/kid").status_code == 403
    assert family("dad").get("/api/guardian/locks/kid?days=0").status_code == 422


def test_every_parent_unlock_path_leaves_a_record_with_the_lock_in_force(family):
    now = datetime.now(UTC)
    # A bedtime lock is in force, so each unlock below can name what it lifted.
    assert post_events(family, [
        event("lock", "lock_started", at=(now - timedelta(minutes=5)).isoformat(),
              reason="bedtime", source="server", lock_id="L1"),
    ]).json()["accepted"] == 1

    today = datetime.now(UTC).date().isoformat()
    assert family("dad").post("/api/screen-time/kid/bonus", json={"minutes": 30, "day": today}).status_code == 200
    bonus = unlock_rows("bonus")
    assert len(bonus) == 1 and (bonus[0]["parent"], bonus[0]["minutes"], bonus[0]["lock_reason"]) == ("dad", 30, "bedtime")

    assert family("dad").post("/api/screen-time/kid/pause", json={"until": (now + timedelta(hours=1)).isoformat()}).status_code == 200
    assert family("dad").post("/api/screen-time/kid/pause", json={"resume": True}).status_code == 200
    assert len(unlock_rows("pause_lifted")) == 1

    asked = family("kid").post("/api/screen-time/requests", json={"minutes": 30, "day": today, "note": "homework"})
    assert asked.status_code == 200, asked.text
    request_id = asked.json()["request"]["id"]
    assert family("mom").post(f"/api/screen-time/requests/{request_id}", json={"grant": True, "minutes": 20}).status_code == 200
    time_request = unlock_rows("time_request")
    assert len(time_request) == 1 and (time_request[0]["parent"], time_request[0]["minutes"]) == ("mom", 20)
    assert time_request[0]["requested_minutes"] == 30
    assert time_request[0]["requested_at"] and time_request[0]["latency_s"] >= 0

    with Session(main.engine) as s:
        site = GuardRequest(username="kid", kind="site", target="scratch.mit.edu", label="Scratch")
        s.add(site)
        s.commit()
        s.refresh(site)
        site_id = site.id
    assert family("dad").post(f"/api/guard/requests/{site_id}", json={"approve": True, "minutes": 30}).status_code == 200
    allowed = unlock_rows("allow_for_a_while")
    assert len(allowed) == 1 and (allowed[0]["app"], allowed[0]["minutes"]) == ("scratch.mit.edu", 30)

    with Session(main.engine) as s:
        ask = GuardRequest(username="kid", kind="app_unblock", target="com.google.android.youtube", label="YouTube")
        s.add(ask)
        s.commit()
        s.refresh(ask)
        app_request_id = ask.id
    assert family("dad").post(f"/api/guard/requests/{app_request_id}", json={"approve": True, "minutes": 45}).status_code == 200
    app_unlock = unlock_rows("app_unblock")
    assert len(app_unlock) == 1 and (app_unlock[0]["app"], app_unlock[0]["minutes"]) == ("com.google.android.youtube", 45)

    asked_unlock = family("kid", PC_KEY).post(
        "/api/guard/unlock-requests", json={"minutes": 30, "lock_reason": "bedtime"}
    )
    assert asked_unlock.status_code == 200, asked_unlock.text
    unlock_id = asked_unlock.json()["request"]["id"]
    # The parent's own session, not their PC's device key.
    assert family("dad").post(f"/api/guard/unlock-requests/{unlock_id}", json={"approve": True, "minutes": 15}).status_code == 200
    requested = unlock_rows("unlock_request")
    assert len(requested) == 1 and (requested[0]["parent"], requested[0]["minutes"]) == ("dad", 15)
    assert requested[0]["requested_minutes"] == 30

    assert family("dad").post(
        "/api/internal/guard/tamper/kid",
        json={"event": "offline_unlock", "detail": "mom", "device_key": "phone-kid"},
    ).status_code == 200
    offline = unlock_rows("offline_code")
    assert len(offline) == 1 and (offline[0]["parent"], offline[0]["minutes"]) == ("mom", 10)
    assert len(unlock_rows()) == 7


def test_a_parent_unlock_closes_a_session_the_device_never_reported(family):
    now = datetime.now(UTC)
    start = (now - timedelta(hours=1)).isoformat()
    unlocked = (now - timedelta(minutes=10)).isoformat()
    assert post_events(family, [
        event("start", "lock_started", at=start, reason="paused", source="server", lock_id="L1"),
    ]).json()["accepted"] == 1

    with Session(main.engine) as s:
        s.add(DeviceEvent(
            device_key="phone-kid", username="kid", event="guardian_unlock",
            extra=json.dumps({
                "parent": "dad", "child": "kid", "kind": "unlock_request", "minutes": 15,
                "at": unlocked, "lock_reason": "paused", "device_key": "phone-kid",
            }),
            at=unlocked,
        ))
        s.commit()

    body = family("dad").get("/api/guardian/locks/kid?days=7").json()
    session = body["sessions"][0]
    assert session["end"] == unlocked
    assert session["open"] is False
    assert session["how"] == "parent_unlock"
    assert session["unlocked_by"] == "dad"
    assert session["duration_minutes"] == 50
    assert body["summary"]["locked_minutes"] == 50

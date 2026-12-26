"""Asking a parent first: new apps, app permissions and blocked sites."""
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User


@pytest.fixture
def family():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    main.engine = engine
    with Session(engine) as session:
        for person in (
            User(username="dad", family_role="father"),
            User(username="mom", family_role="mother"),
            User(username="kid", family_role="child", mother_username="mom"),
            User(username="sib", family_role="teen", mother_username="mom"),
            User(username="grown", family_role="adult_child"),
        ):
            session.add(person)
        session.commit()
    acting = {"as": "dad"}

    def caller():
        with Session(engine) as s:
            return next(u for u in s.exec(select(User)).all() if u.username == acting["as"])

    app.dependency_overrides[require_api_key] = caller
    app.dependency_overrides[require_internal] = lambda: True

    def act(name):
        acting["as"] = name
        return TestClient(app)

    yield act
    app.dependency_overrides = {}


def test_a_new_app_waits_and_both_parents_hear_once(family):
    first = family("kid").post("/api/guard/requests", json={"kind": "app", "target": "com.roblox.client", "label": "Roblox"})
    assert first.status_code == 200, first.text
    assert set(first.json()["notify"]) == {"dad", "mom"}
    again = family("kid").post("/api/guard/requests", json={"kind": "app", "target": "com.roblox.client"})
    assert again.json()["notify"] == [] and again.json()["request"]["id"] == first.json()["request"]["id"]
    rules = family("kid").get("/api/screen-time/kid/rules").json()
    assert rules["approvals"]["apps"] == {"com.roblox.client": "pending"}


def test_only_the_childs_parents_answer_and_the_phone_reads_the_answer(family):
    rid = family("kid").post("/api/guard/requests", json={"kind": "app", "target": "com.roblox.client"}).json()["request"]["id"]
    assert family("sib").post(f"/api/guard/requests/{rid}", json={"approve": True}).status_code == 403
    assert family("kid").post(f"/api/guard/requests/{rid}", json={"approve": True}).status_code == 403
    assert [r["id"] for r in family("mom").get("/api/guard/requests").json()["requests"]] == [rid]
    assert family("sib").get("/api/guard/requests").json()["requests"] == []
    decided = family("mom").post(f"/api/guard/requests/{rid}", json={"approve": False})
    assert decided.json()["request"]["status"] == "denied" and decided.json()["notify"] == ["kid"]
    assert family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True}).status_code == 409
    assert family("kid").get("/api/screen-time/kid/rules").json()["approvals"]["apps"] == {"com.roblox.client": "denied"}
    # An answered app is not asked again.
    assert family("kid").post("/api/guard/requests", json={"kind": "app", "target": "com.roblox.client"}).json()["notify"] == []


def test_a_permission_is_asked_per_app_and_group(family):
    ok = family("kid").post("/api/guard/requests", json={"kind": "permission", "target": "com.snapchat.android|camera"})
    assert ok.status_code == 200
    assert family("kid").post("/api/guard/requests", json={"kind": "permission", "target": "com.snapchat.android|teleport"}).status_code == 422
    rid = ok.json()["request"]["id"]
    family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True})
    assert family("kid").get("/api/screen-time/kid/rules").json()["approvals"]["permissions"] == {"com.snapchat.android|camera": "approved"}


def test_a_site_allowed_for_an_hour_lands_in_allow_until(family):
    rid = family("kid").post("/api/guard/requests", json={"kind": "site", "target": "www.Minecraft.net", "note": "for a school project"}).json()["request"]["id"]
    assert family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True}).status_code == 422  # how long?
    decided = family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True, "minutes": 60}).json()["request"]
    until = datetime.fromisoformat(decided["until"])
    assert timedelta(minutes=59) < until - datetime.now(UTC) <= timedelta(minutes=60)
    rules = family("kid").get("/api/screen-time/kid/rules").json()["rules"]
    assert rules["web_filter"]["allow_until"] == {"minecraft.net": decided["until"]}
    # A site can be asked again once answered (the hour runs out).
    assert family("kid").post("/api/guard/requests", json={"kind": "site", "target": "minecraft.net"}).json()["notify"] != []


def test_a_site_allowed_always_moves_from_block_to_allow(family):
    family("mom").put("/api/screen-time/kid/rules", json={"web_filter": {"enabled": True, "block": ["minecraft.net"]}})
    rid = family("kid").post("/api/guard/requests", json={"kind": "site", "target": "minecraft.net"}).json()["request"]["id"]
    family("mom").post(f"/api/guard/requests/{rid}", json={"approve": True, "always": True})
    wf = family("kid").get("/api/screen-time/kid/rules").json()["rules"]["web_filter"]
    assert wf["allow"] == ["minecraft.net"] and wf["block"] == [] and wf["enabled"] is True


def test_an_adult_has_nobody_to_ask_and_bad_targets_are_refused(family):
    assert family("grown").post("/api/guard/requests", json={"kind": "site", "target": "example.com"}).status_code == 409
    assert family("kid").post("/api/guard/requests", json={"kind": "app", "target": "not a package"}).status_code == 422
    assert family("kid").post("/api/guard/requests", json={"kind": "wish", "target": "pony"}).status_code == 422


def test_rules_keep_new_keys_and_drop_runout_allows(family):
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    r = family("dad").put("/api/screen-time/kid/rules", json={
        "install_approval": False,
        "permission_gating": ["camera", "location"],
        "web_filter": {"allow_until": {"a.example": past, "b.example": future}},
    })
    assert r.status_code == 200
    rules = r.json()["rules"]
    assert rules["install_approval"] is False and rules["permission_gating"] == ["camera", "location"]
    assert rules["web_filter"]["allow_until"] == {"b.example": future}
    assert family("dad").put("/api/screen-time/kid/rules", json={"permission_gating": ["xray"]}).status_code == 422
    assert family("dad").put("/api/screen-time/kid/rules", json={"install_approval": "yes"}).status_code == 422


def test_asking_a_parent_to_unblock_an_app_allows_for_an_hour_or_always(family):
    family("dad").put("/api/screen-time/kid/rules", json={
        "blocked_apps": ["com.roblox.client"],
        "app_limits": {"com.google.android.youtube": 30},
    })
    ask = family("kid").post("/api/guard/requests", json={
        "kind": "app_unblock",
        "target": "com.roblox.client",
        "label": "Roblox",
        "note": "playing with cousins",
    })
    assert ask.status_code == 200
    assert set(ask.json()["notify"]) == {"dad", "mom"}
    rid = ask.json()["request"]["id"]
    decided = family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True, "minutes": 60}).json()["request"]
    until = datetime.fromisoformat(decided["until"])
    assert timedelta(minutes=59) < until - datetime.now(UTC) <= timedelta(minutes=60)
    rules = family("kid").get("/api/screen-time/kid/rules").json()["rules"]
    assert rules["app_allow_until"] == {"com.roblox.client": decided["until"]}

    # Once answered, the child can ask again later; approving with always=True removes the block and limit.
    rid2 = family("kid").post("/api/guard/requests", json={
        "kind": "app_unblock",
        "target": "com.roblox.client",
    }).json()["request"]["id"]
    family("mom").post(f"/api/guard/requests/{rid2}", json={"approve": True, "always": True})
    rules2 = family("kid").get("/api/screen-time/kid/rules").json()["rules"]
    assert rules2["blocked_apps"] == []
    assert "app_allow_until" not in rules2


def test_web_filter_categories_are_validated_and_saved(family):
    ok = family("dad").put("/api/screen-time/kid/rules", json={
        "web_filter": {"enabled": True, "categories": ["social", "gaming", "social"]},
    })
    assert ok.status_code == 200
    assert ok.json()["rules"]["web_filter"]["categories"] == ["social", "gaming"]
    bad = family("dad").put("/api/screen-time/kid/rules", json={
        "web_filter": {"enabled": True, "categories": ["unknown_category"]},
    })
    assert bad.status_code == 422


def test_web_filter_mode_is_validated_and_saved(family):
    # Valid modes are accepted and persisted
    for mode in ("off", "report", "enforce"):
        ok = family("dad").put("/api/screen-time/kid/rules", json={
            "web_filter": {"enabled": True, "mode": mode},
        })
        assert ok.status_code == 200, f"mode {mode} should be accepted: {ok.text}"
        assert ok.json()["rules"]["web_filter"]["mode"] == mode, f"mode {mode} not persisted"
    # Invalid values are rejected (non-string, invalid string)
    for invalid in ("block", "monitor", "strict", 123, True, ""):
        bad = family("dad").put("/api/screen-time/kid/rules", json={
            "web_filter": {"enabled": True, "mode": invalid},
        })
        assert bad.status_code == 422, f"mode {invalid!r} should be rejected: {bad.text}"
    # Omitting mode is valid (treated as off by the agent)
    ok = family("dad").put("/api/screen-time/kid/rules", json={
        "web_filter": {"enabled": True},
    })
    assert ok.status_code == 200
    assert "mode" not in ok.json()["rules"]["web_filter"]


def test_uninstall_install_and_kiosk_rules_are_validated_and_saved(family):
    ok = family("dad").put("/api/screen-time/kid/rules", json={
        "uninstall_apps": ["com.roblox.client", "com.roblox.client"],
        "install_apps": ["org.khanacademy.android"],
        "kiosk_mode": True,
        "kiosk_apps": ["org.khanacademy.android"],
    })
    assert ok.status_code == 200
    rules = ok.json()["rules"]
    assert rules["uninstall_apps"] == ["com.roblox.client"]
    assert rules["install_apps"] == ["org.khanacademy.android"]
    assert rules["kiosk_mode"] is True
    assert rules["kiosk_apps"] == ["org.khanacademy.android"]
    bad = family("dad").put("/api/screen-time/kid/rules", json={
        "uninstall_apps": ["not a package"],
    })
    assert bad.status_code == 422



def test_locked_sections_are_validated_saved_and_offered_to_the_parent(family):
    ok = family("dad").put("/api/screen-time/kid/rules", json={"locked_sections": ["chat", "bible", "bible", "chores"]})
    assert ok.status_code == 200, ok.text
    assert ok.json()["rules"]["locked_sections"] == ["chat", "bible", "chores"]
    bad = family("dad").put("/api/screen-time/kid/rules", json={"locked_sections": ["settings"]})
    assert bad.status_code == 422
    assert family("dad").put("/api/screen-time/kid/rules", json={"locked_sections": "chat"}).status_code == 422
    # The child cannot widen their own locked mode.
    assert family("kid").put("/api/screen-time/kid/rules", json={"locked_sections": ["music"]}).status_code == 403
    read = family("dad").get("/api/screen-time/kid/rules").json()
    assert read["rules"]["locked_sections"] == ["chat", "bible", "chores"]
    ids = [c["id"] for c in read["locked_section_choices"]]
    assert ids[0] == "chat" and "bible" in ids and "devices" in ids


def test_an_app_request_carries_the_apps_own_profile(family):
    """The phone sends what it knows about the app, and the parent's card reads it back."""
    profile = {
        "label": "Star Chart",
        "version_name": "4.2.1",
        "version_code": 4210,
        "installer": None,  # not from a store
        "size_bytes": 12 * 1024 * 1024,
        "permissions": ["camera", "location", "not-a-group"],
        "capabilities": ["sms_send", "made_up"],
        "special_access": ["accessibility"],
        "cert_sha1": ["AB" * 20],
        "apk_sha256": "a" * 64,
        "apk_hash_state": "ok",
        # A phone cannot rename the app it is asking about.
        "package": "com.somewhere.else",
    }
    body = family("kid").post("/api/guard/requests", json={
        "kind": "app", "target": "com.example.starchart", "label": "Star Chart", "profile": profile,
    }).json()

    meta = body["request"]["meta"]
    assert meta["version_name"] == "4.2.1" and meta["version_code"] == 4210
    assert meta["installer"] is None
    assert meta["permissions"] == ["camera", "location"]
    assert meta["capabilities"] == ["sms_send"]
    assert meta["special_access"] == ["accessibility"]
    assert meta["apk_sha256"] == "a" * 64
    assert meta["package"] == "com.example.starchart"
    # The answer a parent gives is unaffected: it is still per package.
    assert family("kid").get("/api/screen-time/kid/rules").json()["approvals"]["apps"] == {
        "com.example.starchart": "pending"
    }


def test_a_profile_that_makes_no_sense_is_dropped_not_guessed(family):
    rid = family("kid").post("/api/guard/requests", json={
        "kind": "app", "target": "com.example.puzzle", "label": "Puzzle",
        "profile": {"version_name": "x" * 500, "version_code": "not a number", "size_bytes": -5,
                    "permissions": "camera", "cert_sha1": ["nope"], "apk_sha256": "zz"},
    }).json()["request"]
    assert rid["meta"]["version_name"] == "x" * 40  # bounded, not refused
    assert rid["meta"]["version_code"] is None and rid["meta"]["size_bytes"] is None
    assert rid["meta"]["permissions"] == [] and rid["meta"]["cert_sha1"] == [] and rid["meta"]["apk_sha256"] is None

    site = family("kid").post("/api/guard/requests", json={
        "kind": "site", "target": "example.com", "profile": {"version_name": "1.0"},
    }).json()["request"]
    assert site["meta"] == {}  # a site has no app profile


def test_a_request_waiting_from_before_the_phone_knew_its_profile_gains_one(family):
    first = family("kid").post("/api/guard/requests", json={
        "kind": "app", "target": "com.example.notes", "label": "Notes",
    }).json()["request"]
    assert first["meta"] == {}
    again = family("kid").post("/api/guard/requests", json={
        "kind": "app", "target": "com.example.notes", "label": "Notes",
        "profile": {"version_name": "1.1", "version_code": 11},
    }).json()["request"]
    assert again["id"] == first["id"] and again["meta"]["version_name"] == "1.1"
    # Once it is filled, the profile stays: it is the version the parent was asked
    # about, not whatever the app looks like by the next refresh.
    assert family("kid").post("/api/guard/requests", json={
        "kind": "app", "target": "com.example.notes",
        "profile": {"version_name": "9.9"},
    }).json()["request"]["meta"]["version_name"] == "1.1"


# --- one yes counts everywhere -------------------------------------------------


def _ask(family, target="com.example.game"):
    return family("kid").post("/api/guard/requests", json={"kind": "app", "target": target}).json()["request"]["id"]


def _phone(family):
    body = family("kid").get("/api/screen-time/kid/rules").json()
    return body["approvals"]["apps"], body["rules"].get("blocked_apps") or []


def test_an_approved_app_is_allowed_everywhere_and_no_longer_blocked(family):
    family("dad").post("/api/apps/kid/policy/action", json={"package": "com.example.game", "action": "block"})
    rid = _ask(family)
    family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True})
    assert _phone(family) == ({"com.example.game": "approved"}, [])
    assert family("mom").get("/api/apps/kid/policy").json()["apps"] == {"com.example.game": "allow"}


def test_always_allow_opens_an_app_that_waits_was_refused_or_was_blocked(family):
    waiting = _ask(family)
    refused = _ask(family, "com.example.refused")
    family("mom").post(f"/api/guard/requests/{refused}", json={"approve": False})
    family("mom").post("/api/apps/kid/policy/action", json={"package": "com.example.blocked", "action": "block"})
    for package in ("com.example.game", "com.example.refused", "com.example.blocked"):
        family("mom").put(f"/api/apps/kid/policy/apps/{package}", json={"mode": "allow"})
    approvals, blocked = _phone(family)
    assert approvals == dict.fromkeys(("com.example.game", "com.example.refused", "com.example.blocked"), "approved")
    assert blocked == []
    assert family("mom").get("/api/guard/requests").json()["requests"] == []  # nothing left to answer
    assert family("mom").post(f"/api/guard/requests/{waiting}", json={"approve": True}).status_code == 409


def test_the_last_answer_wins(family):
    rid = _ask(family)
    family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True})
    family("dad").post("/api/apps/kid/policy/action", json={"package": "com.example.game", "action": "block"})
    assert _phone(family)[1] == ["com.example.game"]
    # "Use the rules" and "Always flag" are about the list only: the approval itself stands.
    for mode in (None, "flag"):
        family("dad").put("/api/apps/kid/policy/apps/com.example.game", json={"mode": mode})
        assert _phone(family)[0] == {"com.example.game": "approved"}


def test_a_parent_who_wants_to_go_on_hearing_about_an_app_does(family):
    family("mom").put("/api/apps/kid/policy/apps/com.example.game", json={"mode": "flag"})
    rid = _ask(family)
    family("dad").post(f"/api/guard/requests/{rid}", json={"approve": True})
    assert family("mom").get("/api/apps/kid/policy").json()["apps"] == {"com.example.game": "flag"}


def test_earlier_approvals_are_carried_over_once(family):
    from services.identity.models import GuardRequest, ScreenRules

    with Session(main.engine) as s:
        for n, (package, status) in enumerate((
            ("com.example.game", "approved"), ("com.example.no", "denied"), ("com.example.watch", "approved"),
            ("com.example.later", "approved"), ("com.example.wait", "pending"),
        )):
            s.add(GuardRequest(username="kid", kind="app", target=package, status=status, created_at=f"2026-01-0{n + 1}"))
        s.add(ScreenRules(username="kid", data='{"bedtime_start": "21:00", "blocked_apps": ["com.example.later"], '
                                               '"app_policy": {"apps": {"com.example.watch": "flag"}}}'))
        s.commit()
        main._migrate_approved_apps(s)
    def apps():
        return family("dad").get("/api/apps/kid/policy").json()["apps"]
    assert apps() == {"com.example.game": "allow", "com.example.watch": "flag"}
    assert _phone(family)[1] == ["com.example.later"]
    assert family("dad").get("/api/screen-time/kid/rules").json()["rules"]["bedtime_start"] == "21:00"
    # A parent who then goes back to the rules is not overruled at the next start.
    family("dad").put("/api/apps/kid/policy/apps/com.example.game", json={"mode": None})
    with Session(main.engine) as s:
        main._migrate_approved_apps(s)
    assert apps() == {"com.example.watch": "flag"}


# --- the parent's latest decision wins, wherever it is made ---------------------

GAME = "com.example.game"


def _opens(family):
    from services.common import screen_time

    with Session(main.engine) as s:
        rules = main._screen_rules(s, "kid")
        allowed = family("dad").get("/api/apps/kid/policy").json()["apps"].get(GAME) == "allow"
        return GAME not in screen_time.apps_state(rules, {}, datetime.now(UTC))[0], allowed


def _rules(family, **change):
    now = family("dad").get("/api/screen-time/kid/rules").json()["rules"]
    assert family("dad").put("/api/screen-time/kid/rules", json={**now, **change}).status_code == 200


def _answer(family, kind="app", **answer):
    asked = family("kid").post("/api/guard/requests", json={"kind": kind, "target": GAME}).json()["request"]["id"]
    assert family("dad").post(f"/api/guard/requests/{asked}", json=answer).status_code == 200


YES = {
    "the request": lambda f: _answer(f, approve=True),
    "always allow": lambda f: f("mom").put(f"/api/apps/kid/policy/apps/{GAME}", json={"mode": "allow"}),
    "unblock": lambda f: f("mom").post("/api/apps/kid/policy/action", json={"package": GAME, "action": "unblock"}),
    "an unblock request": lambda f: _answer(f, "app_unblock", approve=True, always=True),
    "the list in the rules": lambda f: _rules(f, blocked_apps=[]),
}
NO = {
    "block": lambda f: f("dad").post("/api/apps/kid/policy/action", json={"package": GAME, "action": "block"}),
    "the list in the rules": lambda f: _rules(f, blocked_apps=[GAME]),
}


@pytest.mark.parametrize("no", NO)
@pytest.mark.parametrize("yes", YES)
def test_the_latest_decision_wins_wherever_it_was_made(family, yes, no):
    NO[no](family)
    assert _opens(family) == (False, False)
    YES[yes](family)
    assert _opens(family) == (True, True)
    NO[no](family)
    assert _opens(family) == (False, False)


@pytest.mark.parametrize("no", NO)
def test_a_block_ends_a_place_on_the_allowed_list_and_an_unblock_for_a_while(family, no):
    _rules(family, always_allowed=[GAME, "com.example.maps"])
    NO[no](family)
    assert _opens(family)[0] is False
    assert family("dad").get("/api/screen-time/kid/rules").json()["rules"]["always_allowed"] == ["com.example.maps"]
    _answer(family, "app_unblock", approve=True, minutes=30)
    assert _opens(family)[0] is True
    family("dad").post("/api/apps/kid/policy/action", json={"package": GAME, "action": "block"})
    assert _opens(family)[0] is False


def test_other_changes_to_the_rules_leave_the_answers_alone(family):
    _answer(family, approve=True)
    _rules(family, bedtime_start="21:00")
    assert _opens(family) == (True, True)
    assert family("dad").get("/api/apps/kid/policy").json()["apps"] == {GAME: "allow"}

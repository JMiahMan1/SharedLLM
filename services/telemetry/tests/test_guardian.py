"""Watching: a child's events are scanned as they land; parents get the recap on Sunday."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fakes import FakeRedis
from fastapi.testclient import TestClient

from services.common import household_tz
from services.telemetry import guardian
from services.telemetry.config import INTERNAL_SECRET as EXPECTED_SECRET
from services.telemetry.main import app

HEADERS = {"X-Internal-Secret": EXPECTED_SECRET}
KIDS = {"kid": {"username": "kid", "display_name": "Emma", "parents": ["dad", "mom"], "monitoring": "severe",
                "device_kinds": ["phone"]}}


@pytest.fixture(autouse=True)
def pinned_household_now(monkeypatch):
    """A fixed Wednesday noon, so the app's recap loop never sends a real Sunday-evening recap."""
    monkeypatch.setattr(
        guardian,
        "household_now",
        lambda: datetime(2026, 10, 21, 12, 0, tzinfo=household_tz.zoneinfo()),
    )


@pytest.fixture
def wired(monkeypatch):
    fake = FakeRedis()
    sent: list[dict] = []

    async def _children(_session):
        return KIDS

    async def _deliver(body):
        sent.append(body)
        return {"status": "SUCCESS"}

    async def _no_model(_session):
        return {}

    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    monkeypatch.setattr(guardian, "children", _children)
    # No local model configured unless a test says otherwise: the phrase list decides.
    monkeypatch.setattr(guardian, "_model_settings", _no_model)
    monkeypatch.setattr("services.telemetry.main.deliver_notice", _deliver)
    with TestClient(app) as client:
        yield client, fake, sent


def _sms(user, body, at="2026-10-21T10:00:00Z"):
    return {"user": user, "feature": "sms", "item": "Unknown", "action": "incoming", "at": at, "detail": {"body": body}}


def test_a_severe_message_pages_both_parents_once_a_day(wired):
    client, _fake, sent = wired
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "i want to die"))
    assert [n["user"] for n in sent] == ["dad", "mom"]
    assert sent[0]["priority"] == 5 and sent[0]["title"] == "Self-harm or suicide on Emma's phone"
    assert "want to die" in sent[0]["body"] and sent[0]["once"].startswith("concern:kid:self_harm:")
    concerns = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"]
    assert concerns[0]["category"] == "self_harm"


def test_high_concerns_wait_for_the_recap_at_default_sensitivity(wired):
    client, _, sent = wired
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "nobody likes you loser"))
    assert sent == []
    assert client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]["category"] == "bullying"


def test_an_adults_messages_are_never_scanned(wired):
    client, _fake, sent = wired
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("dad", "i want to die of embarrassment"))
    assert sent == [] and client.get("/api/telemetry/concerns/dad", headers=HEADERS).json()["concerns"] == []


def test_the_recap_route_builds_the_week(wired):
    client, _, _ = wired
    client.post("/api/telemetry/usage", headers=HEADERS, json={"user": "kid", "day": "2026-10-20", "millis": 7_200_000, "sessions": 3})
    client.post("/api/telemetry/activity", headers=HEADERS, json={"user": "kid", "feature": "bible", "item": "John 3", "at": "2026-10-20T07:00:00Z"})
    recap = client.get("/api/telemetry/recap/kid", headers=HEADERS, params={"day": "2026-10-21"}).json()["recap"]
    assert recap["week"] == {"start": "2026-10-19", "end": "2026-10-25"}
    assert recap["screen"]["total_min"] == 120 and recap["faith"]["bible_days"] == 1


def test_sunday_evening_sends_each_recap_once(wired):
    _, fake, _ = wired
    sent: list[dict] = []

    async def deliver(body):
        sent.append(body)

    tz = ZoneInfo("Etc/GMT+7")
    saturday = datetime(2026, 10, 24, 19, 0, tzinfo=tz)
    sunday_noon = datetime(2026, 10, 25, 12, 0, tzinfo=tz)
    sunday_evening = datetime(2026, 10, 25, 18, 5, tzinfo=tz)
    assert asyncio.run(guardian.send_weekly_recaps(fake, None, deliver, saturday)) == 0
    assert asyncio.run(guardian.send_weekly_recaps(fake, None, deliver, sunday_noon)) == 0
    assert asyncio.run(guardian.send_weekly_recaps(fake, None, deliver, sunday_evening)) == 1
    assert asyncio.run(guardian.send_weekly_recaps(fake, None, deliver, sunday_evening)) == 0
    assert [n["user"] for n in sent] == ["dad", "mom"]
    assert sent[0]["title"] == "Emma's week" and sent[0]["kind"] == "recap"
    assert sent[0]["body"] == "Nothing was reported from Emma's phone this week."
    # The notice opens the recap it announces, not the member page.
    # The guardian hub on that week, at its recap (docs/PUSH.md, "Deep links").
    assert sent[0]["data"]["link"]["href"] == "/guardian?member=kid&area=overview&week=2026-10-19&focus=recap-2026-10-19"


def test_a_finished_week_reads_as_the_recap_that_was_sent(wired, monkeypatch):
    client, fake, _ = wired
    import json as _json

    kept = {"week": {"start": "2026-10-19", "end": "2026-10-25"}, "has_data": True, "kept": True}
    asyncio.run(fake.hset("tel:recap:kid", "2026-10-19", _json.dumps(kept)))
    asyncio.run(fake.hset("tel:recap:kid", "2026-10-12", _json.dumps({**kept, "week": {"start": "2026-10-12"}})))
    monkeypatch.setattr(guardian, "household_now", lambda: datetime(2026, 11, 4, 9, 0, tzinfo=ZoneInfo("Etc/GMT+7")))
    past = client.get("/api/telemetry/recap/kid", headers=HEADERS, params={"day": "2026-10-21"}).json()
    assert past["recap"]["kept"] is True and past["saved"] is True and past["current"] is False
    assert past["weeks"] == ["2026-10-19", "2026-10-12"]
    now = client.get("/api/telemetry/recap/kid", headers=HEADERS).json()
    assert now["current"] is True and now["saved"] is False
    assert now["recap"]["week"]["start"] == "2026-11-02"


def test_a_tablet_is_called_a_tablet(wired, monkeypatch):
    client, _fake, sent = wired
    monkeypatch.setitem(KIDS, "kid", {**KIDS["kid"], "display_name": "Jordan", "device_kinds": ["tablet"]})
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "i want to die"))
    assert sent[0]["title"] == "Self-harm or suicide on Jordan's tablet"
    blocked = guardian._blocked_site_notice("dad", KIDS["kid"], "bad.example", 5, "2026-10-21")
    assert blocked["title"] == "Blocked site on Jordan's tablet"
    assert blocked["body"].startswith("Jordan's tablet tried to open bad.example")
    # Nothing known about the child's devices: neither word is guessed.
    unknown = guardian._blocked_site_notice("dad", {"username": "kid", "display_name": "Jordan"}, "x.com", 5, "d")
    assert unknown["title"] == "Blocked site on Jordan's device"


def _with_model(monkeypatch, answer):
    """A configured local model whose verdict is ``answer`` (a dict, or an exception to raise)."""
    async def _settings(_session):
        return {"llm_local_url": "http://llm.local", "guardian_monitor_model": "qwen3:8b"}

    asked: list[dict] = []

    async def _ask(_session, url, model, concern, text):
        asked.append({"url": url, "model": model, "category": concern["category"], "text": text})
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(guardian, "_model_settings", _settings)
    monkeypatch.setattr(guardian, "_ask_model", _ask)
    return asked


def test_without_a_model_the_phrase_list_decides_and_says_why(wired):
    client, _, sent = wired
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "i want to die"))
    assert [n["user"] for n in sent] == ["dad", "mom"]
    review = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]["review"]
    assert review["by"] == "phrases" and "no local model configured" in review["reason"]


def test_the_model_dismisses_a_false_alarm_which_stays_on_record_unpaged(wired, monkeypatch):
    client, _, sent = wired
    asked = _with_model(monkeypatch, {"concern": False, "level": None, "reason": "A song lyric, not a threat."})
    monkeypatch.setitem(KIDS["kid"], "monitoring", "all")
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "everyone hates you lol that song slaps"))
    assert sent == []
    assert asked[0]["model"] == "qwen3:8b" and "that song slaps" in asked[0]["text"]
    kept = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]
    assert kept["review"]["verdict"] == "dismissed" and kept["review"]["reason"] == "A song lyric, not a threat."
    recap = client.get("/api/telemetry/recap/kid", headers=HEADERS, params={"day": "2026-10-21"}).json()["recap"]
    assert recap["concerns"] == []


def test_the_model_can_raise_the_level_and_its_reason_reaches_the_parent(wired, monkeypatch):
    client, _, sent = wired
    _with_model(monkeypatch, {"concern": True, "level": "severe", "reason": "Repeated, targeted at the child."})
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "nobody likes you, just leave"))
    assert [n["user"] for n in sent] == ["dad", "mom"]
    assert "Checked: Repeated, targeted at the child." in sent[0]["body"]
    kept = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]
    assert kept["level"] == "severe" and kept["review"]["phrase_level"] == "high"


def test_self_harm_is_never_silenced_by_the_model(wired, monkeypatch):
    client, _, sent = wired
    _with_model(monkeypatch, {"concern": False, "level": None, "reason": "Probably a joke."})
    client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "i want to die"))
    assert [n["user"] for n in sent] == ["dad", "mom"] and sent[0]["priority"] == 5
    assert "Unsure: Probably a joke." in sent[0]["body"]
    assert client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]["review"]["verdict"] == "doubted"


def test_an_unreachable_model_falls_back_to_the_phrase_list_with_a_logged_reason(wired, monkeypatch, caplog):
    client, _, sent = wired
    _with_model(monkeypatch, RuntimeError("connection refused"))
    with caplog.at_level("WARNING", logger="telemetry.guardian"):
        client.post("/api/telemetry/activity", headers=HEADERS, json=_sms("kid", "i want to die"))
    assert [n["user"] for n in sent] == ["dad", "mom"]
    review = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]["review"]
    assert review == {"by": "phrases", "reason": "local model unavailable: connection refused"}
    assert "using the phrase list" in caplog.text


def test_repeated_blocked_site_attempts_page_both_parents_once_a_day(wired):
    client, _fake, sent = wired
    # Fewer than 5 blocked attempts on a domain do not page parents.
    client.post("/api/telemetry/activity", headers=HEADERS, json={
        "user": "kid",
        "feature": "web",
        "item": "bad.example",
        "action": "blocked",
        "detail": {"visits": 0, "blocked": 3},
    })
    assert sent == []

    # Crossing 5 blocked attempts on the same domain pages both parents once that day.
    client.post("/api/telemetry/activity", headers=HEADERS, json={
        "user": "kid",
        "feature": "web",
        "item": "bad.example",
        "action": "blocked",
        "detail": {"visits": 0, "blocked": 2},
    })
    assert [n["user"] for n in sent] == ["dad", "mom"]
    assert sent[0]["kind"] == "blocked_site"
    assert sent[0]["title"] == "Blocked site on Emma's phone"
    assert "bad.example (5 blocked attempts today)" in sent[0]["body"]
    assert sent[0]["once"].startswith("blocked_site:kid:bad.example:")

    # Further blocked attempts on the same domain the same day do not re-page.
    sent.clear()
    client.post("/api/telemetry/activity", headers=HEADERS, json={
        "user": "kid",
        "feature": "web",
        "item": "bad.example",
        "action": "blocked",
        "detail": {"visits": 0, "blocked": 4},
    })
    assert sent == []


def test_social_notification_events_are_scanned_and_included_in_recap(wired):
    client, _fake, sent = wired
    client.post("/api/telemetry/activity", headers=HEADERS, json={
        "user": "kid",
        "feature": "social",
        "item": "Snapchat",
        "action": "notification",
        "at": "2026-10-20T14:00:00Z",
        "detail": {"package": "com.snapchat.android", "sender": "stranger99", "body": "don't tell your mom, send me nudes"},
    })
    assert [n["user"] for n in sent] == ["dad", "mom"]
    assert sent[0]["title"] == "Affectionate exploitation or grooming on Emma's phone"
    recap = client.get("/api/telemetry/recap/kid", headers=HEADERS, params={"day": "2026-10-21"}).json()["recap"]
    assert recap["comms"]["social_messages"] == 1 and recap["comms"]["social_apps"] == 1


def test_media_scan_detects_concern_and_pages_parents(wired, monkeypatch):
    client, _fake, sent = wired
    async def _vision_settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "qwen2.5-vl:7b"}
    answers = {
        "first": '{"concern": true, "category": "affectionate", "level": "severe", "description": "Suggestive photo detected", "reason": "Contains explicit appearance"}',
        "second": '{"confirmed": true, "reason": "clear affectionate content visible"}',
    }
    async def _vision_chat(_session, url, payload, timeout, headers=None):
        text = str(payload.get("messages", [{}])[0].get("content", ""))
        is_second = "second reviewer" in text
        return answers["second" if is_second else "first"]
    monkeypatch.setattr(guardian, "_model_settings", _vision_settings)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _vision_chat)

    resp = client.post(
        "/api/telemetry/media/scan",
        headers=HEADERS,
        json={
            "user": "kid",
            "file_name": "photo_123.jpg",
            "media_type": "image",
            "image_b64": "ZXNwaG9tZQ==",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["concern"] is True
    assert resp.json()["category"] == "affectionate"
    assert [n["user"] for n in sent] == ["dad", "mom"]
    assert sent[0]["title"] == "Affectionate content on Emma's phone"
    concerns = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"]
    assert len(concerns) >= 1
    assert concerns[0]["category"] == "affectionate"
    assert concerns[0]["feature"] == "media"
    assert concerns[0]["review"]["second_check"]["confirmed"] is True
    assert concerns[0]["review"]["second_check"]["model"] == "qwen2.5-vl:7b"


def test_a_first_pass_gallery_concern_failing_second_pass_returns_none(wired, monkeypatch):
    """A first-pass gallery concern that fails second-pass verification returns None and does NOT page parents."""
    client, _fake, sent = wired
    async def _vision_settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "qwen2.5-vl:7b"}
    answers = {
        "first": '{"concern": true, "category": "affectionate", "level": "severe", "description": "Suggestive photo", "reason": "Contains explicit appearance"}',
        "second": '{"confirmed": false, "reason": "cannot confirm affectionate content"}',
    }
    async def _vision_chat(_session, url, payload, timeout, headers=None):
        text = str(payload.get("messages", [{}])[0].get("content", ""))
        is_second = "second reviewer" in text
        return answers["second" if is_second else "first"]
    monkeypatch.setattr(guardian, "_model_settings", _vision_settings)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _vision_chat)
    async def _verify_model_choice(_session, settings):
        return "qwen2.5-vl:7b", "http://vision.example:11434", ""
    monkeypatch.setattr(guardian, "_verify_model_choice", _verify_model_choice)

    resp = client.post(
        "/api/telemetry/media/scan",
        headers=HEADERS,
        json={
            "user": "kid",
            "file_name": "photo_123.jpg",
            "media_type": "image",
            "image_b64": "ZXNwaG9tZQ==",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["concern"] is False
    # Parents should NOT be paged when second pass fails
    assert sent == []


def test_media_scan_clean_image_leaves_no_concern(wired, monkeypatch):
    client, _fake, sent = wired
    async def _vision_settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "qwen2.5-vl:7b"}
    async def _vision_chat(_session, url, payload, timeout, headers=None):
        return '{"concern": false, "reason": "clean scenery photo"}'
    monkeypatch.setattr(guardian, "_model_settings", _vision_settings)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _vision_chat)
    async def _verify_model_choice(_session, settings):
        return "qwen2.5-vl:7b", "http://vision.example:11434", ""
    monkeypatch.setattr(guardian, "_verify_model_choice", _verify_model_choice)

    resp = client.post(
        "/api/telemetry/media/scan",
        headers=HEADERS,
        json={
            "user": "kid",
            "file_name": "landscape.jpg",
            "media_type": "image",
            "image_b64": "ZXNwaG9tZQ==",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["concern"] is False
    assert sent == []
    concerns = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"]
    assert concerns == []


def test_a_concern_gets_an_id_timestamp_and_context_without_an_event_time(wired):
    client, _fake, _ = wired
    client.post(
        "/api/telemetry/activity",
        headers=HEADERS,
        json={"user": "kid", "feature": "web", "item": "draftkings.com", "action": "visit"},
    )
    [concern] = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"]
    assert concern["id"]
    assert concern["at"]  # filled in even though the event had none
    assert concern["item"] == "draftkings.com"
    assert "draftkings.com" in concern["context"]


PNG_1X1 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_a_media_concern_image_is_encrypted_for_export_and_can_be_reviewed(wired, monkeypatch):
    client, fake, _ = wired

    async def _vision_settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "qwen2.5-vl:7b"}

    async def _vision_chat(_session, url, payload, timeout, headers=None):
        text = str(payload.get("messages", [{}])[0].get("content", ""))
        is_second = "second reviewer" in text
        if is_second:
            return '{"confirmed": true, "reason": "confirmed affectionate content"}'
        return (
            '{"concern": true, "category": "affectionate", "level": "high", '
            '"description": "Suggestive photo detected", "reason": "Contains explicit content"}'
        )

    async def _verify_model_choice(_session, settings):
        return "qwen2.5-vl:7b", "http://vision.example:11434", ""

    monkeypatch.setattr(guardian, "_model_settings", _vision_settings)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _vision_chat)
    monkeypatch.setattr(guardian, "_verify_model_choice", _verify_model_choice)

    resp = client.post(
        "/api/telemetry/media/scan",
        headers=HEADERS,
        json={
            "user": "kid",
            "file_name": "photo_123.png",
            "media_type": "image",
            "image_b64": PNG_1X1,
            "metadata": {"app": "Messages", "folder": "Camera"},
        },
    )
    assert resp.status_code == 200 and resp.json()["has_image"] is True

    [concern] = client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"]
    assert concern["file_name"] == "photo_123.png"
    assert concern["item"] == "photo_123.png"
    assert "Messages" in concern["context"] and "Camera" in concern["context"]
    assert concern["at"]

    # The image is held encrypted, not as base64 or a file.
    [key] = [k for k in fake.strings if k.startswith("tel:concern-image:")]
    assert PNG_1X1 not in fake.strings[key]

    image = client.get(
        f"/api/telemetry/concerns/kid/{concern['id']}/image", headers=HEADERS
    )
    assert image.status_code == 200
    assert image.json()["image_b64"] == PNG_1X1
    assert image.json()["file_name"] == "photo_123.png"

    review = client.post(
        f"/api/telemetry/concerns/kid/{concern['id']}/review",
        headers=HEADERS,
        json={"verdict": "confirmed", "by": "dad", "note": "Talked to her about it."},
    )
    assert review.status_code == 200
    human = review.json()["concern"]["human_review"]
    assert human["verdict"] == "confirmed" and human["by"] == "dad"
    assert human["note"] == "Talked to her about it."
    assert client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"][0]["human_review"]["by"] == "dad"



def test_a_review_stays_on_its_concern_while_the_list_moves():
    """Reviews are kept by concern id, so a full list shifting cannot move one onto another concern."""
    import asyncio
    import json as _json

    from services.telemetry import store as _store
    from services.telemetry.tests.fakes import FakeRedis

    async def go():
        rc = FakeRedis()
        key = f"{_store.CONCERNS_PREFIX}kid"
        for cid in ("a", "b", "c"):
            await rc.rpush(key, _json.dumps({"id": cid, "category": "x"}))
        assert (await _store.review_concern(rc, "kid", "b", "confirmed", "dad", "seen"))["id"] == "b"
        # A new concern arrives and the oldest is trimmed: every position shifts by one.
        await rc.rpush(key, _json.dumps({"id": "d", "category": "x"}))
        await rc.ltrim(key, -3, -1)
        listed = {c["id"]: c for c in await _store.list_concerns(rc, "kid")}
        assert sorted(listed) == ["b", "c", "d"]
        assert listed["b"]["human_review"]["verdict"] == "confirmed"
        assert "human_review" not in listed["c"] and "human_review" not in listed["d"]
        assert await _store.review_concern(rc, "kid", "a", "dismissed", "dad") is None  # trimmed away

    asyncio.run(go())


def test_each_parent_hears_at_the_level_they_chose(wired, monkeypatch):
    """A high image reaches the parent who chose high, not the one who chose severe only."""
    client, _fake, sent = wired
    kids = {"kid": {**KIDS["kid"], "monitoring": "severe", "notify_levels": {"mom": "high"}}}

    async def _children(_session):
        return kids

    async def _vision_settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "vl"}

    async def _vision_chat(_session, url, payload, timeout, headers=None):
        text = str(payload.get("messages", [{}])[0].get("content", ""))
        is_second = "second reviewer" in text
        if is_second:
            return '{"confirmed": true, "reason": "confirmed affectionate content"}'
        return '{"concern": true, "category": "affectionate", "level": "high", "description": "Suggestive photo", "reason": "appearance"}'

    monkeypatch.setattr(guardian, "children", _children)
    monkeypatch.setattr(guardian, "_model_settings", _vision_settings)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _vision_chat)
    async def _verify_model_choice(_session, settings):
        return "vision_model", "http://localhost:8080", ""
    monkeypatch.setattr(guardian, "_verify_model_choice", _verify_model_choice)
    resp = client.post("/api/telemetry/media/scan", headers=HEADERS,
                       json={"user": "kid", "file_name": "p.jpg", "media_type": "image", "image_b64": "ZXNwaG9tZQ=="})
    assert resp.json()["level"] == "high"
    assert [n["user"] for n in sent] == ["mom"]
    # The concern is kept either way: dad sees it in the list and the recap.
    assert client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"]


def test_clearing_removes_the_concern_its_review_and_its_image_and_nothing_else():
    import asyncio
    import json as _json

    from services.telemetry import store as _store
    from services.telemetry.tests.fakes import FakeRedis

    async def go():
        rc = FakeRedis()
        key = f"{_store.CONCERNS_PREFIX}kid"
        for cid in ("a", "b"):
            await rc.rpush(key, _json.dumps({"id": cid, "category": "x"}))
        await rc.rpush(key, _json.dumps({"category": "old"}))  # stored before concerns had ids
        await _store.review_concern(rc, "kid", "a", "confirmed", "dad")
        await rc.set(f"{_store.CONCERN_IMAGE_PREFIX}kid:a", "token")
        legacy = next(c["id"] for c in await _store.list_concerns(rc, "kid") if c["category"] == "old")
        assert legacy.startswith("legacy-")
        assert legacy == next(c["id"] for c in await _store.list_concerns(rc, "kid") if c["category"] == "old")
        assert sorted(await _store.clear_concerns(rc, "kid", ["a", legacy, "missing"])) == sorted(["a", legacy])
        assert [c["id"] for c in await _store.list_concerns(rc, "kid")] == ["b"]
        assert await rc.hgetall(f"{_store.CONCERN_REVIEWS_PREFIX}kid") == {}
        assert await rc.get(f"{_store.CONCERN_IMAGE_PREFIX}kid:a") is None

    asyncio.run(go())


def test_the_clear_route_needs_ids(wired):
    client, _fake, _sent = wired
    assert client.post("/api/telemetry/concerns/kid/clear", headers=HEADERS, json={"ids": []}).status_code == 422
    assert client.post("/api/telemetry/concerns/kid/clear", headers=HEADERS, json={"ids": ["x"]}).json()["cleared"] == []


@pytest.mark.parametrize("failure", [TimeoutError(), RuntimeError("vision model failed HTTP 500")])
def test_a_photo_the_model_could_not_check_is_sent_back_not_passed_as_clean(wired, monkeypatch, failure):
    client, _fake, sent = wired
    async def _vision_settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "qwen2.5-vl:7b"}
    async def _vision_chat(_session, url, payload, timeout, headers=None):
        assert timeout == guardian.MEDIA_MODEL_TIMEOUT_SECONDS
        raise failure
    async def _verify_model_choice(_session, settings):
        return "qwen2.5-vl:7b", "http://vision.example:11434", ""
    monkeypatch.setattr(guardian, "_model_settings", _vision_settings)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _vision_chat)
    monkeypatch.setattr(guardian, "_verify_model_choice", _verify_model_choice)

    resp = client.post(
        "/api/telemetry/media/scan",
        headers=HEADERS,
        json={"user": "kid", "file_name": "photo_9.jpg", "media_type": "image", "image_b64": "ZXNwaG9tZQ=="},
    )
    # 503 (not 200 "no concern") keeps the phone's place, so it sends the photo again.
    assert resp.status_code == 503
    assert "try again" in resp.json()["detail"]
    assert sent == []
    assert client.get("/api/telemetry/concerns/kid", headers=HEADERS).json()["concerns"] == []


def test_unreadable_model_settings_also_mean_try_again(wired, monkeypatch):
    client, _fake, _sent = wired
    async def _broken(_session):
        raise RuntimeError("identity unreachable")
    monkeypatch.setattr(guardian, "_model_settings", _broken)
    resp = client.post(
        "/api/telemetry/media/scan",
        headers=HEADERS,
        json={"user": "kid", "file_name": "photo_9.jpg", "media_type": "image", "image_b64": "ZXNwaG9tZQ=="},
    )
    assert resp.status_code == 503


def test_the_photo_check_waits_long_enough_for_the_vision_model_to_load():
    # About 25 s to load the model back onto the card, then about 10 s to answer.
    assert guardian.MEDIA_MODEL_TIMEOUT_SECONDS >= 45


async def test_second_pass_prefers_guardian_monitor_model_over_vision_ocr_model(monkeypatch):
    """Second pass uses guardian_monitor_model when set and distinct from vision_ocr_model."""
    settings = {
        "vision_ocr_proxy_url": "http://vision.test",
        "vision_ocr_model": "qwen2.5-vl:7b",
        "guardian_monitor_model": "qwen3.5-vl:9b",
        "llm_local_url": "http://llm.local",
    }

    async def _fetch_installed(_session, url):
        return ["qwen2.5-vl:7b", "qwen3.5-vl:9b"]

    monkeypatch.setattr(guardian._model_cfg, "fetch_installed_models", _fetch_installed)
    monkeypatch.setattr(guardian._model_cfg, "check_setting_model", lambda setting, model, installed: None)

    model, url, reason = await guardian._verify_model_choice(None, settings)
    assert model == "qwen3.5-vl:9b"
    assert url == "http://vision.test"
    assert reason == ""


async def test_second_pass_falls_back_to_vision_ocr_model_when_monitor_model_unset(monkeypatch):
    """Second pass falls back to vision_ocr_model when guardian_monitor_model is not set."""
    settings = {
        "vision_ocr_proxy_url": "http://vision.test",
        "vision_ocr_model": "qwen2.5-vl:7b",
        "llm_local_url": "http://llm.local",
    }

    async def _fetch_installed(_session, url):
        return ["qwen2.5-vl:7b"]

    monkeypatch.setattr(guardian._model_cfg, "fetch_installed_models", _fetch_installed)
    monkeypatch.setattr(guardian._model_cfg, "check_setting_model", lambda setting, model, installed: None)

    model, url, reason = await guardian._verify_model_choice(None, settings)
    assert model == "qwen2.5-vl:7b"
    assert url == "http://vision.test"
    assert reason == ""

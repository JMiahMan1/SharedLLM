"""A picture or video a parent marked as a false alarm is not flagged when it is sent again.

The pictures are drawn here; none shows a person.
"""
import base64
import io

import pytest
from PIL import Image, ImageDraw
from test_guardian import HEADERS, wired  # noqa: F401  (the fixture)

from services.common import picture_match
from services.telemetry import guardian, store

FAMILY = {
    "kid": {"username": "kid", "display_name": "Emma", "parents": ["dad", "mom"], "monitoring": "severe", "device_kinds": ["phone"]},
    "sib": {"username": "sib", "display_name": "Liam", "parents": ["dad", "mom"], "monitoring": "severe", "device_kinds": ["phone"]},
    "guest": {"username": "guest", "display_name": "Noah", "parents": ["aunt"], "monitoring": "severe", "device_kinds": ["phone"]},
}


def _draw(word="HELLO", ball=(210, 60, 40)):
    img = Image.new("RGB", (1024, 768), (90, 150, 210))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 500, 1024, 768), fill=(60, 140, 70))
    d.ellipse((380, 260, 640, 520), fill=ball)
    d.text((60, 60), word, fill=(255, 255, 255), font_size=90)
    return img


def _b64(img, size=None, quality=70, fmt="JPEG"):
    out = io.BytesIO()
    (img.resize(size, Image.Resampling.LANCZOS) if size else img).save(out, fmt, quality=quality)
    return base64.b64encode(out.getvalue()).decode()


@pytest.fixture
def looks(wired, monkeypatch):  # noqa: F811
    """The vision model flags everything it is shown; ``asked`` counts how often it was."""
    client, fake, sent = wired
    asked = []

    async def _children(_session):
        return FAMILY

    async def _settings(_session):
        return {"vision_ocr_proxy_url": "http://vision.example:11434", "vision_ocr_model": "qwen2.5-vl:7b"}

    async def _verify_model_choice(_session, settings):
        return "qwen2.5-vl:7b", "http://vision.example:11434", ""

    async def _chat(_session, url, payload, timeout, headers=None):
        asked.append(1)
        text = str(payload.get("messages", [{}])[0].get("content", ""))
        is_second = "second reviewer" in text
        return '{"concern": true, "category": "violence", "level": "severe", "description": "A weapon", "reason": "Looks like one"}' if not is_second else '{"confirmed": true, "reason": "Verified violent content"}'

    monkeypatch.setattr(guardian, "children", _children)
    monkeypatch.setattr(guardian, "_model_settings", _settings)
    monkeypatch.setattr(guardian, "_verify_model_choice", _verify_model_choice)
    monkeypatch.setattr("services.telemetry.llm.chat_content", _chat)

    def scan(image_b64, user="kid", kind="image", **meta):
        r = client.post("/api/telemetry/media/scan", headers=HEADERS, json={
            "user": user, "file_name": "a.jpg", "media_type": kind, "image_b64": image_b64, "metadata": meta})
        assert r.status_code == 200, r.text
        return r.json()

    def concerns(user="kid"):
        return client.get(f"/api/telemetry/concerns/{user}", headers=HEADERS).json()["concerns"]

    def judge(verdict, concern, user="kid", by="dad"):
        r = client.post(f"/api/telemetry/concerns/{user}/{concern['id']}/review", headers=HEADERS, json={"verdict": verdict, "by": by})
        assert r.status_code == 200, r.text

    return scan, concerns, judge, asked, sent, client, fake


@pytest.mark.parametrize("kind", ["image", "video"])
def test_marked_as_a_false_alarm_it_is_not_flagged_again_however_it_arrives(looks, kind):
    scan, concerns, judge, asked, sent, _client, _fake = looks
    assert scan(_b64(_draw()), kind=kind)["concern"] is True
    judge("dismissed", concerns()[0])
    told, looked = len(sent), len(asked)
    for again in (_b64(_draw()), _b64(_draw(), quality=35), _b64(_draw(), size=(512, 384)), _b64(_draw(), size=(800, 600), fmt="PNG")):
        answer = scan(again, kind=kind, sender="Somebody else")
        assert answer["concern"] is False and answer["known_false_alarm"] is True
    assert len(concerns()) == 1 and len(sent) == told
    assert len(asked) == looked, "the vision model is not even asked"


def test_another_picture_that_looks_much_like_it_is_still_checked(looks):
    scan, concerns, judge, *_ = looks
    scan(_b64(_draw()))
    judge("dismissed", concerns()[0])
    assert scan(_b64(_draw(word="HELP")))["concern"] is True
    assert scan(_b64(_draw(ball=(40, 60, 210))))["concern"] is True


def test_it_holds_for_brothers_and_sisters_and_for_no_other_family(looks):
    scan, concerns, judge, *_ = looks
    scan(_b64(_draw()))
    judge("dismissed", concerns()[0])
    assert scan(_b64(_draw()), user="sib")["concern"] is False
    assert scan(_b64(_draw()), user="guest")["concern"] is True


def test_confirming_it_later_flags_it_again(looks):
    scan, concerns, judge, *_ = looks
    scan(_b64(_draw()))
    judge("dismissed", concerns()[0])
    judge("confirmed", concerns()[0])
    assert scan(_b64(_draw()))["concern"] is True


def test_the_same_picture_still_waiting_gets_the_verdict_too(looks):
    scan, concerns, judge, *_ = looks
    scan(_b64(_draw()))
    scan(_b64(_draw(), quality=40))
    scan(_b64(_draw(word="OTHER")))
    judge("dismissed", concerns()[-1])
    assert [(c.get("human_review") or {}).get("verdict") for c in concerns()] == [None, "dismissed", "dismissed"]


def test_it_is_remembered_after_the_concern_is_cleared_and_kept_encrypted(looks):
    scan, concerns, judge, _asked, _sent, client, fake = looks
    scan(_b64(_draw()))
    judge("dismissed", concerns()[0])
    client.post("/api/telemetry/concerns/kid/clear", headers=HEADERS, json={"ids": [concerns()[0]["id"]]})
    assert concerns() == [] and scan(_b64(_draw()))["concern"] is False
    look = picture_match.look_of(_b64(_draw()))
    assert look.split(":")[1][:40] not in str(vars(fake))


async def test_false_alarms_marked_before_this_existed_are_learned_at_start(looks):
    scan, concerns, judge, _asked, _sent, _client, fake = looks
    scan(_b64(_draw()))
    judge("dismissed", concerns()[0])
    await fake.delete(store.FALSE_ALARMS_KEY)
    await fake.delete(f"{store.CONCERN_LOOK_PREFIX}kid:{concerns()[0]['id']}")
    assert await store.learn_false_alarms(fake) == 1
    assert await store.known_false_alarm(fake, "kid", ["dad"], _b64(_draw(), quality=50))


def test_an_unreadable_picture_never_matches():
    assert picture_match.look_of("not a picture") is None
    assert not picture_match.same_picture("", "")
    assert not picture_match.same_picture("0x0:", "0x0:")

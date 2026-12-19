import base64
import wave

import pytest
from fastapi.testclient import TestClient

from services.gateway import automation_routes, main, wake_voice


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("WAKE_VOICE_DIR", str(tmp_path / "wake_voice"))
    wake_voice.check_storage()
    wake_voice._storage_error = ""
    yield


def _wav(seconds: float = 1.0) -> bytes:
    pcm = (b"\x00\x00" * int(16000 * seconds))
    return wake_voice.wrap_wav(pcm)


def _non_admin(monkeypatch):
    async def fake(_request):
        return {"user": "robin", "is_admin": False, "family_role": "child"}

    monkeypatch.setattr(main, "_resolve_strict_identity", fake)
    return TestClient(main.app, headers={"Authorization": "Bearer test-token", "X-API-Key": "test-token"})


def _hub_recorder(monkeypatch):
    calls = []

    class Resp:
        status = 200

        async def json(self, content_type=None):
            return {"session": {"session_id": "s1", "satellite": "sat-1", "satellite_name": "Kitchen",
                                "person": "robin", "requested_by": "admin", "state": "capturing", "detail": "",
                                "style": "normal", "takes_done": 0, "takes_total": 10, "takes": []},
                    "satellites": [{"entry_id": "sat-1", "title": "Kitchen", "name": "kitchen",
                                    "area": "Kitchen", "connected": True, "features": ["start_conversation"],
                                    "eligible": True, "reason": "", "session": None}],
                    "sessions": []}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Client:
        def request(self, method, url, **kw):
            calls.append({"method": method, "url": url, **kw})
            return Resp()

    class Shared:
        async def __aenter__(self):
            return Client()

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(main, "shared_http_client", lambda: Shared())
    monkeypatch.setattr(automation_routes, "INTERNAL_SECRET", "made-up-secret")
    monkeypatch.setattr("services.common.hub_login.homehub_url", lambda: "http://hub.example:8123")
    from services.gateway import config as gw_config
    if hasattr(gw_config, "HOMEHUB_URL"):
        monkeypatch.setattr(gw_config, "HOMEHUB_URL", "http://hub.example:8123")
    try:
        from services import config as svc_config
        if hasattr(svc_config, "HOMEHUB_URL"):
            monkeypatch.setattr(svc_config, "HOMEHUB_URL", "http://hub.example:8123")
    except Exception:
        pass
    return calls


def test_retrain_proxy_routes_require_parent_or_admin(client, monkeypatch):
    _hub_recorder(monkeypatch)
    kid = _non_admin(monkeypatch)
    for method, path in [("GET", "/api/wake-voice/retrain/satellites"),
                         ("POST", "/api/wake-voice/retrain/start"),
                         ("GET", "/api/wake-voice/retrain/session?satellite=sat-1"),
                         ("POST", "/api/wake-voice/retrain/cancel")]:
        resp = kid.request(method, path, json={"satellite": "sat-1", "person": "robin"})
        assert resp.status_code == 403


def test_retrain_proxy_uses_internal_hub_auth(client, monkeypatch):
    calls = _hub_recorder(monkeypatch)

    resp = client.get("/api/wake-voice/retrain/satellites")
    assert resp.status_code == 200
    assert resp.json()["satellites"][0]["entry_id"] == "sat-1"
    assert calls[-1]["url"] == "http://hub.example:8123/hub/wake_retrain/satellites"
    assert calls[-1]["headers"]["Authorization"] == "Bearer made-up-secret"

    resp = client.post("/api/wake-voice/retrain/start", json={"satellite": "sat-1", "person": "Robin"})
    assert resp.status_code == 200
    assert calls[-1]["url"] == "http://hub.example:8123/hub/wake_retrain/start"
    assert calls[-1]["json"]["person"] == "robin"
    assert calls[-1]["json"]["satellite"] == "sat-1"
    assert isinstance(calls[-1]["json"]["requested_by"], str)

    resp = client.get("/api/wake-voice/retrain/session", params={"satellite": "sat-1"})
    assert resp.status_code == 200
    assert calls[-1]["params"] == {"satellite": "sat-1"}

    resp = client.post("/api/wake-voice/retrain/cancel", json={"satellite": "sat-1"})
    assert resp.status_code == 200
    assert calls[-1]["json"] == {"satellite": "sat-1"}


def test_retrain_proxy_rejects_bad_person_or_satellite(client, monkeypatch):
    _hub_recorder(monkeypatch)
    bad_person = client.post("/api/wake-voice/retrain/start", json={"satellite": "sat-1", "person": "../nope"})
    assert bad_person.status_code == 422
    bad_sat = client.post("/api/wake-voice/retrain/start", json={"satellite": "../nope", "person": "robin"})
    assert bad_sat.status_code == 422


def test_internal_retrain_clip_requires_secret_and_saves_positive_clip(client):
    body = {"person": "robin", "style": "normal", "audio_b64": base64.b64encode(_wav(1.0)).decode()}
    denied = client.post("/internal/wake-voice/retrain-clip", json=body)
    assert denied.status_code == 403

    ok = client.post("/internal/wake-voice/retrain-clip", json=body, headers={"X-Internal-Secret": wake_voice.INTERNAL_SECRET})
    assert ok.status_code == 200
    clip = ok.json()["clip"]
    assert clip["person"] == "robin"
    assert clip["style"] == "normal"
    assert clip["label"] == "positive"
    assert clip["source"] == "retrain"

    # Stored as a real 16 kHz mono 16-bit WAV.
    wav_path = wake_voice.root() / "robin" / "positive" / "normal" / clip["filename"]
    assert wav_path.is_file()
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2


def test_internal_retrain_clip_rejects_invalid_payloads(client):
    headers = {"X-Internal-Secret": wake_voice.INTERNAL_SECRET}
    good = base64.b64encode(_wav(1.0)).decode()
    assert client.post("/internal/wake-voice/retrain-clip", headers=headers,
                       json={"person": "robin", "style": "household", "audio_b64": good}).status_code == 422
    assert client.post("/internal/wake-voice/retrain-clip", headers=headers,
                       json={"person": "../x", "style": "normal", "audio_b64": good}).status_code == 422
    assert client.post("/internal/wake-voice/retrain-clip", headers=headers,
                       json={"person": "robin", "style": "normal", "audio_b64": "not-base64!!!"}).status_code == 400
    # Not a valid 16k mono 16-bit WAV payload.
    bad_wav = base64.b64encode(b"RIFFxxxxWAVEjunk").decode()
    assert client.post("/internal/wake-voice/retrain-clip", headers=headers,
                       json={"person": "robin", "style": "normal", "audio_b64": bad_wav}).status_code == 422

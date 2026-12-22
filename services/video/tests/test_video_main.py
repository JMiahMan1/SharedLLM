"""Integration tests for the Videos service FastAPI app."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from services.video import cache, models
from services.video import main as video_main
from services.video import settings as video_settings

SECRET = "test-video-internal-secret"


def _auth(user: str = "dad", *, role: str = "father", admin: bool = False, minor: bool = False) -> dict[str, str]:
    headers = {"X-Internal-Secret": SECRET, "X-User-Id": user, "X-User-Role": role}
    if admin:
        headers["X-Is-Admin"] = "true"
    if minor:
        headers["X-User-Is-Minor"] = "true"
    return headers


def _policy(*, terms_ack: bool = True, kids_approve: bool = True, platforms_csv: str = "youtube", blocklist: str = ""):
    raw = {"video_platforms": platforms_csv}
    if blocklist:
        raw["video_blocklist"] = blocklist
    return video_settings.VideoSettings(
        raw=raw,
        platform_keys=tuple(k.strip() for k in platforms_csv.split(",") if k.strip()),
        quality="720p",
        household_quota_mb=20480,
        user_quota_mb=5120,
        terms_ack=terms_ack,
        kids_approve=kids_approve,
        notifications="off",
        feed_interval_s=900,
    )


@pytest.fixture
def video_client(tmp_path, monkeypatch):
    db_file = tmp_path / "videos.db"
    cache_dir = tmp_path / "video-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VIDEO_DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("VIDEO_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(video_main, "INTERNAL_SECRET", SECRET)
    video_main.app.state.engine = None
    video_settings.reset_cache()
    monkeypatch.setattr(video_main.video_settings, "load", AsyncMock(return_value=_policy()))
    with TestClient(video_main.app) as client:
        yield client, cache_dir
    video_main.app.state.engine = None


def _seed_video(video_id: str = "youtube:abc123def45", *, title: str = "Test Video", is_live: bool = False):
    with Session(video_main._db()) as session:
        v = models.Video(
            id=video_id,
            platform="youtube",
            external_id=video_id.split(":", 1)[-1],
            channel_id="youtube:UCabc123",
            channel_name="Test Channel",
            source_target="youtube:channel:UCabc123",
            title=title,
            duration_s=300.0,
            source_url=f"https://www.youtube.com/watch?v={video_id.split(':', 1)[-1]}",
            is_live=is_live,
        )
        session.add(v)
        session.commit()


def test_health_and_auth_enforcement(video_client):
    client, _ = video_client
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["service"] == "video"

    assert client.get("/settings").status_code == 403
    assert client.get("/search?q=test").status_code == 403
    assert client.get("/feed").status_code == 403
    assert client.get("/subscriptions").status_code == 403
    assert client.get("/cache").status_code == 403
    assert client.get("/playlists").status_code == 403
    assert client.post("/internal/users/alice/purge").status_code == 403


def test_settings_and_search_filtering(video_client, monkeypatch):
    client, _ = video_client
    monkeypatch.setattr(
        video_main.video_settings,
        "load",
        AsyncMock(return_value=_policy(blocklist="badword")),
    )
    monkeypatch.setattr(
        video_main.execution_client,
        "search",
        AsyncMock(return_value=[
            {"id": "youtube:ok1", "title": "Good Video", "channel": "Good Chan", "age_limit": 0},
            {"id": "youtube:blk", "title": "Contains badword here", "channel": "Good Chan", "age_limit": 0},
            {"id": "youtube:age", "title": "Teen Clip", "channel": "Good Chan", "age_limit": 13},
        ]),
    )

    r = client.get("/settings", headers=_auth("dad"))
    assert r.status_code == 200
    assert r.json()["enabled_platforms"] == ["youtube"]
    assert r.json()["is_admin"] is True

    r = client.get("/search", params={"q": "good"}, headers=_auth("noah", role="child", minor=True))
    assert r.status_code == 200
    ids = [v["id"] for v in r.json()["results"]]
    assert ids == ["youtube:ok1"]

    # Disabled platform rejected
    assert client.get("/search", params={"q": "good", "platform": "vimeo"}, headers=_auth("dad")).status_code == 400


def test_subscriptions_household_admin_guard_and_minor_approval(video_client, monkeypatch):
    client, _ = video_client
    monkeypatch.setattr(
        video_main.feeds,
        "refresh_target",
        AsyncMock(return_value=(None, [], [])),
    )

    # Minor request creates an approval instead of subscribing directly; duplicate click does not 500
    body = {"url": "https://www.youtube.com/channel/UCabc123"}
    r1 = client.post("/subscriptions", json=body, headers=_auth("noah", role="child", minor=True))
    assert r1.status_code == 201
    assert r1.json()["status"] == "pending_approval"
    r2 = client.post("/subscriptions", json=body, headers=_auth("noah", role="child", minor=True))
    assert r2.status_code == 201
    assert r2.json()["status"] == "pending_approval"

    # Non-parent cannot view approvals; parent can view and approve
    assert client.get("/approvals", headers=_auth("noah", role="child", minor=True)).status_code == 403
    approvals = client.get("/approvals", headers=_auth("dad")).json()["approvals"]
    assert len(approvals) == 1
    aid = approvals[0]["id"]
    dec = client.post(f"/approvals/{aid}", json={"approve": True}, headers=_auth("dad"))
    assert dec.status_code == 200
    assert dec.json()["status"] == "approved"

    # Adult subscribes to household list
    sub = client.post("/subscriptions", json=body, headers=_auth("dad"))
    assert sub.status_code == 201
    assert sub.json()["status"] == "subscribed"
    sub_id = sub.json()["id"]

    # Child cannot modify or delete household subscription
    assert client.patch(f"/subscriptions/{sub_id}", json={"notify": True}, headers=_auth("noah", role="child", minor=True)).status_code == 403
    assert client.delete(f"/subscriptions/{sub_id}", headers=_auth("noah", role="child", minor=True)).status_code == 403

    # Admin can modify and delete household subscription
    assert client.patch(f"/subscriptions/{sub_id}", json={"notify": True}, headers=_auth("dad")).status_code == 200
    assert client.delete(f"/subscriptions/{sub_id}", headers=_auth("dad")).status_code == 200


def test_video_detail_progress_and_save_offline(video_client, monkeypatch):
    client, cache_dir = video_client
    _seed_video("youtube:abc123def45")

    r = client.get("/videos/youtube:abc123def45", headers=_auth("dad"))
    assert r.status_code == 200
    assert r.json()["title"] == "Test Video"

    # Progress near end marks watched
    p = client.post(
        "/videos/youtube:abc123def45/progress",
        json={"position_s": 290.0, "duration_s": 300.0, "watched": False},
        headers=_auth("dad"),
    )
    assert p.status_code == 200
    assert p.json()["watched"] is True

    # Save offline: refused when terms_ack is False
    monkeypatch.setattr(video_main.video_settings, "load", AsyncMock(return_value=_policy(terms_ack=False)))
    monkeypatch.setattr(video_main.safety, "screen", AsyncMock(return_value={"ok": True, "why": ""}))
    r_no_terms = client.post("/videos/youtube:abc123def45/save", json={"quality": "720p"}, headers=_auth("dad"))
    assert r_no_terms.status_code == 409

    # Save offline: succeeds when terms_ack is True
    monkeypatch.setattr(video_main.video_settings, "load", AsyncMock(return_value=_policy(terms_ack=True)))
    r_ok = client.post("/videos/youtube:abc123def45/save", json={"quality": "720p"}, headers=_auth("dad"))
    assert r_ok.status_code == 202
    entry_id = r_ok.json()["entry_id"]

    # Pin and stream ready file; reject path traversal
    assert client.post(f"/cache/{entry_id}/pin?pinned=true", headers=_auth("dad")).status_code == 200
    rel = cache.relative_path("youtube:abc123def45", "720p")
    fpath = cache_dir / rel
    fpath.parent.mkdir(parents=True, exist_ok=True)
    fpath.write_bytes(b"fake-mp4-bytes")
    with Session(video_main._db()) as session:
        entry = session.get(models.CacheEntry, entry_id)
        entry.status = models.CACHE_READY
        entry.path = rel
        entry.size_bytes = 14
        session.add(entry)
        session.commit()

    stream = client.get(f"/cache/stream/{entry_id}", headers=_auth("dad"))
    assert stream.status_code == 200
    assert stream.content == b"fake-mp4-bytes"

    # Path traversal in DB row is blocked with 403
    with Session(video_main._db()) as session:
        entry = session.get(models.CacheEntry, entry_id)
        entry.path = "../../etc/passwd"
        session.add(entry)
        session.commit()
    assert client.get(f"/cache/stream/{entry_id}", headers=_auth("dad")).status_code == 403

    assert client.delete(f"/cache/{entry_id}", headers=_auth("dad")).status_code == 200


def test_playlists_add_remove_item_not_shadowed_by_delete_playlist(video_client):
    client, _ = video_client
    _seed_video("youtube:abc123def45")

    created = client.post("/playlists", json={"name": "Watch Later"}, headers=_auth("dad"))
    assert created.status_code == 201
    pid = created.json()["id"]

    added = client.post(f"/playlists/{pid}/items", json={"video_id": "youtube:abc123def45"}, headers=_auth("dad"))
    assert added.status_code == 201

    # Removing an item MUST hit remove_from_playlist, NOT delete_playlist!
    removed = client.delete(f"/playlists/{pid}/items/youtube:abc123def45", headers=_auth("dad"))
    assert removed.status_code == 200
    assert removed.json()["video_id"] == "youtube:abc123def45"

    # Playlist itself still exists and is now empty
    pls = client.get("/playlists", headers=_auth("dad")).json()["playlists"]
    assert len(pls) == 1
    assert pls[0]["videos"] == []

    # Deleting the playlist itself works
    assert client.delete(f"/playlists/{pid}", headers=_auth("dad")).status_code == 200


def test_channels_and_internal_purge(video_client, monkeypatch):
    client, _ = video_client
    monkeypatch.setattr(
        video_main.execution_client,
        "channel",
        AsyncMock(return_value={"channel": {"name": "Test Channel"}, "videos": []}),
    )
    r = client.get("/channels", params={"target_id": "UCabc123"}, headers=_auth("dad"))
    assert r.status_code == 200

    # Create user playlist then purge user
    client.post("/playlists", json={"name": "Temp"}, headers=_auth("guest1", role="member"))
    purged = client.post("/internal/users/guest1/purge", headers=_auth("dad"))
    assert purged.status_code == 200
    assert purged.json()["removed"]["playlists"] == 1

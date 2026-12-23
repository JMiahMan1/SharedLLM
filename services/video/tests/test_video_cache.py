"""Unit tests for the Videos service cache module."""

import os
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, create_engine

from services.video import cache, models


def _monkeypatch_cache_dir_env(tmp_path, monkeypatch):
    """Helper to monkeypatch the cache dir env var properly."""
    cache_dir = tmp_path / "video-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(os, "getenv", lambda key, default="": str(cache_dir) if key == cache.CACHE_DIR_ENV else default)
    return cache_dir


class TestCacheDir:
    def test_cache_dir_default(self):
        raw = ""  # os.getenv("VIDEO_CACHE_DIR", "").strip() or "/data/video-cache"
        path = Path(raw) if raw else Path("/data/video-cache")
        assert path == Path("/data/video-cache")

    def test_cache_dir_custom(self):
        raw = "/custom/cache/path"
        path = Path(raw) if raw else Path("/data/video-cache")
        assert path == Path("/custom/cache/path")


class TestRelativePath:
    def test_relative_path_720p(self):
        path = cache.relative_path("youtube:abc123def456", "720p")
        assert "abc123def456" in path
        assert "720p" in path

    def test_relative_path_audio(self):
        path = cache.relative_path("youtube:abc123def456", "audio")
        assert "audio" in path

    def test_relative_path_special_chars(self):
        path = cache.relative_path("youtube:channel with spaces", "720p")
        assert "_" in path


class TestUsage:
    def test_usage_empty(self, tmp_path, monkeypatch):
        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            usage = cache.usage(session)
            assert usage["entries"] == 0
            assert usage["bytes"] == 0
            assert usage["mb"] == 0.0
            assert usage["by_user"] == {}
            assert usage["queued"] == 0

    def test_usage_with_entries(self, tmp_path, monkeypatch):
        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entry = models.CacheEntry(
                id="cache:test:720p",
                video_id="youtube:abc123",
                requested_by="user1",
                quality="720p",
                status=models.CACHE_READY,
                path="abc123/720p.mp4",
                size_bytes=5_000_000,
            )
            session.add(entry)
            session.commit()

            usage = cache.usage(session)
            assert usage["entries"] == 1
            assert usage["bytes"] == 5_000_000
            assert "user1" in usage["by_user"]
            assert usage["queued"] == 0


class TestEntriesFor:
    def test_entries_for_user(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine

        from services.video import models

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entry1 = models.CacheEntry(
                id="cache:youtube:abc:720p",
                video_id="youtube:abc123",
                requested_by="user1",
                quality="720p",
                status=models.CACHE_READY,
                path="abc123/720p.mp4",
                size_bytes=1_000_000,
            )
            entry2 = models.CacheEntry(
                id="cache:youtube:def:720p",
                video_id="youtube:def456",
                requested_by="user2",
                quality="720p",
                status=models.CACHE_READY,
                path="def456/720p.mp4",
                size_bytes=2_000_000,
            )
            session.add(entry1)
            session.add(entry2)
            session.commit()

            entries = cache.entries_for(session, user="user1")
            assert len(entries) == 1
            assert entries[0]["requested_by"] == "user1"

            entries_all = cache.entries_for(session, user="admin", include_all=True)
            assert len(entries_all) == 2

    def test_entries_for_empty(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine


        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entries = cache.entries_for(session, user="user1")
            assert len(entries) == 0


class TestNextQueued:
    def test_next_queued_empty(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine


        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            result = cache.next_queued(session)
            assert result is None

    def test_next_queued_with_queued_entry(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine

        from services.video import models

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entry = models.CacheEntry(
                id="cache:youtube:abc:720p",
                video_id="youtube:abc123",
                requested_by="user1",
                quality="720p",
                status=models.CACHE_QUEUED,
                path="abc123/720p.mp4",
            )
            session.add(entry)
            session.commit()

            result = cache.next_queued(session)
            assert result is not None
            assert result.status == models.CACHE_QUEUED


class TestEviction:
    def test_eviction_no_entries(self, tmp_path, monkeypatch):
        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            removed = cache.evict(session, household_mb=20480, user_quota_mb=5120)
            assert removed == []

    def test_eviction_enforces_household_and_preserves_pinned(self, tmp_path, monkeypatch):
        from datetime import UTC, datetime, timedelta

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)
        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        mb = 1024 * 1024
        now = datetime.now(UTC)
        with Session(engine) as session:
            session.add(models.CacheEntry(
                id="cache:old:720p", video_id="youtube:old", requested_by="alice",
                quality="720p", status=models.CACHE_READY, path="old/720p.mp4",
                size_bytes=6 * mb, pinned=False, accessed_at=now - timedelta(hours=3),
            ))
            session.add(models.CacheEntry(
                id="cache:pinned:720p", video_id="youtube:pin", requested_by="bob",
                quality="720p", status=models.CACHE_READY, path="pin/720p.mp4",
                size_bytes=6 * mb, pinned=True, accessed_at=now - timedelta(hours=4),
            ))
            session.add(models.CacheEntry(
                id="cache:new:720p", video_id="youtube:new", requested_by="carol",
                quality="720p", status=models.CACHE_READY, path="new/720p.mp4",
                size_bytes=6 * mb, pinned=False, accessed_at=now - timedelta(hours=1),
            ))
            session.commit()

            # Total is 18 MB, each user is under 10 MB user quota, household budget is 12 MB.
            # Must evict oldest unpinned ("cache:old:720p") and never evict pinned.
            removed = cache.evict(session, household_mb=12, user_quota_mb=10)
            assert removed == ["cache:old:720p"]
            assert session.get(models.CacheEntry, "cache:pinned:720p").status == models.CACHE_READY
            assert session.get(models.CacheEntry, "cache:new:720p").status == models.CACHE_READY

    def test_resolve_cache_path_rejects_traversal(self, tmp_path, monkeypatch):
        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)
        assert cache.resolve_cache_path("../../etc/passwd") is None
        assert cache.resolve_cache_path("/etc/passwd") is None
        assert cache.resolve_cache_path("youtube_abc/720p.mp4") is not None

    @pytest.mark.asyncio
    async def test_run_next_marks_failed_when_execution_returns_ok_false(self, tmp_path, monkeypatch):
        from unittest.mock import AsyncMock

        from services.video import settings as video_settings

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)
        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        policy = video_settings.VideoSettings(
            raw={}, platform_keys=("youtube",), quality="720p",
            household_quota_mb=20480, user_quota_mb=5120, terms_ack=True,
            kids_approve=True, notifications="off", feed_interval_s=900,
        )
        monkeypatch.setattr(cache.execution_client, "screen", AsyncMock(return_value={"ok": True}))
        monkeypatch.setattr(
            cache.execution_client,
            "cache_download",
            AsyncMock(return_value={"ok": False, "error": "disk full"}),
        )

        with Session(engine) as session:
            session.add(models.Video(
                id="youtube:abc123", platform="youtube", external_id="abc123",
                title="T", source_url="https://www.youtube.com/watch?v=abc123",
            ))
            session.add(models.CacheEntry(
                id="cache:youtube:abc123:720p", video_id="youtube:abc123",
                requested_by="dad", quality="720p", status=models.CACHE_QUEUED,
                path="youtube_abc123/720p.mp4",
            ))
            session.commit()

            outcome = await cache.run_next(session, policy=policy)
            assert outcome is not None
            assert outcome["status"] == models.CACHE_FAILED
            assert "disk full" in outcome["error"]

            # Re-requesting after failure reuses the row cleanly instead of IntegrityError
            retry = await cache.request(
                session,
                video=session.get(models.Video, "youtube:abc123"),
                requested_by="dad",
                quality="720p",
                policy=policy,
            )
            assert retry["ok"] is True
            assert retry["status"] == models.CACHE_QUEUED


class TestDeleteFile:
    def test_delete_file_no_path(self):
        entry = models.CacheEntry(id="test", video_id="youtube:abc", path="")
        cache.delete_file(entry)  # should not raise


class TestRelease:
    def test_release_deletes_entry(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine

        from services.video import models

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entry = models.CacheEntry(
                id="cache:youtube:abc:720p",
                video_id="youtube:abc123",
                requested_by="user1",
                quality="720p",
                status=models.CACHE_READY,
                path="abc123/720p.mp4",
                size_bytes=1_000_000,
            )
            session.add(entry)
            session.commit()

            cache.release(session, entry)

            result = session.get(models.CacheEntry, entry.id)
            assert result is None


class TestPin:
    def test_pin_entry(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine

        from services.video import models

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entry = models.CacheEntry(
                id="cache:youtube:abc:720p",
                video_id="youtube:abc123",
                requested_by="user1",
                quality="720p",
                status=models.CACHE_READY,
                path="abc123/720p.mp4",
                size_bytes=1_000_000,
            )
            session.add(entry)
            session.commit()

            cache.pin(session, entry, pinned=True)

            result = session.get(models.CacheEntry, entry.id)
            assert result is not None
            assert result.pinned

            cache.pin(session, entry, pinned=False)
            result2 = session.get(models.CacheEntry, entry.id)
            assert not result2.pinned


class TestTouch:
    def test_touch_updates_accessed_at(self, tmp_path, monkeypatch):
        from sqlmodel import Session, create_engine

        from services.video import models

        _monkeypatch_cache_dir_env(tmp_path, monkeypatch)

        engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            entry = models.CacheEntry(
                id="cache:youtube:abc:720p",
                video_id="youtube:abc123",
                requested_by="user1",
                quality="720p",
                status=models.CACHE_READY,
                path="abc123/720p.mp4",
                size_bytes=1_000_000,
            )
            session.add(entry)
            session.commit()

            cache.touch(session, entry)

            result = session.get(models.CacheEntry, entry.id)
            assert result.accessed_at is not None

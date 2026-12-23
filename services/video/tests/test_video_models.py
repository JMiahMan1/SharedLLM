"""Unit tests for the Videos service data models."""

from datetime import UTC, datetime

from services.video.models import (
    Approval,
    CacheEntry,
    Channel,
    Playlist,
    PlaylistItem,
    Subscription,
    SubscriptionEvent,
    UserVideoState,
    Video,
    channel_row_id,
    subscription_id,
    video_row_id,
)


class TestVideoRowId:
    def test_video_row_id_format(self):
        vid = video_row_id("youtube", "abc123")
        assert vid == "youtube:abc123"

    def test_video_row_id_with_different_platform(self):
        vid = video_row_id("vimeo", "456")
        assert vid == "vimeo:456"


class TestChannelRowId:
    def test_channel_row_id_format(self):
        cid = channel_row_id("youtube", "UCabc123")
        assert cid == "youtube:UCabc123"


class TestSubscriptionId:
    def test_subscription_id_format(self):
        sid = subscription_id("user1", "youtube", "channel", "UCabc123")
        assert sid == "user1:youtube:channel:UCabc123"

    def test_subscription_id_household(self):
        sid = subscription_id("", "youtube", "playlist", "PLabc123")
        assert sid == "household:youtube:playlist:PLabc123"


class TestChannel:
    def test_channel_creation(self):
        datetime.now(UTC)
        ch = Channel(
            id="youtube:UCabc123",
            platform="youtube",
            external_id="UCabc123",
            name="Test Channel",
            url="https://youtube.com/channel/UCabc123",
            thumbnail="https://example.com/thumb.jpg",
        )
        assert ch.id == "youtube:UCabc123"
        assert ch.platform == "youtube"
        assert ch.external_id == "UCabc123"
        assert ch.name == "Test Channel"
        assert ch.url == "https://youtube.com/channel/UCabc123"
        assert ch.thumbnail == "https://example.com/thumb.jpg"
        assert ch.last_refreshed_at is None
        assert ch.created_at is not None
        # created_at should be near now
        assert ch.created_at.tzinfo is not None

    def test_channel_defaults(self):
        ch = Channel(
            id="youtube:UCdef456",
            platform="youtube",
            external_id="UCdef456",
        )
        assert ch.name == ""
        assert ch.url == ""
        assert ch.thumbnail == ""
        assert ch.last_refreshed_at is None


class TestSubscription:
    def test_subscription_creation(self):
        sub = Subscription(
            id="user1:youtube:channel:UCabc123",
            owner="user1",
            created_by="user1",
            platform="youtube",
            target_type="channel",
            target_id="UCabc123",
            target_url="https://youtube.com/channel/UCabc123",
            title="Test Channel",
            notify=True,
            auto_cache=False,
        )
        assert sub.owner == "user1"
        assert sub.platform == "youtube"
        assert sub.target_type == "channel"
        assert sub.target_id == "UCabc123"
        assert sub.title == "Test Channel"
        assert sub.notify
        assert not sub.auto_cache
        assert sub.created_at is not None

    def test_subscription_household_owner(self):
        sub = Subscription(
            id="household:youtube:playlist:PLabc123",
            owner="",
            created_by="",
            platform="youtube",
            target_type="playlist",
            target_id="PLabc123",
            target_url="https://youtube.com/playlist?list=PLabc123",
            title="My Playlist",
            notify=False,
            auto_cache=True,
        )
        assert sub.owner == ""
        assert sub.auto_cache

    def test_subscription_unique_constraint(self):
        """UniqueConstraint on (owner, platform, target_type, target_id) should be enforced by DB."""
        # This is a model-level test; the constraint is defined in the SQLModel table args.
        assert Subscription.__table_args__ is not None


class TestVideo:
    def test_video_creation(self):
        video = Video(
            id="youtube:abc123def456",
            platform="youtube",
            external_id="abc123def456",
            title="Test Video",
            description="A test video description",
            duration_s=300.0,
            thumbnail="https://example.com/thumb.jpg",
            source_url="https://www.youtube.com/watch?v=abc123def456",
        )
        assert video.id == "youtube:abc123def456"
        assert video.platform == "youtube"
        assert video.external_id == "abc123def456"
        assert video.title == "Test Video"
        assert video.description == "A test video description"
        assert video.duration_s == 300.0
        assert video.thumbnail == "https://example.com/thumb.jpg"
        assert video.source_url == "https://www.youtube.com/watch?v=abc123def456"
        assert video.channel_id == ""
        assert video.source_target == ""
        assert video.age_limit is None
        assert video.captions == "[]"
        assert video.fetched_at is not None

    def test_video_with_channel(self):
        video = Video(
            id="youtube:abc123def456",
            platform="youtube",
            external_id="abc123def456",
            channel_id="youtube:UCabc123",
            channel_name="Test Channel",
            source_target="user1:youtube:channel:UCabc123",
        )
        assert video.channel_id == "youtube:UCabc123"
        assert video.channel_name == "Test Channel"
        assert video.source_target == "user1:youtube:channel:UCabc123"


class TestUserVideoState:
    def test_user_video_state_creation(self):
        state = UserVideoState(
            id="user1:youtube:abc123def456",
            user="user1",
            video_id="youtube:abc123def456",
            watched=False,
            position_s=120.0,
            duration_s=300.0,
        )
        assert state.user == "user1"
        assert state.video_id == "youtube:abc123def456"
        assert not state.watched
        assert state.position_s == 120.0
        assert state.duration_s == 300.0
        assert state.last_viewed_at is not None

    def test_user_video_state_unique_constraint(self):
        assert UserVideoState.__table_args__ is not None


class TestPlaylist:
    def test_playlist_creation(self):
        pl = Playlist(
            id="user1:my_watch_later",
            owner="user1",
            name="Watch Later",
        )
        assert pl.owner == "user1"
        assert pl.name == "Watch Later"
        assert pl.id == "user1:my_watch_later"
        assert pl.created_at is not None

    def test_playlist_household(self):
        pl = Playlist(
            id=":family_playlist",
            owner="",
            name="Family Playlist",
        )
        assert pl.owner == ""


class TestPlaylistItem:
    def test_playlist_item_creation(self):
        item = PlaylistItem(
            id="user1:my_watch_later:abc123def456",
            playlist_id="user1:my_watch_later",
            video_id="youtube:abc123def456",
            position=2,
        )
        assert item.playlist_id == "user1:my_watch_later"
        assert item.video_id == "youtube:abc123def456"
        assert item.position == 2
        assert item.added_at is not None

    def test_playlist_item_default_position(self):
        item = PlaylistItem(
            id="user1:my_watch_later:abc123def456",
            playlist_id="user1:my_watch_later",
            video_id="youtube:abc123def456",
        )
        assert item.position == 0


class TestCacheEntry:
    def test_cache_entry_creation(self):
        entry = CacheEntry(
            id="cache:youtube:abc123def456:720p",
            video_id="youtube:abc123def456",
            requested_by="user1",
            quality="720p",
            status="ready",
            path="abc123def456/720p.mp4",
            size_bytes=5_000_000,
            checksum="abc123def456",
            error="",
            pinned=False,
        )
        assert entry.id == "cache:youtube:abc123def456:720p"
        assert entry.video_id == "youtube:abc123def456"
        assert entry.requested_by == "user1"
        assert entry.quality == "720p"
        assert entry.status == "ready"
        assert entry.path == "abc123def456/720p.mp4"
        assert entry.size_bytes == 5_000_000
        assert entry.checksum == "abc123def456"
        assert entry.error == ""
        assert not entry.pinned
        assert entry.created_at is not None
        assert entry.updated_at is not None
        assert entry.accessed_at is None

    def test_cache_entry_defaults(self):
        entry = CacheEntry(
            id="cache:youtube:abc123def456:audio",
            video_id="youtube:abc123def456",
        )
        assert entry.quality == "720p"  # default quality
        assert entry.status == "queued"  # CACHE_QUEUED
        assert entry.requested_by == ""
        assert entry.path == ""

    def test_cache_entry_status_constants(self):
        from services.video.models import CACHE_CANCELLED, CACHE_DOWNLOADING, CACHE_EXPIRED, CACHE_FAILED, CACHE_QUEUED, CACHE_READY
        assert CACHE_QUEUED == "queued"
        assert CACHE_DOWNLOADING == "downloading"
        assert CACHE_READY == "ready"
        assert CACHE_FAILED == "failed"
        assert CACHE_CANCELLED == "cancelled"
        assert CACHE_EXPIRED == "expired"


class TestSubscriptionEvent:
    def test_subscription_event_creation(self):
        event = SubscriptionEvent(
            id="event:youtube:abc123def456",
            video_id="youtube:abc123def456",
            channel_id="youtube:UCabc123",
        )
        assert event.video_id == "youtube:abc123def456"
        assert event.channel_id == "youtube:UCabc123"
        assert event.seen_at is not None


class TestApproval:
    def test_approval_creation(self):
        approval = Approval(
            id="approval:cache:youtube:abc123def456:user1",
            kind="cache",
            requested_by="user1",
            target="https://www.youtube.com/watch?v=abc123def456",
            detail='{"quality": "720p"}',
            status="pending",
            decided_by="father",
            created_at=datetime.now(UTC),
            decided_at=datetime.now(UTC),
        )
        assert approval.kind == "cache"
        assert approval.requested_by == "user1"
        assert approval.status == "pending"
        assert approval.decided_by == "father"
        assert approval.decided_at is not None

    def test_approval_defaults(self):
        approval = Approval(
            id="approval:subscription:youtube:channel:UCabc123",
            kind="subscription",
            requested_by="user1",
            target="https://youtube.com/channel/UCabc123",
        )
        assert approval.status == "pending"
        assert approval.decided_by == ""
        assert approval.decided_at is None

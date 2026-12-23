"""Tables the Videos app keeps (docs/VIDEO_APP_PLAN.md, "Data model").

One SQLite database on the household server (``VIDEO_DATABASE_URL`` /
``VIDEO_DB_PATH``, default ``/data/videos.db``). The service owns channels,
subscriptions, video metadata, watch progress, playlists, cache jobs and the
new-upload dedupe log; the video files themselves live in the cache volume
(``VIDEO_CACHE_DIR``) and are written by execution, which owns the yt-dlp
toolchain.

Identifiers are ``"{platform}:{external id}"`` strings so a row from any
yt-dlp-supported site reads the same way as a YouTube one.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel

#: The one time zone every timestamp in this service is stored in.
UTC = UTC


def utcnow() -> datetime:
    """Aware UTC now, the timestamp every table below stores."""
    return datetime.now(UTC)


def datetime_from_epoch(seconds: float) -> datetime:
    """A yt-dlp epoch timestamp as aware UTC."""
    return datetime.fromtimestamp(float(seconds), tz=UTC)


def video_row_id(platform: str, external_id: str) -> str:
    """The primary key of a video: its platform and the site's own id."""
    return f"{platform}:{external_id}"


def channel_row_id(platform: str, external_id: str) -> str:
    """The primary key of a channel, the same shape as :func:`video_row_id`."""
    return f"{platform}:{external_id}"


def subscription_id(owner: str, platform: str, target_type: str, target_id: str) -> str:
    """The primary key of a subscription: whose list, and what on it."""
    return f"{owner or 'household'}:{platform}:{target_type}:{target_id}"


class Channel(SQLModel, table=True):  # type: ignore
    """A channel (or playlist) the household follows, as the site names it."""

    __tablename__ = "video_channels"

    id: str = Field(primary_key=True)
    platform: str = Field(index=True)
    external_id: str = Field(index=True)
    #: What the site calls it: a channel name, or a playlist title.
    name: str = Field(default="")
    url: str = Field(default="")
    thumbnail: str = Field(default="")
    #: When the refresh worker last read this channel's recent uploads.
    last_refreshed_at: datetime | None = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Subscription(SQLModel, table=True):  # type: ignore
    """Someone's follow of a channel or playlist.

    ``owner`` is empty for the household's shared list and a username for a
    personal one (decision 2: both). ``auto_cache`` is off until its owner
    turns it on (decision 4).
    """

    __tablename__ = "video_subscriptions"
    __table_args__ = (UniqueConstraint("owner", "platform", "target_type", "target_id", name="uq_video_subscription"),)

    id: str = Field(primary_key=True)
    #: "" is the household's shared list; otherwise the username who owns it.
    owner: str = Field(default="", index=True)
    created_by: str = Field(default="")
    platform: str = Field(index=True)
    #: "channel" or "playlist".
    target_type: str = Field(default="channel")
    #: The site's own channel or playlist id.
    target_id: str = Field(index=True)
    target_url: str = Field(default="")
    #: The name shown in the feed before the channel row is filled in.
    title: str = Field(default="")
    notify: bool = Field(default=False)
    auto_cache: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utcnow)


class Video(SQLModel, table=True):  # type: ignore
    """One video, as the source platform describes it."""

    __tablename__ = "video_videos"

    id: str = Field(primary_key=True)
    platform: str = Field(index=True)
    external_id: str = Field(index=True)
    #: :class:`Channel`.id when the upload came from a followed channel.
    channel_id: str = Field(default="", index=True)
    channel_name: str = Field(default="")
    #: ``"{platform}:{target_type}:{target_id}"`` of the subscription whose
    #: refresh surfaced this video, which is what the feed matches on.
    source_target: str = Field(default="", index=True)
    title: str = Field(default="")
    description: str = Field(default="")
    duration_s: float = Field(default=0.0)
    published_at: datetime | None = Field(default=None, index=True)
    thumbnail: str = Field(default="")
    source_url: str = Field(default="")
    #: A live stream plays but is never cached (decision 11).
    is_live: bool = Field(default=False)
    #: The site's own age rating when it states one; None means unstated.
    age_limit: int | None = Field(default=None)
    #: Captions the site offers, as [{"lang": "en", "name": "English"}].
    captions: str = Field(default="[]")
    fetched_at: datetime = Field(default_factory=utcnow)


class UserVideoState(SQLModel, table=True):  # type: ignore
    """One person's watched state and resume position for one video."""

    __tablename__ = "video_user_state"
    __table_args__ = (UniqueConstraint("user", "video_id", name="uq_video_user_state"),)

    id: str = Field(primary_key=True)
    user: str = Field(index=True)
    video_id: str = Field(index=True)
    watched: bool = Field(default=False)
    position_s: float = Field(default=0.0)
    duration_s: float = Field(default=0.0)
    last_viewed_at: datetime = Field(default_factory=utcnow)


class Playlist(SQLModel, table=True):  # type: ignore
    """A user's own list of videos; ``watch_later`` is the built-in one."""

    __tablename__ = "video_playlists"
    __table_args__ = (UniqueConstraint("owner", "name", name="uq_video_playlist"),)

    id: str = Field(primary_key=True)
    owner: str = Field(default="", index=True)
    name: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)


class PlaylistItem(SQLModel, table=True):  # type: ignore
    """One video in a playlist, in order."""

    __tablename__ = "video_playlist_items"
    __table_args__ = (UniqueConstraint("playlist_id", "video_id", name="uq_video_playlist_item"),)

    id: str = Field(primary_key=True)
    playlist_id: str = Field(index=True)
    video_id: str = Field(index=True)
    position: int = Field(default=0)
    added_at: datetime = Field(default_factory=utcnow)


#: Every cache status a job moves through (docs/VIDEO_APP_PLAN.md, "cache_entries").
CACHE_QUEUED = "queued"
CACHE_DOWNLOADING = "downloading"
CACHE_READY = "ready"
CACHE_FAILED = "failed"
CACHE_CANCELLED = "cancelled"
CACHE_EXPIRED = "expired"
CACHE_STATUSES = (CACHE_QUEUED, CACHE_DOWNLOADING, CACHE_READY, CACHE_FAILED, CACHE_CANCELLED, CACHE_EXPIRED)
#: Statuses that hold disk space until they are deleted or evicted.
CACHE_ON_DISK = (CACHE_READY,)


class CacheEntry(SQLModel, table=True):  # type: ignore
    """An offline copy the household server keeps for someone who asked for it."""

    __tablename__ = "video_cache"

    id: str = Field(primary_key=True)
    video_id: str = Field(index=True)
    #: Who pressed "Save offline"; "" is the household request.
    requested_by: str = Field(default="", index=True)
    #: "audio", "360p", "480p", "720p" (the default) or "1080p".
    quality: str = Field(default="720p")
    status: str = Field(default=CACHE_QUEUED, index=True)
    #: Where execution wrote the file inside the cache volume.
    path: str = Field(default="")
    size_bytes: int = Field(default=0)
    checksum: str = Field(default="")
    error: str = Field(default="")
    #: A pinned copy survives quota eviction until it is unpinned.
    pinned: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    #: When the file was last played, for LRU eviction.
    accessed_at: datetime | None = Field(default=None)


class SubscriptionEvent(SQLModel, table=True):  # type: ignore
    """The dedupe log: one row per upload the refresh worker has seen."""

    __tablename__ = "video_subscription_events"

    id: str = Field(primary_key=True)
    video_id: str = Field(index=True)
    channel_id: str = Field(default="", index=True)
    seen_at: datetime = Field(default_factory=utcnow)


class Approval(SQLModel, table=True):  # type: ignore
    """A child's subscription or cache request a parent must approve (decision 7).

    ``kind`` is "subscription" or "cache"; ``target`` names what was asked for
    (a channel URL or a video id) and ``detail`` carries the rest as JSON.
    """

    __tablename__ = "video_approvals"

    id: str = Field(primary_key=True)
    kind: str = Field(index=True)
    requested_by: str = Field(default="", index=True)
    target: str = Field(default="")
    detail: str = Field(default="{}")
    #: "pending", "approved" or "denied".
    status: str = Field(default="pending", index=True)
    decided_by: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = Field(default=None)

"""The platform adapter registry (docs/VIDEO_APP_PLAN.md, "Platforms").

Every public site yt-dlp can read is described here by what the Videos app
needs from it: a key, a display name, the URL shapes that belong to it, how to
turn a channel or playlist into a listing URL, and the yt-dlp search prefix.
Nothing household-specific lives in this file: which adapters are *enabled* is
the admin setting ``video_platforms`` (default ``youtube``), read by
:mod:`services.video.settings`.

Out of scope everywhere (plan, "Platforms"): DRM services, paywalled or
private content, logging in, and live-stream recording.
"""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

#: The admin setting that lists the enabled platform keys, comma separated.
ENABLED_SETTING = "video_platforms"
#: What a fresh household gets: YouTube first-class, nothing else until an
#: admin enables more (decision 1).
DEFAULT_ENABLED = ("youtube",)


@dataclass(frozen=True)
class PlatformAdapter:
    """What the app needs to know about one site."""

    key: str
    display_name: str
    #: Regular expressions a URL must match to belong to this platform.
    url_patterns: tuple[str, ...] = field(default_factory=tuple)
    #: yt-dlp search prefix for this site ("ytsearch" for YouTube).
    search_prefix: str = ""
    #: Builds a channel's recent-upload listing URL from its id, or None when
    #: the site has no public channel listing the refresh worker can read.
    channel_url: Callable[[str], str] | None = None
    #: Template for a playlist listing, or "" when there is none.
    playlist_listing: str = ""
    #: True when the site states an age rating yt-dlp can read.
    has_age_ratings: bool = False


def youtube_channel_url(external_id: str) -> str:
    """YouTube's recent-uploads URL for a channel id, a ``@handle`` or a name."""
    if external_id.startswith("@"):
        return f"https://www.youtube.com/{external_id}/videos"
    if external_id.startswith("UC"):
        return f"https://www.youtube.com/channel/{external_id}/videos"
    return f"https://www.youtube.com/c/{external_id}/videos"


#: The adapters the app knows how to talk to, keyed by platform key.
ADAPTERS: dict[str, PlatformAdapter] = {
    adapter.key: adapter
    for adapter in (
        PlatformAdapter(
            key="youtube",
            display_name="YouTube",
            url_patterns=(
                r"^(?:www\.|music\.|m\.)?youtube\.com$",
                r"^youtu\.be$",
            ),
            search_prefix="ytsearch",
            channel_url=youtube_channel_url,
            playlist_listing="https://www.youtube.com/playlist?list={id}",
            has_age_ratings=True,
        ),
        PlatformAdapter(
            key="vimeo",
            display_name="Vimeo",
            url_patterns=(r"^(?:www\.|player\.)?vimeo\.com$",),
            search_prefix="vimesearch",
        ),
        PlatformAdapter(
            key="dailymotion",
            display_name="Dailymotion",
            url_patterns=(r"^(?:www\.|dai\.)?dailymotion\.com$",),
            search_prefix="dailymotionsearch",
        ),
        PlatformAdapter(
            key="peertube",
            display_name="PeerTube",
            # Self-hosted instances have no one host, so this one matches the
            # path of a public http(s) URL rather than a hostname.
            url_patterns=(r"^/accounts/[^/]+", r"^/videos/watch/[^/]+", r"^/w/[a-zA-Z0-9]{9,}"),
            search_prefix="peertubesearch",
        ),
        PlatformAdapter(
            key="rumble",
            display_name="Rumble",
            url_patterns=(r"^(?:www\.)?rumble\.com$",),
            search_prefix="rumblesearch",
        ),
    )
}

#: The YouTube channel-id shapes the URL parser recognises.
_YT_CHANNEL = re.compile(r"youtube\.com/(?:channel/(UC[\w-]+)|c/([\w.-]+)|(@[\w.-]+))", re.IGNORECASE)
_YT_VIDEO = re.compile(r"(?:youtube\.com/(?:watch\?v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{6,})", re.IGNORECASE)
_YT_PLAYLIST = re.compile(r"youtube\.com/(?:playlist\?list=|/P)[\w-]*", re.IGNORECASE)
#: A bare YouTube video id: 11 characters of the site's alphabet.
_BARE_YT_ID = re.compile(r"^[\w-]{11}$")


def adapter(key: str) -> PlatformAdapter | None:
    """The adapter registered under ``key``, or None."""
    return ADAPTERS.get((key or "").strip().lower())


def enabled_adapters(setting_value: str | None) -> list[PlatformAdapter]:
    """The adapters an admin has switched on, in registry order.

    ``setting_value`` is the comma (or newline) separated ``video_platforms``
    setting. An unknown or empty value means the default list, and a key that
    names no adapter is skipped rather than failing the whole app.
    """
    raw = (setting_value or "").strip()
    keys = [k.strip().lower() for k in re.split(r"[,\n]", raw) if k.strip()] if raw else []
    chosen = [k for k in keys if k in ADAPTERS]
    if not chosen:
        chosen = list(DEFAULT_ENABLED)
    return [ADAPTERS[key] for key in ADAPTERS if key in chosen]


def enabled_keys(setting_value: str | None) -> list[str]:
    """The enabled platform keys, in registry order."""
    return [a.key for a in enabled_adapters(setting_value)]


def _is_public_host(host: str) -> bool:
    """Reject empty, localhost, single-label, and private/loopback IP hosts."""
    if not host or host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." in host
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)


def adapter_for_url(url: str) -> PlatformAdapter | None:
    """The adapter a URL belongs to, whatever is enabled (parsing is not gating)."""
    text = (url or "").strip()
    if not text:
        return None
    parsed = urlparse(text if "://" in text else f"https://{text}")
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if not _is_public_host(host):
        return None
    path = parsed.path or ""
    for ad in ADAPTERS.values():
        for pattern in ad.url_patterns:
            try:
                if pattern.startswith("^/"):
                    if re.search(pattern, path):
                        return ad
                elif re.search(pattern, host):
                    return ad
            except re.error:  # pragma: no cover - registry is code, not input
                continue
    return None


@dataclass(frozen=True)
class Target:
    """What a subscription or watch request points at, parsed from user input."""

    platform: str
    #: "video", "channel" or "playlist".
    kind: str
    #: The site's own id: a video id, a channel id or handle, or a playlist id.
    external_id: str
    url: str


def parse_target(value: str) -> Target | None:
    """Read a URL (or a bare YouTube id) into a platform, a kind and an id.

    Returns None when the input names no known platform, so the caller can say
    so instead of guessing.
    """
    text = (value or "").strip()
    if not text:
        return None
    if _BARE_YT_ID.match(text):
        return Target("youtube", "video", text, f"https://www.youtube.com/watch?v={text}")
    parsed = urlparse(text if "://" in text else f"https://{text}")
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    url = parsed.geturl()
    ad = adapter_for_url(url)
    if ad is None:
        return None
    if ad.key == "youtube":
        yt = _YT_VIDEO.search(url)
        if yt:
            return Target("youtube", "video", yt.group(1), url)
        playlist = parse_qs(parsed.query).get("list", [""])[0]
        if playlist and (parsed.path.rstrip("/") == "/playlist" or _YT_PLAYLIST.search(url)):
            return Target("youtube", "playlist", playlist, url)
        channel = _YT_CHANNEL.search(url)
        if channel:
            external = next((g for g in channel.groups() if g), "")
            return Target("youtube", "channel", external, url)
        return Target("youtube", "video", parsed.path.strip("/").split("/")[-1] or "", url)
    return Target(ad.key, "video", (parsed.path.strip("/").split("/")[-1] or url), url)


def channel_listing_url(ad: PlatformAdapter, external_id: str) -> str:
    """The URL the refresh worker reads for a channel's recent uploads.

    "" when the site has no public channel listing, so the caller skips the
    refresh instead of inventing a URL.
    """
    if ad.channel_url is None:
        return ""
    return ad.channel_url(external_id)


def playlist_listing_url(ad: PlatformAdapter, external_id: str) -> str:
    """The URL the refresh worker reads for a playlist, or "" when there is none."""
    template = ad.playlist_listing
    if not template:
        return ""
    return template.format(id=external_id)


def search_prefix(ad: PlatformAdapter) -> str:
    """yt-dlp's search prefix for a platform ("ytsearch" for YouTube)."""
    return ad.search_prefix or f"{ad.key}search"
